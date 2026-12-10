import base64
from datetime import UTC, datetime

import pytest

from control_plane._testutils.cache import FakeAsyncCache
from control_plane._testutils.deployables import a_service
from control_plane.application.errors import ApplicationError, ApplicationErrorType
from control_plane.application.events import MessageParser
from control_plane.application.ports.cache import IAsyncCache
from control_plane.application.ports.eventbus import InboundEvent
from control_plane.domain.events.base import EventPayload
from control_plane.domain.value_objects.users import OrganizationID


class WidgetCreated(EventPayload):
    organization_id: OrganizationID
    widget_id: str


class WidgetPainted(EventPayload):
    organization_id: OrganizationID
    widget_id: str


class _AliasPayload(EventPayload):
    value: str

    @classmethod
    def event_name(cls) -> str:
        return "AliasEvent"


def _cache() -> IAsyncCache:
    return FakeAsyncCache()


async def _parse[DataT: EventPayload](
    parser: MessageParser[DataT], *, event: str, payload_json: str
) -> InboundEvent[DataT]:
    return await parser.parse(
        encoded_data=base64.b64encode(payload_json.encode()).decode(),
        raw_attributes={"event": event, "service": a_service().value},
        message_id="msg-1",
        publish_time=datetime.now(UTC),
    )


async def test_parses_the_model_named_by_the_event_attribute() -> None:
    parser = MessageParser(data_models=[WidgetCreated, WidgetPainted], cache=_cache())
    painted = WidgetPainted(organization_id=OrganizationID("org_test"), widget_id="widget_1")

    event = await _parse(parser, event="WidgetPainted", payload_json=painted.model_dump_json())

    assert isinstance(event.data, WidgetPainted)
    assert event.data == painted


async def test_rejects_unhandled_event_name() -> None:
    parser = MessageParser(data_models=[WidgetCreated, WidgetPainted], cache=_cache())
    created = WidgetCreated(organization_id=OrganizationID("org_test"), widget_id="widget_1")

    with pytest.raises(ApplicationError) as exc_info:
        await _parse(parser, event="WidgetDiscarded", payload_json=created.model_dump_json())

    assert exc_info.value.error_type == ApplicationErrorType.VALIDATION_ERROR


async def test_uses_event_name_when_it_differs_from_class_name() -> None:
    parser = MessageParser(data_models=[_AliasPayload], cache=_cache())

    event = await _parse(parser, event="AliasEvent", payload_json='{"value": "ok"}')

    assert event.data == _AliasPayload(value="ok")


async def test_a_duplicate_event_id_is_refused_as_a_duplicate_message_when_deduplication_is_on() -> None:
    parser = MessageParser(data_models=[WidgetCreated], cache=_cache(), deduplication_ttl_ms=30_000)
    created = WidgetCreated(organization_id=OrganizationID("org_test"), widget_id="widget_1")

    async def parse_once() -> InboundEvent[WidgetCreated]:
        return await parser.parse(
            encoded_data=base64.b64encode(created.model_dump_json().encode()).decode(),
            raw_attributes={"event": "WidgetCreated", "service": a_service().value, "event_id": "evt_1"},
            message_id="msg-1",
            publish_time=datetime.now(UTC),
        )

    await parse_once()

    with pytest.raises(ApplicationError) as exc_info:
        await parse_once()

    assert exc_info.value.error_type == ApplicationErrorType.DUPLICATE_MESSAGE
