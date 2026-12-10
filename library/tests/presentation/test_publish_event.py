from unittest.mock import AsyncMock

import pytest

from control_plane._testutils.cache import FakeAsyncCache
from control_plane._testutils.deployables import a_service
from control_plane.domain.events.base import EventID, EventRead
from library.presentation.service.triggers.publish_event import publish_event


async def test_a_delivery_after_a_failed_publish_still_publishes() -> None:
    event_bus = AsyncMock()
    event_bus.publish.side_effect = [RuntimeError("503"), ["message_1"]]
    event_store = AsyncMock()
    cache = FakeAsyncCache()
    event = EventRead(
        id=EventID(),
        organization_id=None,
        published_at=None,
        payload={"widget_id": "widget_1"},
        name="WidgetCreated",
    )

    async def deliver() -> None:
        await publish_event.handler(
            event=event,
            event_bus=event_bus,
            event_store=event_store,
            cache=cache,
            service=a_service(),
            topic_name="testdomain_events",
        )

    with pytest.raises(RuntimeError):
        await deliver()
    await deliver()

    assert event_bus.publish.await_count == 2
    event_store.field_set.assert_awaited_once()
