import os
from collections.abc import Generator
from typing import Any

import pytest

from control_plane._testutils.deployables import a_service
from control_plane.domain.events.base import EventID, EventPayload
from control_plane.domain.value_objects.users import OrganizationID
from control_plane.infrastructure.unit_of_work import unit_of_work
from control_plane.providers.local.database import LocalDatabase
from control_plane.providers.local.provider import PROVIDER as LOCAL_PROVIDER
from control_plane.providers.registry import reset_cloud_provider, set_cloud_provider
from library.domain.commands.base import CommandID, CommandPayload
from library.infrastructure.outbox import CommandDispatcher, EventPublisher

ORGANIZATION_ID = OrganizationID("org_outbox")
OTHER_ORGANIZATION_ID = OrganizationID("org_other")


class PaintWidget(CommandPayload):
    HANDLED_BY = a_service()

    widget_id: str


class WidgetPainted(EventPayload):
    widget_id: str


@pytest.fixture(autouse=True)
def _local_provider(monkeypatch: pytest.MonkeyPatch) -> Generator[None]:  # pyright: ignore[reportUnusedFunction]
    monkeypatch.setenv("SERVICE", a_service())
    monkeypatch.delenv("FEATURE_ENVIRONMENT", raising=False)
    LocalDatabase.clear()
    set_cloud_provider(LOCAL_PROVIDER)
    yield
    reset_cloud_provider()
    LocalDatabase.clear()


def _stored(collection: str) -> dict[str, dict[str, Any]]:
    stored = LocalDatabase.read_all(
        collection_id=f"{os.getenv('FEATURE_ENVIRONMENT', '')}{a_service().value}_{collection}"
    )
    return {document_id: document.data for document_id, document in stored.items()}


async def test_commands_stay_in_one_flat_collection_the_change_feed_can_watch() -> None:
    dispatcher = CommandDispatcher()

    async with unit_of_work():
        await dispatcher.save(PaintWidget(widget_id="widget-1"), organization_id=ORGANIZATION_ID)
        await dispatcher.save(PaintWidget(widget_id="widget-2"), organization_id=OTHER_ORGANIZATION_ID)

    assert len(_stored("commands")) == 2
    assert LocalDatabase.read_all(collection_id=f"{a_service().value}_{ORGANIZATION_ID}_commands") == {}


async def test_a_dispatched_command_carries_its_organization_as_the_partition_value() -> None:
    dispatcher = CommandDispatcher()

    async with unit_of_work():
        command_id = await dispatcher.save(PaintWidget(widget_id="widget-1"), organization_id=ORGANIZATION_ID)

    stored = _stored("commands")
    assert command_id in stored
    assert stored[command_id]["organization_id"] == ORGANIZATION_ID


async def test_a_published_event_carries_its_organization_as_the_partition_value() -> None:
    publisher = EventPublisher()

    async with unit_of_work():
        event_id = await publisher.save(WidgetPainted(widget_id="widget-1"), organization_id=ORGANIZATION_ID)

    stored = _stored("events")
    assert event_id in stored
    assert stored[event_id]["organization_id"] == ORGANIZATION_ID


async def test_a_command_and_an_event_for_one_organization_share_a_partition_value() -> None:
    dispatcher = CommandDispatcher()
    publisher = EventPublisher()

    async with unit_of_work():
        await dispatcher.save(PaintWidget(widget_id="widget-1"), organization_id=ORGANIZATION_ID)
        await publisher.save(WidgetPainted(widget_id="widget-1"), organization_id=ORGANIZATION_ID)

    partitions = {
        *(document["organization_id"] for document in _stored("commands").values()),
        *(document["organization_id"] for document in _stored("events").values()),
    }
    assert partitions == {ORGANIZATION_ID}


async def test_two_organizations_do_not_share_a_partition_value() -> None:
    dispatcher = CommandDispatcher()

    async with unit_of_work():
        await dispatcher.save(PaintWidget(widget_id="widget-1"), organization_id=ORGANIZATION_ID)
        await dispatcher.save(PaintWidget(widget_id="widget-2"), organization_id=OTHER_ORGANIZATION_ID)

    partitions = {document["organization_id"] for document in _stored("commands").values()}
    assert partitions == {ORGANIZATION_ID, OTHER_ORGANIZATION_ID}


async def test_an_aborted_unit_of_work_dispatches_nothing() -> None:
    dispatcher = CommandDispatcher()

    with pytest.raises(RuntimeError):
        async with unit_of_work():
            await dispatcher.save(PaintWidget(widget_id="widget-1"), organization_id=ORGANIZATION_ID)
            raise RuntimeError

    assert _stored("commands") == {}


async def test_quick_save_writes_without_a_unit_of_work() -> None:
    dispatcher = CommandDispatcher()

    command_id = await dispatcher.quick_save(PaintWidget(widget_id="widget-1"), organization_id=ORGANIZATION_ID)

    assert command_id in _stored("commands")


async def test_a_command_saved_if_absent_is_created_once_and_never_overwritten() -> None:
    dispatcher = CommandDispatcher()
    command_id = CommandID.from_json("summarize:note-1")

    first = await dispatcher.save_if_absent(
        PaintWidget(widget_id="widget-1"), organization_id=ORGANIZATION_ID, command_id=command_id, delay_seconds=30
    )
    second = await dispatcher.save_if_absent(
        PaintWidget(widget_id="widget-2"), organization_id=ORGANIZATION_ID, command_id=command_id, delay_seconds=0
    )

    assert (first, second) == (True, False)
    stored = _stored("commands")[command_id]
    assert (stored["payload"]["widget_id"], stored["delay_seconds"]) == ("widget-1", 30)


async def test_a_stored_command_names_the_deployable_its_payload_is_handled_by() -> None:
    dispatcher = CommandDispatcher()

    async with unit_of_work():
        command_id = await dispatcher.save(PaintWidget(widget_id="widget-1"), organization_id=ORGANIZATION_ID)

    assert _stored("commands")[command_id]["handled_by"] == a_service()


async def test_an_event_saved_if_absent_is_created_once_and_never_overwritten() -> None:
    publisher = EventPublisher()
    event_id = EventID.from_json("summarized:note-1")

    first = await publisher.save_if_absent(
        WidgetPainted(widget_id="widget-1"), organization_id=ORGANIZATION_ID, event_id=event_id
    )
    second = await publisher.save_if_absent(
        WidgetPainted(widget_id="widget-2"), organization_id=ORGANIZATION_ID, event_id=event_id
    )

    assert (first, second) == (True, False)
    assert _stored("events")[event_id]["payload"]["widget_id"] == "widget-1"
