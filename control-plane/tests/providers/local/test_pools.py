import asyncio
import json
import logging
import os
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any

import pytest
from fastapi import Depends, FastAPI, Request, Response
from fastapi.routing import APIRoute

from control_plane._testutils.cache import FakeAsyncCache
from control_plane._testutils.deployables import a_service
from control_plane.application.ports.eventbus import InboundEvent, OutboundMessage
from control_plane.conventions import COMMAND_RESULT_EVENT
from control_plane.domain.events.base import EventPayload
from control_plane.infrastructure.errors import InfrastructureError
from control_plane.presentation.api.app import (
    Entrypoint,
    executor,
    executor_pool,
    listener,
    listener_pool,
    trigger,
    trigger_pool,
)
from control_plane.presentation.api.commands import get_delivery_attempt
from control_plane.providers.local.deliveries import (
    Delivery,
    DeliverySource,
    DeliveryState,
    LocalDeliveries,
    consumer_name,
)
from control_plane.providers.local.events import LocalMessageParser
from control_plane.providers.local.messaging import LocalEventBus, LocalTaskQueue
from control_plane.providers.local.pools import CONCURRENCY, LEASE, LocalPool, LocalPoolDriver
from control_plane.providers.local.provider import PROVIDER as LOCAL_PROVIDER
from control_plane.providers.local.state import STATE_PATH_VARIABLE, shared_state
from control_plane.providers.registry import reset_cloud_provider, set_cloud_provider

A_SERVICE = a_service()
ROUTE = "handle"
CONSUMER = consumer_name(deployable=A_SERVICE, route=ROUTE)
START = datetime(2026, 1, 1, tzinfo=UTC)
A_MOMENT = timedelta(milliseconds=1)


class Happened(EventPayload):
    label: str

    @classmethod
    def event_name(cls) -> str:
        return "Happened"


class CommandAcknowledged(EventPayload):
    command_id: str

    @classmethod
    def event_name(cls) -> str:
        return COMMAND_RESULT_EVENT


class Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now

    def advance(self, by: timedelta, /) -> None:
        self.now += by


class Handler:
    def __init__(self, *statuses: int) -> None:
        self._statuses = list(statuses)
        self.requests: list[Request] = []

    async def __call__(self, request: Request) -> Response:
        self.requests.append(request)
        return Response(status_code=self._statuses.pop(0) if self._statuses else 200)


@pytest.fixture(autouse=True)
def _deployed_locally(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv(STATE_PATH_VARIABLE, f"{tmp_path / 'state.sqlite3'}")
    monkeypatch.setenv("SERVICE", A_SERVICE)
    monkeypatch.setenv("COMPONENT_TYPE", "executor")
    set_cloud_provider(LOCAL_PROVIDER)
    yield
    reset_cloud_provider()
    shared_state().close()


@pytest.fixture
def clock() -> Clock:
    return Clock()


@asynccontextmanager
async def _pool(app: FastAPI, clock: Clock, /) -> AsyncGenerator[LocalPool]:
    routes = {route.name: route.path for route in app.routes if isinstance(route, APIRoute)}
    async with LocalPoolDriver(now=clock).pool(app=app, routes=routes) as pool:
        yield pool


async def _deliver_due(pool: LocalPool, /) -> None:
    async with asyncio.TaskGroup() as handlers:
        pool.deliver_due(handlers)


def _executors(handler: Callable[..., Awaitable[Any]], /) -> FastAPI:
    return executor_pool({ROUTE: executor(handler)})


def _listener(received: list[str], /, *, model: type[Any] = Happened) -> Entrypoint:
    parser = LocalMessageParser(data_models=[model], cache=FakeAsyncCache())

    async def handler(message: Annotated[InboundEvent[Any], Depends(parser)]) -> None:
        received.append(message.data.model_dump_json())

    return listener(handler)


async def _add_task(**overrides: Any) -> None:
    arguments: dict[str, Any] = {
        "handled_by": A_SERVICE,
        "task": ROUTE,
        "body": {"a": 1},
        "headers": {"x-invoking-service": A_SERVICE},
        **overrides,
    }
    await LocalTaskQueue(shared_state).add_task(**arguments)


def _message(label: str = "a", /, *, event: str = "Happened", service: str = A_SERVICE) -> OutboundMessage:
    return {
        "data": json.dumps({"label": label, "command_id": label}),
        "attributes": {"event": event, "service": service},
    }


async def _publish(*messages: OutboundMessage) -> None:
    await LocalEventBus().publish(topic_name="domain_events", messages=list(messages))


def _the_delivery(consumer: str = CONSUMER, /) -> Delivery:
    (delivery,) = LocalDeliveries().of(consumer=consumer)
    return delivery


class TestDelivering:
    async def test_a_handled_delivery_is_done_and_never_repeated(self, clock: Clock) -> None:
        await _add_task()
        handler = Handler()
        async with _pool(_executors(handler.__call__), clock) as pool:
            await _deliver_due(pool)
            clock.advance(LEASE * 2)
            await _deliver_due(pool)

        assert len(handler.requests) == 1
        assert _the_delivery().state == DeliveryState.DONE

    async def test_a_failure_is_retried_after_a_second_and_then_succeeds(self, clock: Clock) -> None:
        await _add_task()
        handler = Handler(500)
        async with _pool(_executors(handler.__call__), clock) as pool:
            await _deliver_due(pool)
            clock.advance(timedelta(seconds=1) - A_MOMENT)
            await _deliver_due(pool)
            assert len(handler.requests) == 1
            clock.advance(A_MOMENT)
            await _deliver_due(pool)

        assert len(handler.requests) == 2
        assert _the_delivery().state == DeliveryState.DONE

    async def test_it_is_dead_after_five_attempts_at_growing_intervals(
        self, clock: Clock, caplog: pytest.LogCaptureFixture
    ) -> None:
        await _add_task()
        handler = Handler(*[503] * 10)
        with caplog.at_level(logging.ERROR):
            async with _pool(_executors(handler.__call__), clock) as pool:
                for attempts, seconds in enumerate((1, 2, 4, 8), start=1):
                    await _deliver_due(pool)
                    clock.advance(timedelta(seconds=seconds) - A_MOMENT)
                    await _deliver_due(pool)
                    assert len(handler.requests) == attempts
                    clock.advance(A_MOMENT)
                await _deliver_due(pool)
                clock.advance(timedelta(days=1))
                await _deliver_due(pool)

        assert len(handler.requests) == 5
        assert _the_delivery().state == DeliveryState.DEAD
        assert f"/commands/{ROUTE} failed 5 times" in caplog.text
        assert "Last status: 503" in caplog.text

    async def test_an_exception_outside_the_route_is_a_failure(self, clock: Clock) -> None:
        app = FastAPI()

        @app.post(f"/commands/{ROUTE}", name=ROUTE)
        async def handle() -> None:
            raise RuntimeError("broken")

        await _add_task()
        async with _pool(app, clock) as pool:
            await _deliver_due(pool)

        assert _the_delivery().state == DeliveryState.PENDING
        assert _the_delivery().available_at == START + timedelta(seconds=1)

    async def test_a_handler_that_outlasts_its_timeout_is_stopped_and_retried(self, clock: Clock) -> None:
        stopped: list[str] = []

        async def never_answers() -> None:
            try:
                await asyncio.Event().wait()
            finally:
                stopped.append("stopped")

        await _add_task()
        driver = LocalPoolDriver(now=clock, handler_timeout=timedelta(milliseconds=20))
        async with driver.pool(app=_executors(never_answers), routes={ROUTE: f"/commands/{ROUTE}"}) as pool:
            await _deliver_due(pool)

        assert stopped == ["stopped"]
        assert _the_delivery().state == DeliveryState.PENDING

    async def test_no_more_than_eight_handlers_run_at_once(self, clock: Clock) -> None:
        running: list[int] = []
        release = asyncio.Event()

        async def waits() -> None:
            running.append(1)
            await release.wait()

        for _ in range(CONCURRENCY + 3):
            await _add_task()
        async with _pool(_executors(waits), clock) as pool, asyncio.TaskGroup() as handlers:
            for _ in range(3):
                pool.deliver_due(handlers)
                await asyncio.sleep(0.02)
            assert len(running) == CONCURRENCY
            release.set()
            await asyncio.sleep(0.02)
            pool.deliver_due(handlers)

        assert len(running) == CONCURRENCY + 3


class TestLeases:
    async def test_a_leased_delivery_waits_for_the_lease_to_end(self, clock: Clock) -> None:
        await _add_task()
        handler = Handler()
        async with _pool(_executors(handler.__call__), clock) as crashed:
            abandoned = asyncio.TaskGroup()
            async with abandoned:
                crashed.deliver_due(abandoned)
                for task in asyncio.all_tasks() - {asyncio.current_task()}:
                    task.cancel()
        assert handler.requests == []

        async with _pool(_executors(handler.__call__), clock) as pool:
            clock.advance(LEASE - A_MOMENT)
            await _deliver_due(pool)
            assert handler.requests == []
            clock.advance(A_MOMENT)
            await _deliver_due(pool)

        assert len(handler.requests) == 1
        assert (_the_delivery().state, _the_delivery().attempts) == (DeliveryState.DONE, 2)

    async def test_a_pool_never_repeats_what_it_is_still_handling(self, clock: Clock) -> None:
        release = asyncio.Event()
        handled: list[int] = []

        async def waits() -> None:
            handled.append(1)
            await release.wait()

        await _add_task()
        async with _pool(_executors(waits), clock) as pool, asyncio.TaskGroup() as handlers:
            pool.deliver_due(handlers)
            await asyncio.sleep(0.02)
            clock.advance(LEASE * 2)
            pool.deliver_due(handlers)
            await asyncio.sleep(0.02)
            release.set()

        assert len(handled) == 1

    async def test_a_late_answer_does_not_settle_a_delivery_leased_again(self, clock: Clock) -> None:
        deliveries = LocalDeliveries()
        deliveries.queue(consumer=CONSUMER, source_kind=DeliverySource.TASK, source_id="1", available_at=START)

        def claim() -> Delivery:
            (delivery,) = deliveries.claim(
                consumers={CONSUMER: DeliverySource.TASK},
                excluding=[],
                at=clock.now,
                leased_until=clock.now + LEASE,
                limit=1,
            )
            return delivery

        late = claim()
        clock.advance(LEASE)
        current = claim()
        deliveries.bury(late)
        assert _the_delivery() == current

        deliveries.finish(current)
        deliveries.retry(late, at=START)
        assert _the_delivery().state == DeliveryState.DONE

    async def test_a_delivery_that_keeps_ending_its_process_is_given_up(self, clock: Clock) -> None:
        await _add_task()
        handler = Handler()
        async with _pool(_executors(handler.__call__), clock) as pool:
            pool.deliver_due(_Discarding())
            for _ in range(5):
                clock.advance(LEASE)
                LocalDeliveries().claim(
                    consumers={CONSUMER: DeliverySource.TASK},
                    excluding=[],
                    at=clock.now,
                    leased_until=clock.now + LEASE,
                    limit=1,
                )
        async with _pool(_executors(handler.__call__), clock) as pool:
            clock.advance(LEASE)
            await _deliver_due(pool)

        assert handler.requests == []
        assert _the_delivery().state == DeliveryState.DEAD


class TestCommands:
    async def test_the_request_carries_what_the_task_stored(self, clock: Clock) -> None:
        attempts: list[int] = []
        seen: list[tuple[Any, str, str]] = []

        async def handle(request: Request, attempt: Annotated[int, Depends(get_delivery_attempt)]) -> Response:
            attempts.append(attempt)
            seen.append((await request.json(), request.query_params["page"], request.headers["x-custom"]))
            return Response(status_code=500 if attempt == 1 else 200)

        await _add_task(params={"page": "2 & 3"}, headers={"x-custom": "yes", "x-invoking-service": A_SERVICE})
        async with _pool(_executors(handle), clock) as pool:
            await _deliver_due(pool)
            clock.advance(timedelta(seconds=1))
            await _deliver_due(pool)

        assert attempts == [1, 2]
        assert seen == [({"a": 1}, "2 & 3", "yes")] * 2

    async def test_a_scheduled_task_waits_for_its_time(self, clock: Clock) -> None:
        await _add_task(scheduled_time=START + timedelta(hours=1))
        handler = Handler()
        async with _pool(_executors(handler.__call__), clock) as pool:
            clock.advance(timedelta(hours=1) - A_MOMENT)
            await _deliver_due(pool)
            assert handler.requests == []
            clock.advance(A_MOMENT)
            await _deliver_due(pool)

        assert len(handler.requests) == 1

    async def test_tasks_for_another_deployable_or_route_are_left_alone(self, clock: Clock) -> None:
        await _add_task(handled_by="another")
        await _add_task(task="another")
        handler = Handler()
        async with _pool(_executors(handler.__call__), clock) as pool:
            await _deliver_due(pool)

        assert handler.requests == []

    async def test_a_task_added_while_the_pool_runs_is_found(self, clock: Clock) -> None:
        handler = Handler()
        async with _pool(_executors(handler.__call__), clock) as pool:
            for expected in (1, 2):
                await _add_task()
                await _deliver_due(pool)
                assert len(handler.requests) == expected


class TestEvents:
    async def test_what_was_published_before_the_pool_first_started_is_delivered(self, clock: Clock) -> None:
        await _publish(_message("first"), _message("second"))
        received: list[str] = []
        async with _pool(listener_pool({ROUTE: _listener(received)}), clock) as pool:
            await _deliver_due(pool)

        assert sorted(received) == ['{"label":"first"}', '{"label":"second"}']

    async def test_an_event_no_listener_accepts_is_not_delivered(self, clock: Clock) -> None:
        await _publish(_message(event="Unknown"), {"data": "{}", "attributes": {"action": "auth_denied"}})
        received: list[str] = []
        async with _pool(listener_pool({ROUTE: _listener(received)}), clock) as pool:
            await _deliver_due(pool)

        assert received == []
        assert LocalDeliveries().of(consumer=CONSUMER) == []

    async def test_every_listener_that_accepts_an_event_receives_it(self, clock: Clock) -> None:
        await _publish(_message())
        one: list[str] = []
        two: list[str] = []
        async with _pool(listener_pool({"one": _listener(one), "two": _listener(two)}), clock) as pool:
            await _deliver_due(pool)

        assert one == two == ['{"label":"a"}']

    async def test_a_listener_added_later_starts_from_the_oldest_message(self, clock: Clock) -> None:
        await _publish(_message())
        async with _pool(listener_pool({"one": _listener([])}), clock) as pool:
            await _deliver_due(pool)

        received: list[str] = []
        async with _pool(listener_pool({"one": _listener(received), "two": _listener(received)}), clock) as pool:
            await _deliver_due(pool)

        assert received == ['{"label":"a"}']

    async def test_a_command_result_reaches_only_the_service_that_sent_the_command(self, clock: Clock) -> None:
        await _publish(
            _message("mine", event=COMMAND_RESULT_EVENT),
            _message("theirs", event=COMMAND_RESULT_EVENT, service="another"),
        )
        received: list[str] = []
        app = listener_pool({ROUTE: _listener(received, model=CommandAcknowledged)})
        async with _pool(app, clock) as pool:
            await _deliver_due(pool)

        assert received == ['{"command_id":"mine"}']

    async def test_a_command_and_a_listener_of_one_name_keep_to_their_own_deliveries(self, clock: Clock) -> None:
        await _publish(_message())
        await _add_task()
        received: list[str] = []
        handler = Handler(500)
        async with (
            _pool(listener_pool({ROUTE: _listener(received)}), clock) as listeners,
            _pool(_executors(handler.__call__), clock) as executors,
        ):
            await _deliver_due(executors)
            clock.advance(timedelta(seconds=1))
            await _deliver_due(listeners)
            await _deliver_due(executors)

        assert received == ['{"label":"a"}']
        assert [await request.json() for request in handler.requests] == [{"a": 1}] * 2
        assert [delivery.state for delivery in LocalDeliveries().of(consumer=CONSUMER)] == [DeliveryState.DONE] * 2


class TestTriggers:
    async def test_a_queued_document_is_posted_as_it_was_written(self, clock: Clock) -> None:
        bodies: list[bytes] = []

        async def handle(request: Request) -> None:
            bodies.append(await request.body())

        LocalDeliveries().queue(
            consumer=CONSUMER,
            source_kind=DeliverySource.DOCUMENT,
            source_id="things/a@1",
            body='{"label": "a"}',
            available_at=START,
        )
        async with _pool(trigger_pool({ROUTE: trigger(handle)}), clock) as pool:
            await _deliver_due(pool)

        assert bodies == [b'{"label": "a"}']


class TestStarting:
    def test_the_provider_drives_pools_only_when_state_is_shared(self, monkeypatch: pytest.MonkeyPatch) -> None:
        assert isinstance(LOCAL_PROVIDER.pool_driver(), LocalPoolDriver)

        monkeypatch.delenv(STATE_PATH_VARIABLE)
        assert LOCAL_PROVIDER.pool_driver() is None

    async def test_a_listener_with_no_parser_is_named(self, clock: Clock) -> None:
        async def reads_the_request(request: Request) -> None: ...  # noqa: ARG001

        with pytest.raises(InfrastructureError, match="'deaf'"):
            async with _pool(listener_pool({"deaf": listener(reads_the_request)}), clock):
                pass

    async def test_a_parser_is_found_behind_another_dependency(self, clock: Clock) -> None:
        parser = LocalMessageParser(data_models=[Happened], cache=FakeAsyncCache())
        received: list[str] = []

        async def label(message: Annotated[InboundEvent[Happened], Depends(parser)]) -> str:
            return message.data.label

        async def handler(label: Annotated[str, Depends(label)]) -> None:
            received.append(label)

        await _publish(_message())
        async with _pool(listener_pool({ROUTE: listener(handler)}), clock) as pool:
            await _deliver_due(pool)

        assert received == ["a"]

    async def test_a_pool_needs_to_know_its_service(self, clock: Clock) -> None:
        os.environ.pop("SERVICE")

        with pytest.raises(InfrastructureError, match="SERVICE"):
            async with _pool(_executors(Handler().__call__), clock):
                pass

    async def test_an_app_with_nothing_to_deliver_to_is_refused(self, clock: Clock) -> None:
        with pytest.raises(InfrastructureError, match="No route"):
            async with _pool(FastAPI(), clock):
                pass


class _Discarding(asyncio.TaskGroup):
    def create_task(self, coro: Any, **_: Any) -> Any:
        coro.close()
