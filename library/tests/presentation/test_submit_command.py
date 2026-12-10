from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from typing import ClassVar

import pytest

from control_plane._testutils.deployables import a_service
from control_plane.domain.events.base import EventPayload
from control_plane.domain.value_objects.common import App, Service
from control_plane.domain.value_objects.core import IDValueObject
from control_plane.domain.value_objects.users import OrganizationID
from control_plane.infrastructure.unit_of_work import unit_of_work
from control_plane.providers.local.database import LocalDatabase
from control_plane.providers.local.messaging import LocalTaskQueue
from control_plane.providers.local.provider import PROVIDER as LOCAL_PROVIDER
from control_plane.providers.registry import reset_cloud_provider, set_cloud_provider
from library.domain.aggregates import Aggregate
from library.domain.commands.base import CommandID, CommandPayload, CommandRead
from library.infrastructure.repository import Repository
from library.presentation.service.triggers.submit_command import submit_command

ORGANIZATION_ID = OrganizationID("org_submit")


class ReminderID(IDValueObject):
    PREFIX = "reminder_"


class SendReminder(CommandPayload):
    HANDLED_BY: ClassVar[Service | App] = a_service()

    reminder_id: ReminderID


class Reminder(Aggregate[ReminderID, EventPayload, SendReminder]):
    pass


@pytest.fixture(autouse=True)
def _local_provider(monkeypatch: pytest.MonkeyPatch) -> Generator[None]:  # pyright: ignore[reportUnusedFunction]
    monkeypatch.setenv("SERVICE", a_service())
    monkeypatch.delenv("FEATURE_ENVIRONMENT", raising=False)
    LocalDatabase.clear()
    set_cloud_provider(LOCAL_PROVIDER)
    yield
    reset_cloud_provider()
    LocalDatabase.clear()


async def test_a_redelivered_trigger_that_reissues_the_same_command_enqueues_one_task() -> None:
    task_queue = LocalTaskQueue()
    reminder_id = ReminderID()
    command_id = CommandID.from_json(f"remind:{reminder_id}")

    for _ in range(2):
        await __issue(reminder_id, command_id=command_id)
        await __submit(command_id, task_queue=task_queue)

    assert [(task.name, task.params) for task in task_queue.enqueued] == [(command_id, {"command_id": command_id})]


async def test_two_deliveries_of_one_stored_command_enqueue_one_task() -> None:
    task_queue = LocalTaskQueue()
    command_id = CommandID()
    await __issue(ReminderID(), command_id=command_id)
    command = await __stored(command_id)

    for _ in range(2):
        await __handle(command, task_queue=task_queue)

    assert len(task_queue.enqueued) == 1


async def test_a_submitted_command_is_addressed_to_its_handler_and_carries_its_organization() -> None:
    task_queue = LocalTaskQueue()
    command_id = CommandID()
    await __issue(ReminderID(), command_id=command_id)

    await __submit(command_id, task_queue=task_queue)

    (task,) = task_queue.enqueued
    assert (task.handled_by, task.task) == (a_service(), "send_reminder")
    assert task.headers is not None
    assert task.headers["x-organization-id"] == ORGANIZATION_ID
    assert (await __stored(command_id)).dispatched_at is not None


async def test_a_delayed_command_is_scheduled_its_delay_from_now() -> None:
    task_queue = LocalTaskQueue()
    command_id = CommandID()
    await __issue(ReminderID(), command_id=command_id, delay_seconds=600)
    before = datetime.now(UTC)

    await __submit(command_id, task_queue=task_queue)

    (task,) = task_queue.enqueued
    assert task.scheduled_time is not None
    assert before + timedelta(seconds=600) <= task.scheduled_time <= datetime.now(UTC) + timedelta(seconds=600)


async def test_a_command_already_dispatched_is_not_enqueued_again() -> None:
    task_queue = LocalTaskQueue()
    command_id = CommandID()
    await __issue(ReminderID(), command_id=command_id)
    await __submit(command_id, task_queue=LocalTaskQueue())

    await __submit(command_id, task_queue=task_queue)

    assert task_queue.enqueued == []


async def __issue(reminder_id: ReminderID, /, *, command_id: CommandID, delay_seconds: int = 0) -> None:
    reminder = Reminder(id=reminder_id, organization_id=ORGANIZATION_ID)
    reminder.add_command(SendReminder(reminder_id=reminder_id), command_id=command_id, delay_seconds=delay_seconds)
    async with unit_of_work():
        await Repository[Reminder, ReminderID, EventPayload, SendReminder](
            aggregate=Reminder, identity_type=ReminderID
        ).save(reminder)


async def __stored(command_id: CommandID, /) -> CommandRead:
    store = LOCAL_PROVIDER.document_store(
        collection="commands", model=CommandRead, partition_key_type=OrganizationID, service=a_service()
    )
    return await store.get(document_id=store.to_document_id(command_id))


async def __submit(command_id: CommandID, /, *, task_queue: LocalTaskQueue) -> None:
    await __handle(await __stored(command_id), task_queue=task_queue)


async def __handle(command: CommandRead, /, *, task_queue: LocalTaskQueue) -> None:
    await submit_command.handler(
        command=command,
        command_store=LOCAL_PROVIDER.document_store(
            collection="commands", model=CommandRead, partition_key_type=OrganizationID, service=a_service()
        ),
        task_queue=task_queue,
        service=a_service(),
    )
