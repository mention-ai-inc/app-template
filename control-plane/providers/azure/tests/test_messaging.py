import base64
import json
from datetime import UTC, datetime

import pytest
from mocks import FakeSender, FakeSendingClient
from pytest_mock import MockerFixture

from control_plane._testutils.deployables import a_service
from control_plane.infrastructure.errors import InfrastructureError, InfrastructureErrorType
from control_plane_provider_azure.messaging import ServiceBusEventBus, ServiceBusTaskQueue, queue_name_for
from control_plane_provider_azure.settings import SERVICE_BUS_NAMESPACE, SERVICE_BUS_QUEUES_JSON

SERVICE = a_service().value
NAMESPACE = "acme.servicebus.windows.net"
QUEUE_NAME = f"{SERVICE}-reindex"
APP_QUEUE_NAME = "channels-deliver-push"
QUEUES_JSON = json.dumps({f"{SERVICE}:reindex": QUEUE_NAME, "channels:deliver_push": APP_QUEUE_NAME})


@pytest.fixture(autouse=True)
def _namespace(monkeypatch: pytest.MonkeyPatch) -> None:  # pyright: ignore[reportUnusedFunction]
    monkeypatch.setenv(SERVICE_BUS_NAMESPACE, NAMESPACE)
    monkeypatch.setenv(SERVICE_BUS_QUEUES_JSON, QUEUES_JSON)


@pytest.fixture
def service_bus(mocker: MockerFixture) -> FakeSendingClient:
    client = FakeSendingClient(sender=FakeSender())
    mocker.patch("control_plane_provider_azure.messaging.AzureClients.service_bus", return_value=client)
    return client


class TestTheEventBus:
    async def test_the_payload_travels_base64_encoded(self, service_bus: FakeSendingClient) -> None:
        await ServiceBusEventBus().publish(
            topic_name="domain_events", messages=[{"data": "the payload", "attributes": {}}]
        )

        assert base64.b64decode(str(service_bus.sender.sent[0])).decode() == "the payload"

    async def test_the_attributes_become_the_application_properties_the_subscription_filters_on(
        self, service_bus: FakeSendingClient
    ) -> None:
        await ServiceBusEventBus().publish(
            topic_name="domain_events",
            messages=[{"data": "x", "attributes": {"event": "EntryPosted", "service": SERVICE}}],
        )

        assert service_bus.sender.sent[0].application_properties == {"event": "EntryPosted", "service": SERVICE}

    async def test_every_message_carries_the_id_that_is_returned_for_it(self, service_bus: FakeSendingClient) -> None:
        message_ids = await ServiceBusEventBus().publish(
            topic_name="domain_events", messages=[{"data": "one"}, {"data": "two"}]
        )

        assert [message.message_id for message in service_bus.sender.sent] == message_ids
        assert len(set(message_ids)) == 2

    async def test_the_messages_reach_the_named_topic(self, service_bus: FakeSendingClient) -> None:
        await ServiceBusEventBus().publish(topic_name="pr7domain_events", messages=[{"data": "x"}])

        assert service_bus.topics == ["pr7domain_events"]

    async def test_publishing_nothing_touches_no_topic(self, service_bus: FakeSendingClient) -> None:
        assert await ServiceBusEventBus().publish(topic_name="domain_events", messages=[]) == []
        assert service_bus.topics == []


class TestTheTaskQueue:
    def test_a_command_is_routed_by_the_queue_the_estate_declared(self) -> None:
        assert queue_name_for(handled_by=SERVICE, task="reindex") == QUEUE_NAME

    def test_a_command_an_app_handles_is_routed_by_the_app_s_queue_the_same_way(self) -> None:
        assert queue_name_for(handled_by="channels", task="deliver_push") == APP_QUEUE_NAME

    async def test_a_task_an_app_handles_is_sent_to_the_app_s_queue(self, service_bus: FakeSendingClient) -> None:
        await ServiceBusTaskQueue().add_task(handled_by="channels", task="deliver_push", body={}, name="cmd_1")

        assert service_bus.queues == [APP_QUEUE_NAME]

    def test_an_undeclared_command_has_nowhere_to_go(self) -> None:
        with pytest.raises(InfrastructureError, match="No Service Bus queue is declared"):
            queue_name_for(handled_by=SERVICE, task="absent")

    def test_the_url_names_the_queue_and_the_command(self) -> None:
        url = ServiceBusTaskQueue().get_url(handled_by=SERVICE, task="reindex")

        assert url == f"sb://{NAMESPACE}/{QUEUE_NAME}/commands/reindex"

    def test_params_become_a_query_string_on_the_same_url(self) -> None:
        queue = ServiceBusTaskQueue()

        assert queue.get_url(handled_by=SERVICE, task="reindex", params={"page": "2"}) == (
            f"{queue.get_url(handled_by=SERVICE, task='reindex')}?page=2"
        )

    async def test_the_body_params_and_headers_travel_with_the_message(self, service_bus: FakeSendingClient) -> None:
        await ServiceBusTaskQueue().add_task(
            handled_by=SERVICE,
            task="reindex",
            body={"note_id": "note_1"},
            params={"command_id": "cmd_1"},
            headers={"x-invoking-service": SERVICE},
        )

        sent = service_bus.sender.sent[0]
        assert service_bus.queues == [QUEUE_NAME]
        assert json.loads(str(sent)) == {"note_id": "note_1"}
        assert json.loads(sent.application_properties["params"]) == {"command_id": "cmd_1"}
        assert json.loads(sent.application_properties["headers"]) == {"x-invoking-service": SERVICE}

    async def test_a_delay_becomes_a_scheduled_enqueue_time(self, service_bus: FakeSendingClient) -> None:
        scheduled_time = datetime(2026, 1, 1, tzinfo=UTC)

        await ServiceBusTaskQueue().add_task(handled_by=SERVICE, task="reindex", body={}, scheduled_time=scheduled_time)

        assert service_bus.sender.sent[0].scheduled_enqueue_time_utc == scheduled_time

    async def test_an_immediate_task_is_not_scheduled(self, service_bus: FakeSendingClient) -> None:
        await ServiceBusTaskQueue().add_task(handled_by=SERVICE, task="reindex", body={})

        assert service_bus.sender.sent[0].scheduled_enqueue_time_utc is None


class TestNamedTasks:
    async def test_the_name_is_the_message_id_service_bus_detects_duplicates_by(
        self, service_bus: FakeSendingClient
    ) -> None:
        await ServiceBusTaskQueue().add_task(handled_by=SERVICE, task="reindex", body={}, name="cmd_1")

        assert service_bus.sender.sent[0].message_id == "cmd_1"

    async def test_a_named_scheduled_task_keeps_both_its_name_and_its_delay(
        self, service_bus: FakeSendingClient
    ) -> None:
        scheduled_time = datetime(2026, 1, 1, tzinfo=UTC)

        await ServiceBusTaskQueue().add_task(
            handled_by=SERVICE, task="reindex", body={}, scheduled_time=scheduled_time, name="cmd_1"
        )

        sent = service_bus.sender.sent[0]
        assert (sent.message_id, sent.scheduled_enqueue_time_utc) == ("cmd_1", scheduled_time)

    async def test_unnamed_tasks_get_message_ids_of_their_own(self, service_bus: FakeSendingClient) -> None:
        await ServiceBusTaskQueue().add_task(handled_by=SERVICE, task="reindex", body={})
        await ServiceBusTaskQueue().add_task(handled_by=SERVICE, task="reindex", body={})

        assert len({message.message_id for message in service_bus.sender.sent}) == 2

    @pytest.mark.parametrize("name", ["", "cmd.1", "cmd/1", "x" * 129])
    async def test_a_name_outside_the_portable_pattern_is_refused_before_anything_is_sent(
        self, service_bus: FakeSendingClient, name: str
    ) -> None:
        with pytest.raises(InfrastructureError) as exc_info:
            await ServiceBusTaskQueue().add_task(handled_by=SERVICE, task="reindex", body={}, name=name)

        assert exc_info.value.error_type == InfrastructureErrorType.VALIDATION_ERROR
        assert service_bus.sender.sent == []
