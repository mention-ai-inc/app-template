import asyncio
import json
import signal
import uuid
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import boto3
import pytest
from botocore.exceptions import ClientError
from conftest import REGION
from fastapi import FastAPI, Request, Response

from control_plane._testutils.deployables import a_service
from control_plane.conventions import COMMAND_PATH_PREFIX, EVENT_PATH_PREFIX, TRIGGER_PATH_PREFIX
from control_plane.infrastructure.errors import InfrastructureError
from control_plane_provider_aws import pools
from control_plane_provider_aws.messaging import SqsTaskQueue
from control_plane_provider_aws.pools import SqsPoolDriver

SERVICE = a_service().value
COMMAND_QUEUE = f"pool-{SERVICE}-c-summarize-note"
TRIGGER_QUEUE = f"pool-{SERVICE}-t-index-note"
DRAIN_TIMEOUT_SECONDS = 20
LISTENER_QUEUES = json.dumps({f"{SERVICE}:summarize_note": ["listener-queue"]})


class Pool:
    def __init__(self) -> None:
        self.app = FastAPI()
        self.commands: list[dict[str, Any]] = []
        self.triggers: list[Any] = []
        self.refuse = False
        self.refusals = 0
        self.held: asyncio.Event | None = None
        self.abandoned = 0

        @self.app.post(f"{COMMAND_PATH_PREFIX}/summarize_note", name="summarize_note")
        async def summarize_note(request: Request) -> Response:
            self.commands.append(
                {
                    "body": await request.json(),
                    "params": dict(request.query_params),
                    "request_id": request.headers.get("x-request-id"),
                    "attempt": SqsTaskQueue().delivery_attempt(request.headers),
                }
            )
            if self.held is not None:
                try:
                    await self.held.wait()
                except asyncio.CancelledError:
                    self.abandoned += 1
                    raise
            if self.refusals > 0:
                self.refusals -= 1
                return Response(status_code=503)
            return Response(status_code=503 if self.refuse else 204)

        @self.app.post(f"{TRIGGER_PATH_PREFIX}/index_note", name="index_note")
        async def index_note(request: Request) -> Response:
            self.triggers.append(await request.json())
            return Response(status_code=204)

    @property
    def routes(self) -> dict[str, str]:
        return {
            "summarize_note": f"{COMMAND_PATH_PREFIX}/summarize_note",
            "index_note": f"{TRIGGER_PATH_PREFIX}/index_note",
        }


@pytest.fixture
def sqs(moto_endpoint: str) -> Any:
    return boto3.client("sqs", endpoint_url=moto_endpoint, region_name=REGION)  # pyright: ignore[reportUnknownMemberType]


@pytest.fixture(autouse=True)
def short_receive_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pools, "RECEIVE_WAIT_SECONDS", 1)


@pytest.fixture
def queues(sqs: Any, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    suffix = uuid.uuid4().hex
    command_url = sqs.create_queue(QueueName=f"{COMMAND_QUEUE}-{suffix}")["QueueUrl"]
    trigger_url = sqs.create_queue(QueueName=f"{TRIGGER_QUEUE}-{suffix}")["QueueUrl"]

    monkeypatch.setenv("SQS_EXECUTOR_QUEUES_JSON", json.dumps({f"{SERVICE}:summarize_note": command_url}))
    monkeypatch.setenv("SQS_TRIGGER_QUEUES_JSON", json.dumps({f"{SERVICE}:index_note": trigger_url}))
    monkeypatch.setenv("SQS_LISTENER_QUEUES_JSON", "{}")
    monkeypatch.setenv("CONTAINER_CONCURRENCY", "4")

    return {"executor": command_url, "trigger": trigger_url}


async def _drain_pool(pool: Pool, *, until: Any) -> None:
    driver = asyncio.ensure_future(SqsPoolDriver()(app=pool.app, routes=pool.routes))

    async def _wait() -> None:
        while not until() and not driver.done():
            await asyncio.sleep(0.05)

    try:
        await asyncio.wait_for(_wait(), timeout=DRAIN_TIMEOUT_SECONDS)
    finally:
        signal.raise_signal(signal.SIGTERM)
        await asyncio.wait_for(driver, timeout=DRAIN_TIMEOUT_SECONDS)


class FailingSqs:
    def __init__(self, opened: Any, *, operation: str, fails: Callable[[], bool]) -> None:
        self._opened = opened
        self._operation = operation
        self._fails = fails

    def __getattr__(self, name: str) -> Any:
        attribute = getattr(self._opened, name)
        if name != self._operation:
            return attribute

        async def call(**keywords: Any) -> Any:
            if self._fails():
                raise ClientError({"Error": {"Code": "ThrottlingException", "Message": "Rate exceeded"}}, name)
            return await attribute(**keywords)

        return call


def _fail_sqs(monkeypatch: pytest.MonkeyPatch, *, operation: str, times: int) -> None:
    opening = pools.client
    remaining = [times]

    def fails() -> bool:
        remaining[0] -= 1
        return remaining[0] >= 0

    @asynccontextmanager
    async def failing(service_name: str, /, **keywords: Any) -> AsyncGenerator[Any]:
        async with opening(service_name, **keywords) as opened:
            yield FailingSqs(opened, operation=operation, fails=fails)

    monkeypatch.setattr(pools, "client", failing)


async def _competing_receive(sqs: Any, queue_url: str, *, once: Callable[[], bool], after: float) -> list[Any]:
    while not once():
        await asyncio.sleep(0.05)
    await asyncio.sleep(after)
    received = await asyncio.to_thread(sqs.receive_message, QueueUrl=queue_url, WaitTimeSeconds=0)
    return list(received.get("Messages", []))


def _remaining(sqs: Any, queue_url: str) -> int:
    attributes = sqs.get_queue_attributes(
        QueueUrl=queue_url, AttributeNames=["ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"]
    )["Attributes"]
    return int(attributes["ApproximateNumberOfMessages"]) + int(attributes["ApproximateNumberOfMessagesNotVisible"])


def _delayed(sqs: Any, queue_url: str) -> int:
    attributes = sqs.get_queue_attributes(QueueUrl=queue_url, AttributeNames=["ApproximateNumberOfMessagesDelayed"])[
        "Attributes"
    ]
    return int(attributes["ApproximateNumberOfMessagesDelayed"])


class TestSubscriptions:
    def test_only_queues_whose_route_the_pool_serves_are_polled(self, queues: dict[str, str]) -> None:
        subscriptions = SqsPoolDriver().subscriptions({"summarize_note": f"{COMMAND_PATH_PREFIX}/summarize_note"})

        assert [subscription.queue_url for subscription in subscriptions] == [queues["executor"]]

    def test_an_executor_pool_never_polls_a_listener_queue_of_the_same_name(
        self, queues: dict[str, str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("SQS_LISTENER_QUEUES_JSON", LISTENER_QUEUES)

        subscriptions = SqsPoolDriver().subscriptions({"summarize_note": f"{COMMAND_PATH_PREFIX}/summarize_note"})

        assert [(subscription.queue_url, subscription.kind) for subscription in subscriptions] == [
            (queues["executor"], "executor")
        ]

    def test_a_listener_pool_never_polls_an_executor_queue_of_the_same_name(
        self,
        queues: dict[str, str],  # noqa: ARG002
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("SQS_LISTENER_QUEUES_JSON", LISTENER_QUEUES)

        subscriptions = SqsPoolDriver().subscriptions({"summarize_note": f"{EVENT_PATH_PREFIX}/summarize_note"})

        assert [(subscription.queue_url, subscription.kind) for subscription in subscriptions] == [
            ("listener-queue", "listener")
        ]

    def test_a_pool_with_no_queue_for_any_route_refuses_to_start(self, queues: dict[str, str]) -> None:  # noqa: ARG002
        with pytest.raises(InfrastructureError):
            asyncio.run(SqsPoolDriver()(app=FastAPI(), routes={"nothing": "/commands/nothing"}))

    def test_the_concurrency_bound_comes_from_the_environment(self, queues: dict[str, str]) -> None:  # noqa: ARG002
        assert SqsPoolDriver().concurrency() == 4


class TestReplayingThePush:
    async def test_a_command_reaches_its_route_with_body_params_and_headers(
        self, sqs: Any, queues: dict[str, str]
    ) -> None:
        pool = Pool()
        sqs.send_message(
            QueueUrl=queues["executor"],
            MessageBody=json.dumps(
                {
                    "handled_by": SERVICE,
                    "task": "summarize_note",
                    "body": {"note_id": "note_1"},
                    "params": {"page": "2"},
                    "headers": {"x-request-id": "req_1"},
                    "scheduled_time": None,
                }
            ),
        )

        await _drain_pool(pool, until=lambda: len(pool.commands) == 1)

        assert pool.commands == [
            {"body": {"note_id": "note_1"}, "params": {"page": "2"}, "request_id": "req_1", "attempt": 1}
        ]

    async def test_a_redelivered_command_reaches_its_route_as_its_next_attempt(
        self, sqs: Any, queues: dict[str, str]
    ) -> None:
        sqs.set_queue_attributes(QueueUrl=queues["executor"], Attributes={"VisibilityTimeout": "0"})
        pool = Pool()
        pool.refusals = 1
        sqs.send_message(
            QueueUrl=queues["executor"],
            MessageBody=json.dumps({"handled_by": SERVICE, "task": "summarize_note", "body": {}}),
        )

        await _drain_pool(pool, until=lambda: len(pool.commands) == 2)

        assert [command["attempt"] for command in pool.commands] == [1, 2]

    async def test_a_handled_command_is_deleted_from_the_queue(self, sqs: Any, queues: dict[str, str]) -> None:
        pool = Pool()
        sqs.send_message(
            QueueUrl=queues["executor"],
            MessageBody=json.dumps({"handled_by": SERVICE, "task": "summarize_note", "body": {}}),
        )

        await _drain_pool(pool, until=lambda: len(pool.commands) == 1)

        assert _remaining(sqs, queues["executor"]) == 0

    async def test_a_refused_command_is_left_on_the_queue_for_redrive(self, sqs: Any, queues: dict[str, str]) -> None:
        pool = Pool()
        pool.refuse = True
        sqs.send_message(
            QueueUrl=queues["executor"],
            MessageBody=json.dumps({"handled_by": SERVICE, "task": "summarize_note", "body": {}}),
        )

        await _drain_pool(pool, until=lambda: len(pool.commands) >= 1)

        assert _remaining(sqs, queues["executor"]) == 1

    async def test_a_command_received_before_its_scheduled_time_goes_back_on_the_queue_delayed(
        self, sqs: Any, queues: dict[str, str]
    ) -> None:
        pool = Pool()
        sqs.send_message(
            QueueUrl=queues["executor"],
            MessageBody=json.dumps(
                {
                    "handled_by": SERVICE,
                    "task": "summarize_note",
                    "body": {},
                    "scheduled_time": (datetime.now(UTC) + timedelta(hours=2)).isoformat(),
                }
            ),
        )

        await _drain_pool(
            pool,
            until=lambda: _delayed(sqs, queues["executor"]) == 1 and _remaining(sqs, queues["executor"]) == 0,
        )

        assert pool.commands == []

    async def test_a_command_whose_scheduled_time_has_passed_is_delivered(
        self, sqs: Any, queues: dict[str, str]
    ) -> None:
        pool = Pool()
        sqs.send_message(
            QueueUrl=queues["executor"],
            MessageBody=json.dumps(
                {
                    "handled_by": SERVICE,
                    "task": "summarize_note",
                    "body": {"note_id": "note_1"},
                    "scheduled_time": (datetime.now(UTC) - timedelta(seconds=1)).isoformat(),
                }
            ),
        )

        await _drain_pool(pool, until=lambda: len(pool.commands) == 1)

        assert pool.commands[0]["body"] == {"note_id": "note_1"}

    async def test_a_batch_of_stream_records_becomes_one_delivery_each(self, sqs: Any, queues: dict[str, str]) -> None:
        pool = Pool()
        records = [
            {"eventName": "INSERT", "dynamodb": {"NewImage": {"id": {"S": "note_1"}}}},
            {"eventName": "MODIFY", "dynamodb": {"NewImage": {"id": {"S": "note_2"}}}},
        ]
        sqs.send_message(QueueUrl=queues["trigger"], MessageBody=json.dumps(records))

        await _drain_pool(pool, until=lambda: len(pool.triggers) == 2)

        assert pool.triggers == records


class TestSurvivingSqsFailures:
    async def test_a_message_whose_delete_fails_leaves_the_pool_handling_the_others(
        self, sqs: Any, queues: dict[str, str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pool = Pool()
        _fail_sqs(monkeypatch, operation="delete_message", times=1)
        for note_id in ("note_1", "note_2", "note_3"):
            sqs.send_message(
                QueueUrl=queues["executor"],
                MessageBody=json.dumps({"handled_by": SERVICE, "task": "summarize_note", "body": {"note_id": note_id}}),
            )

        await _drain_pool(pool, until=lambda: len(pool.commands) == 3 and _remaining(sqs, queues["executor"]) == 1)

        assert sorted(command["body"]["note_id"] for command in pool.commands) == ["note_1", "note_2", "note_3"]
        assert _remaining(sqs, queues["executor"]) == 1

    async def test_a_receive_that_fails_is_retried_after_a_pause(
        self, sqs: Any, queues: dict[str, str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(pools, "RECEIVE_RETRY_SECONDS", 0.05)
        pool = Pool()
        _fail_sqs(monkeypatch, operation="receive_message", times=3)
        sqs.send_message(
            QueueUrl=queues["executor"],
            MessageBody=json.dumps({"handled_by": SERVICE, "task": "summarize_note", "body": {"note_id": "note_1"}}),
        )

        await _drain_pool(pool, until=lambda: len(pool.commands) == 1)

        assert pool.commands[0]["body"] == {"note_id": "note_1"}


class TestKeepingMessagesInvisible:
    async def test_a_message_being_handled_stays_invisible_past_its_visibility_timeout(
        self, sqs: Any, queues: dict[str, str]
    ) -> None:
        sqs.set_queue_attributes(QueueUrl=queues["executor"], Attributes={"VisibilityTimeout": "2"})
        pool = Pool()
        held = pool.held = asyncio.Event()
        sqs.send_message(
            QueueUrl=queues["executor"],
            MessageBody=json.dumps({"handled_by": SERVICE, "task": "summarize_note", "body": {}}),
        )

        competing = asyncio.ensure_future(
            _competing_receive(sqs, queues["executor"], once=lambda: len(pool.commands) == 1, after=3)
        )
        competing.add_done_callback(lambda _: held.set())
        await _drain_pool(pool, until=lambda: competing.done() and _remaining(sqs, queues["executor"]) == 0)

        assert competing.result() == []
        assert len(pool.commands) == 1

    async def test_a_message_waiting_for_a_free_handler_stays_invisible_past_its_visibility_timeout(
        self, sqs: Any, queues: dict[str, str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("CONTAINER_CONCURRENCY", "1")
        sqs.set_queue_attributes(QueueUrl=queues["executor"], Attributes={"VisibilityTimeout": "2"})
        pool = Pool()
        held = pool.held = asyncio.Event()
        sqs.send_message_batch(
            QueueUrl=queues["executor"],
            Entries=[
                {
                    "Id": note_id,
                    "MessageBody": json.dumps({"handled_by": SERVICE, "task": "summarize_note", "body": {}}),
                }
                for note_id in ("note_1", "note_2")
            ],
        )

        competing = asyncio.ensure_future(
            _competing_receive(sqs, queues["executor"], once=lambda: len(pool.commands) == 1, after=3)
        )
        competing.add_done_callback(lambda _: held.set())
        await _drain_pool(pool, until=lambda: competing.done() and _remaining(sqs, queues["executor"]) == 0)

        assert competing.result() == []
        assert len(pool.commands) == 2

    async def test_a_handler_that_outlives_the_handler_timeout_is_abandoned_and_its_message_delivered_again(
        self, sqs: Any, queues: dict[str, str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("HANDLER_TIMEOUT", "0.5")
        sqs.set_queue_attributes(QueueUrl=queues["executor"], Attributes={"VisibilityTimeout": "1"})
        pool = Pool()
        pool.held = asyncio.Event()
        sqs.send_message(
            QueueUrl=queues["executor"],
            MessageBody=json.dumps({"handled_by": SERVICE, "task": "summarize_note", "body": {}}),
        )

        await _drain_pool(pool, until=lambda: len(pool.commands) == 2)

        assert [command["attempt"] for command in pool.commands] == [1, 2]
        assert pool.abandoned == 2


class TestStopping:
    async def test_a_message_received_while_the_pool_stops_is_handled_before_it_exits(
        self, sqs: Any, queues: dict[str, str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(pools, "RECEIVE_WAIT_SECONDS", 3)
        pool = Pool()
        driver = asyncio.ensure_future(SqsPoolDriver()(app=pool.app, routes=pool.routes))
        await asyncio.sleep(0.5)

        signal.raise_signal(signal.SIGTERM)
        await asyncio.to_thread(
            sqs.send_message,
            QueueUrl=queues["executor"],
            MessageBody=json.dumps({"handled_by": SERVICE, "task": "summarize_note", "body": {}}),
        )
        await asyncio.wait_for(driver, timeout=DRAIN_TIMEOUT_SECONDS)

        assert len(pool.commands) == 1
        assert _remaining(sqs, queues["executor"]) == 0
