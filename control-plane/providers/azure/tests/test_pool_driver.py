import asyncio
import base64
import json
import os
import signal
from typing import Any

import pytest
from fastapi import FastAPI, Request, Response
from mocks import FakeLockRenewer, FakeMessage, FakeReceiver, FakeServiceBusClient
from pytest_mock import MockerFixture

from control_plane._testutils.deployables import a_service
from control_plane.infrastructure.errors import InfrastructureError
from control_plane.presentation.api.environment import ComponentType
from control_plane_provider_azure.messaging import DELIVERY_COUNT_HEADER, ServiceBusEventBus, ServiceBusTaskQueue
from control_plane_provider_azure.pools import AzurePoolDriver, ServiceBusSource, service_bus_retry_delay_seconds
from control_plane_provider_azure.settings import (
    CHANGE_FEED_TRIGGERS_JSON,
    SERVICE_BUS_QUEUES_JSON,
    SERVICE_BUS_SUBSCRIPTIONS_JSON,
)

SERVICE = a_service().value
QUEUE_NAME = f"{SERVICE}-reindex"
SUBSCRIPTION_NAME = f"{SERVICE}-reindex-0"
TOPIC_NAME = "domain_events"
QUEUES_JSON = json.dumps({f"{SERVICE}:reindex": QUEUE_NAME})
SUBSCRIPTIONS_JSON = json.dumps(
    {f"{SERVICE}:reindex": [{"topic_name": TOPIC_NAME, "subscription_name": SUBSCRIPTION_NAME}]}
)
TRIGGERS_JSON = json.dumps(
    {
        f"{SERVICE}:submit_command": {
            "trigger_name": "submit_command",
            "container_name": SERVICE,
            "lease_container_name": f"{SERVICE}-submit-command-leases",
            "document_type": f"{SERVICE}_commands",
            "max_delivery_attempts": 7,
        }
    }
)


@pytest.fixture
def received() -> list[dict[str, Any]]:
    return []


@pytest.fixture
def pool(received: list[dict[str, Any]]) -> FastAPI:
    app = FastAPI()

    @app.post("/commands/reindex", name="reindex")
    async def reindex(request: Request) -> None:
        received.append(
            {
                "body": (await request.body()).decode(),
                "query": request.url.query,
                "headers": dict(request.headers),
            }
        )

    @app.post("/events/reindex", name="reindex_event")
    async def reindex_event(request: Request) -> None:
        received.append({"body": (await request.body()).decode()})

    return app


@pytest.fixture
def failing_pool() -> FastAPI:
    app = FastAPI()

    @app.post("/commands/reindex", name="reindex")
    async def reindex() -> None:
        raise RuntimeError("the handler blew up")

    return app


@pytest.fixture
def unavailable_pool(received: list[dict[str, Any]]) -> FastAPI:
    app = FastAPI()

    @app.post("/commands/reindex", name="reindex")
    async def reindex(request: Request) -> Response:
        received.append({"attempt": int(request.headers[DELIVERY_COUNT_HEADER])})
        return Response(status_code=503)

    return app


def terminate_this_process() -> None:
    os.kill(os.getpid(), signal.SIGTERM)


class TestRoutingTables:
    def test_an_executor_pool_consumes_the_queue_of_every_command_it_hosts(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(SERVICE_BUS_QUEUES_JSON, QUEUES_JSON)

        sources = AzurePoolDriver().service_bus_sources(
            routes={"reindex": "/commands/reindex"}, component=ComponentType.EXECUTOR
        )

        assert sources == [ServiceBusSource(route_name="reindex", path="/commands/reindex", queue_name=QUEUE_NAME)]

    def test_an_executor_pool_ignores_a_queue_it_does_not_host(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(
            SERVICE_BUS_QUEUES_JSON, json.dumps({**json.loads(QUEUES_JSON), f"{SERVICE}:other": "other"})
        )

        sources = AzurePoolDriver().service_bus_sources(
            routes={"reindex": "/commands/reindex"}, component=ComponentType.EXECUTOR
        )

        assert [source.queue_name for source in sources] == [QUEUE_NAME]

    def test_a_listener_pool_consumes_every_subscription_of_every_listener_it_hosts(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(SERVICE_BUS_SUBSCRIPTIONS_JSON, SUBSCRIPTIONS_JSON)

        sources = AzurePoolDriver().service_bus_sources(
            routes={"reindex": "/events/reindex"}, component=ComponentType.LISTENER
        )

        assert [(source.topic_name, source.subscription_name) for source in sources] == [
            (TOPIC_NAME, SUBSCRIPTION_NAME)
        ]

    def test_a_listener_pool_also_drains_the_dead_letter_sub_queue_when_the_app_has_a_route_for_it(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(SERVICE_BUS_SUBSCRIPTIONS_JSON, SUBSCRIPTIONS_JSON)

        sources = AzurePoolDriver().service_bus_sources(
            routes={
                "reindex": "/events/reindex",
                "reindex_dead_letter": "/events/reindex/deadletter",
            },
            component=ComponentType.LISTENER,
        )

        assert [source.dead_letter for source in sources] == [False, True]

    def test_a_pool_with_nothing_to_consume_refuses_to_start(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(SERVICE_BUS_QUEUES_JSON, QUEUES_JSON)

        with pytest.raises(InfrastructureError, match="No executor in this pool has anything to consume"):
            AzurePoolDriver().service_bus_sources(routes={"other": "/commands/other"}, component=ComponentType.EXECUTOR)

    def test_a_trigger_pool_reads_its_container_leases_and_document_type_from_the_routing_table(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(CHANGE_FEED_TRIGGERS_JSON, TRIGGERS_JSON)

        sources = AzurePoolDriver().change_feed_sources(routes={"submit_command": "/triggers/submit_command"})

        assert [
            (source.container_name, source.lease_container_name, source.document_type, source.max_delivery_attempts)
            for source in sources
        ] == [(SERVICE, f"{SERVICE}-submit-command-leases", f"{SERVICE}_commands", 7)]


class TestReplayingThePushThatNeverArrived:
    def test_a_command_becomes_the_post_cloud_tasks_would_have_made(self) -> None:
        message = FakeMessage(
            body='{"note_id": "note_1"}',
            application_properties={
                "route": "reindex",
                "params": json.dumps({"command_id": "cmd_1"}),
                "headers": json.dumps({"x-invoking-service": SERVICE}),
            },
        )

        path, content, headers = AzurePoolDriver().to_request(
            message=message.as_received(),
            source=ServiceBusSource(route_name="reindex", path="/commands/reindex", queue_name=QUEUE_NAME),
            component=ComponentType.EXECUTOR,
        )

        assert path == "/commands/reindex?command_id=cmd_1"
        assert content == '{"note_id": "note_1"}'
        assert headers["x-invoking-service"] == SERVICE
        assert ServiceBusTaskQueue().delivery_attempt(headers) == 1

    def test_the_first_delivery_is_attempt_one_although_service_bus_counts_no_earlier_delivery(self) -> None:
        message = FakeMessage(delivery_count=0)

        _, _, headers = AzurePoolDriver().to_request(
            message=message.as_received(),
            source=ServiceBusSource(route_name="reindex", path="/commands/reindex", queue_name=QUEUE_NAME),
            component=ComponentType.EXECUTOR,
        )

        assert ServiceBusTaskQueue().delivery_attempt(headers) == 1

    def test_a_redelivery_tells_the_handler_which_attempt_it_is(self) -> None:
        message = FakeMessage(delivery_count=2)

        _, _, headers = AzurePoolDriver().to_request(
            message=message.as_received(),
            source=ServiceBusSource(route_name="reindex", path="/commands/reindex", queue_name=QUEUE_NAME),
            component=ComponentType.EXECUTOR,
        )

        assert ServiceBusTaskQueue().delivery_attempt(headers) == 3

    def test_an_event_s_attributes_are_what_the_event_bus_reads_back_from_the_post(self) -> None:
        message = FakeMessage(
            body=base64.b64encode(b"the payload").decode(),
            application_properties={"event": "EntryPosted", "service": SERVICE, "organization_id": "org_1"},
        )

        _, content, _ = AzurePoolDriver().to_request(
            message=message.as_received(),
            source=ServiceBusSource(route_name="reindex", path="/events/reindex", subscription_name=SUBSCRIPTION_NAME),
            component=ComponentType.LISTENER,
        )

        assert ServiceBusEventBus().delivered_attributes(content.encode()) == {
            "event": "EntryPosted",
            "service": SERVICE,
            "organization_id": "org_1",
        }

    def test_an_event_becomes_the_post_pubsub_would_have_made(self) -> None:
        message = FakeMessage(
            body=base64.b64encode(b"the payload").decode(),
            application_properties={"event": "EntryPosted", "service": SERVICE},
        )

        path, content, _ = AzurePoolDriver().to_request(
            message=message.as_received(),
            source=ServiceBusSource(route_name="reindex", path="/events/reindex", subscription_name=SUBSCRIPTION_NAME),
            component=ComponentType.LISTENER,
        )

        envelope = json.loads(content)
        assert path == "/events/reindex"
        assert base64.b64decode(envelope["data"]).decode() == "the payload"
        assert envelope["attributes"] == {"event": "EntryPosted", "service": SERVICE}
        assert envelope["message_id"] == "message-1"


class TestDelivery:
    async def test_a_command_reaches_the_handler_and_the_message_is_completed(
        self, pool: FastAPI, received: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
    ) -> None:
        receiver = FakeReceiver(
            messages=[
                FakeMessage(
                    body='{"note_id": "note_1"}',
                    application_properties={
                        "params": json.dumps({"command_id": "cmd_1"}),
                        "headers": json.dumps({"x-invoking-service": SERVICE}),
                    },
                )
            ],
            on_empty=terminate_this_process,
        )
        self.__install(mocker, monkeypatch, receiver)

        await AzurePoolDriver()(app=pool, routes={"reindex": "/commands/reindex"})

        assert [entry["body"] for entry in received] == ['{"note_id": "note_1"}']
        assert received[0]["query"] == "command_id=cmd_1"
        assert len(receiver.completed) == 1
        assert receiver.abandoned == []

    async def test_a_failing_handler_abandons_the_message_for_service_bus_to_redeliver(
        self, failing_pool: FastAPI, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
    ) -> None:
        receiver = FakeReceiver(messages=[FakeMessage()], on_empty=terminate_this_process)
        self.__install(mocker, monkeypatch, receiver)

        await AzurePoolDriver()(app=failing_pool, routes={"reindex": "/commands/reindex"})

        assert receiver.completed == []
        assert len(receiver.abandoned) == 1

    async def test_a_failed_delivery_is_held_longer_the_more_attempts_it_has_had_before_it_is_abandoned(
        self,
        unavailable_pool: FastAPI,
        received: list[dict[str, Any]],
        monkeypatch: pytest.MonkeyPatch,
        mocker: MockerFixture,
    ) -> None:
        receiver = FakeReceiver(
            messages=[FakeMessage(delivery_count=0), FakeMessage(delivery_count=1), FakeMessage(delivery_count=3)],
            on_empty=terminate_this_process,
        )
        self.__install(mocker, monkeypatch, receiver)
        held: list[float] = []

        async def recorded_pause(_: asyncio.Event, seconds: float, /) -> None:
            held.append(seconds)

        mocker.patch("control_plane_provider_azure.pools.pause", side_effect=recorded_pause)

        await AzurePoolDriver()(app=unavailable_pool, routes={"reindex": "/commands/reindex"})

        assert sorted(entry["attempt"] for entry in received) == [1, 2, 4]
        assert sorted(held) == [2, 4, 16]
        assert len(receiver.abandoned) == 3
        assert receiver.completed == []

    async def test_a_message_is_not_abandoned_until_its_delay_has_passed(
        self, unavailable_pool: FastAPI, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
    ) -> None:
        receiver = FakeReceiver(messages=[FakeMessage(delivery_count=2)])
        renewers = self.__install(mocker, monkeypatch, receiver)
        during_the_delay: list[tuple[int, int]] = []

        async def recorded_pause(stopping: asyncio.Event, seconds: float, /) -> None:  # noqa: ARG001
            during_the_delay.append((len(receiver.abandoned), len(renewers[0].registered)))
            terminate_this_process()
            await stopping.wait()

        mocker.patch("control_plane_provider_azure.pools.pause", side_effect=recorded_pause)

        await asyncio.wait_for(
            AzurePoolDriver()(app=unavailable_pool, routes={"reindex": "/commands/reindex"}), timeout=5
        )

        assert during_the_delay == [(0, 1)]
        assert len(receiver.abandoned) == 1

    async def test_a_stopping_pool_abandons_a_delayed_message_at_once(
        self, failing_pool: FastAPI, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
    ) -> None:
        receiver = FakeReceiver(messages=[FakeMessage(delivery_count=9)], on_empty=terminate_this_process)
        self.__install(mocker, monkeypatch, receiver)

        await asyncio.wait_for(AzurePoolDriver()(app=failing_pool, routes={"reindex": "/commands/reindex"}), timeout=5)

        assert len(receiver.abandoned) == 1

    def test_the_retry_delay_doubles_from_two_seconds_and_stops_at_a_minute(self) -> None:
        assert [service_bus_retry_delay_seconds(attempt) for attempt in range(1, 9)] == [2, 4, 8, 16, 32, 60, 60, 60]

    async def test_every_message_has_its_lock_renewed_while_the_handler_runs(
        self, pool: FastAPI, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
    ) -> None:
        receiver = FakeReceiver(messages=[FakeMessage()], on_empty=terminate_this_process)
        renewers = self.__install(mocker, monkeypatch, receiver)

        await AzurePoolDriver()(app=pool, routes={"reindex": "/commands/reindex"})

        assert [len(renewer.registered) for renewer in renewers] == [1]

    async def test_a_termination_signal_stops_the_pool(
        self, pool: FastAPI, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
    ) -> None:
        receiver = FakeReceiver(messages=[], on_empty=terminate_this_process)
        self.__install(mocker, monkeypatch, receiver)

        await AzurePoolDriver()(app=pool, routes={"reindex": "/commands/reindex"})

        assert receiver.drained is True

    def __install(
        self, mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch, receiver: FakeReceiver
    ) -> list[FakeLockRenewer]:
        monkeypatch.setenv("COMPONENT_TYPE", ComponentType.EXECUTOR.value)
        monkeypatch.setenv(SERVICE_BUS_QUEUES_JSON, QUEUES_JSON)
        mocker.patch(
            "control_plane_provider_azure.pools.AzureClients.service_bus",
            return_value=FakeServiceBusClient(receivers={QUEUE_NAME: receiver}),
        )

        renewers: list[FakeLockRenewer] = []

        def make_renewer(*args: object, **kwargs: object) -> FakeLockRenewer:
            renewer = FakeLockRenewer(*args, **kwargs)
            renewers.append(renewer)
            return renewer

        mocker.patch("control_plane_provider_azure.pools.AutoLockRenewer", side_effect=make_renewer)
        return renewers


async def test_a_pool_refuses_to_start_when_its_component_type_is_not_declared(
    pool: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("COMPONENT_TYPE", raising=False)

    with pytest.raises(InfrastructureError, match="COMPONENT_TYPE"):
        await AzurePoolDriver()(app=pool, routes={})
