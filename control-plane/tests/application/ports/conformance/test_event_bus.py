import base64
import json
from collections.abc import Callable

import httpx
import pytest
from fastapi import APIRouter, FastAPI

from control_plane._testutils.deployables import a_service
from control_plane.application.audit.context import AuditContext, get_audit_context
from control_plane.application.ports.eventbus import IEventBus, OutboundMessage
from control_plane.domain.audit.actor import AuditActor, AuditActorType
from control_plane.presentation.api import error_handling
from control_plane.presentation.api.error_handling import ExceptionHandlingRoute
from tests.application.ports.conformance.providers import RecordedMessage

A_SERVICE = a_service()

TOPIC_NAME = "conformance-topic"
LISTENER_PATH = "/events/conformance_listener"
ACTOR = AuditActor(
    actor_type=AuditActorType.USER,
    actor_id="user_conformance",
    actor_email="conformance@example.com",
    actor_role="member",
    impersonated_by=None,
)
CORRELATION_ID = "correlation_conformance"
CAUSATION_ID = "causation_conformance"
ORGANIZATION_ID = "org_conformance"


def _messages() -> list[OutboundMessage]:
    return [
        {"data": "first payload", "attributes": {"event": f"{A_SERVICE}.created", "service": A_SERVICE}},
        {"data": "second payload", "attributes": {"event": f"{A_SERVICE}.updated", "service": A_SERVICE}},
    ]


class TestPublishing:
    async def test_publish_returns_one_id_per_message(self, event_bus: IEventBus) -> None:
        message_ids = await event_bus.publish(topic_name=TOPIC_NAME, messages=_messages())

        assert len(message_ids) == 2

    async def test_publish_returns_distinct_ids(self, event_bus: IEventBus) -> None:
        message_ids = await event_bus.publish(topic_name=TOPIC_NAME, messages=_messages())

        assert len(set(message_ids)) == len(message_ids)

    async def test_publishing_nothing_returns_nothing(self, event_bus: IEventBus) -> None:
        assert await event_bus.publish(topic_name=TOPIC_NAME, messages=[]) == []


class TestWhatReachesTheTopic:
    async def test_the_messages_reach_the_named_topic(
        self, event_bus: IEventBus, read_recorded_messages: Callable[[], list[RecordedMessage]]
    ) -> None:
        await event_bus.publish(topic_name=TOPIC_NAME, messages=_messages())

        assert [recorded.topic_name for recorded in read_recorded_messages()] == [TOPIC_NAME, TOPIC_NAME]

    async def test_attributes_survive_the_publish(
        self, event_bus: IEventBus, read_recorded_messages: Callable[[], list[RecordedMessage]]
    ) -> None:
        await event_bus.publish(topic_name=TOPIC_NAME, messages=_messages())

        assert [recorded.attributes["event"] for recorded in read_recorded_messages()] == [
            f"{A_SERVICE}.created",
            f"{A_SERVICE}.updated",
        ]

    async def test_the_payload_travels_base64_encoded(
        self, event_bus: IEventBus, read_recorded_messages: Callable[[], list[RecordedMessage]]
    ) -> None:
        await event_bus.publish(topic_name=TOPIC_NAME, messages=_messages())

        assert [base64.b64decode(recorded.data).decode() for recorded in read_recorded_messages()] == [
            "first payload",
            "second payload",
        ]

    async def test_the_returned_ids_identify_the_recorded_messages(
        self, event_bus: IEventBus, read_recorded_messages: Callable[[], list[RecordedMessage]]
    ) -> None:
        message_ids = await event_bus.publish(topic_name=TOPIC_NAME, messages=_messages())

        assert [recorded.message_id for recorded in read_recorded_messages()] == message_ids


def _delivered_context_message() -> OutboundMessage:
    return {
        "data": json.dumps({"note_id": "note_conformance"}),
        "attributes": {
            "service": A_SERVICE,
            "event": "NoteCreated",
            "event_id": "event_conformance",
            "organization_id": ORGANIZATION_ID,
            "actor": ACTOR.model_dump_json(),
            "correlation_id": CORRELATION_ID,
            "causation_id": CAUSATION_ID,
        },
    }


class TestDeliveredAttributes:
    async def test_a_delivered_message_gives_back_the_attributes_it_was_published_with(
        self, event_bus: IEventBus, read_delivered_messages: Callable[[], list[bytes]]
    ) -> None:
        await event_bus.publish(topic_name=TOPIC_NAME, messages=[_delivered_context_message()])
        (body,) = read_delivered_messages()

        attributes = event_bus.delivered_attributes(body)

        assert {
            name: attributes.get(name) for name in ("actor", "correlation_id", "causation_id", "organization_id")
        } == {
            "actor": ACTOR.model_dump_json(),
            "correlation_id": CORRELATION_ID,
            "causation_id": CAUSATION_ID,
            "organization_id": ORGANIZATION_ID,
        }

    @pytest.mark.parametrize("body", [b"", b"not json", b"[]", b'{"message": "text"}', b"\xff\xfe"])
    def test_a_body_that_is_no_delivered_message_has_no_attributes(self, event_bus: IEventBus, body: bytes) -> None:
        assert event_bus.delivered_attributes(body) == {}

    async def test_a_failing_listener_keeps_the_actor_correlation_causation_and_organization_it_was_published_with(
        self,
        event_bus: IEventBus,
        read_delivered_messages: Callable[[], list[bytes]],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("SERVICE", A_SERVICE)
        monkeypatch.setenv("COMPONENT_TYPE", "listener")
        monkeypatch.setenv("COMPONENT_NAME", f"listener-{A_SERVICE}")
        logged_errors: list[str] = []
        monkeypatch.setattr(error_handling.logger, "error", logged_errors.append)
        await event_bus.publish(topic_name=TOPIC_NAME, messages=[_delivered_context_message()])
        (body,) = read_delivered_messages()
        seen: list[AuditContext] = []

        async def failing_listener() -> None:
            context = get_audit_context()
            assert context is not None
            seen.append(AuditContext(**vars(context)))
            raise RuntimeError("the listener failed")

        router = APIRouter(route_class=ExceptionHandlingRoute)
        router.add_api_route(LISTENER_PATH, failing_listener, methods=["POST"])
        app = FastAPI()
        app.include_router(router)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post(LISTENER_PATH, content=body, headers={"content-type": "application/json"})

        assert response.status_code == 500
        assert [(context.actor, context.correlation_id, context.causation_id) for context in seen] == [
            (ACTOR, CORRELATION_ID, CAUSATION_ID)
        ]
        assert [json.loads(error)["organization_id"] for error in logged_errors] == [ORGANIZATION_ID]
