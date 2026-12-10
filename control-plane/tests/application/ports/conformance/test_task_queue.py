from collections.abc import Callable
from datetime import UTC, datetime

import pytest

from control_plane._testutils.deployables import a_service
from control_plane.application.ports.taskqueue import ITaskQueue
from control_plane.infrastructure.errors import InfrastructureError, InfrastructureErrorType
from tests.application.ports.conformance.providers import RecordedTask

A_SERVICE = a_service()

SERVICE = A_SERVICE
OTHER_HANDLER = "other"
TASK = "reindex"
SCHEDULED_TIME = datetime(2026, 1, 1, tzinfo=UTC)


class TestTaskUrls:
    def test_the_url_names_the_handler_and_the_task(self, task_queue: ITaskQueue) -> None:
        url = task_queue.get_url(handled_by=SERVICE, task=TASK)

        assert SERVICE in url
        assert url.endswith(TASK)

    def test_params_become_a_query_string_on_the_same_url(self, task_queue: ITaskQueue) -> None:
        without_params = task_queue.get_url(handled_by=SERVICE, task=TASK)

        with_params = task_queue.get_url(handled_by=SERVICE, task=TASK, params={"page": "2"})

        assert with_params == f"{without_params}?page=2"


class TestEnqueueing:
    async def test_add_task_records_the_task(
        self, task_queue: ITaskQueue, read_recorded_tasks: Callable[[], list[RecordedTask]]
    ) -> None:
        await task_queue.add_task(handled_by=SERVICE, task=TASK, body={"note_id": "note_1"})

        recorded = read_recorded_tasks()
        assert [(task.handled_by, task.task) for task in recorded] == [(SERVICE, TASK)]
        assert recorded[0].body == {"note_id": "note_1"}

    async def test_add_task_records_params_headers_and_schedule(
        self, task_queue: ITaskQueue, read_recorded_tasks: Callable[[], list[RecordedTask]]
    ) -> None:
        await task_queue.add_task(
            handled_by=SERVICE,
            task=TASK,
            body={},
            params={"page": "2"},
            headers={"x-request-id": "req_1"},
            scheduled_time=SCHEDULED_TIME,
        )

        recorded = read_recorded_tasks()[0]
        assert recorded.params == {"page": "2"}
        assert recorded.headers == {"x-request-id": "req_1"}
        assert recorded.scheduled_time == SCHEDULED_TIME

    async def test_every_task_is_recorded_in_the_order_it_was_added(
        self, task_queue: ITaskQueue, read_recorded_tasks: Callable[[], list[RecordedTask]]
    ) -> None:
        await task_queue.add_task(handled_by=SERVICE, task=TASK, body={"order": 1})
        await task_queue.add_task(handled_by=SERVICE, task=TASK, body={"order": 2})

        assert [task.body["order"] for task in read_recorded_tasks()] == [1, 2]


class TestNamedTasks:
    async def test_a_name_enqueued_twice_is_delivered_once(
        self, task_queue: ITaskQueue, read_recorded_tasks: Callable[[], list[RecordedTask]]
    ) -> None:
        first = await task_queue.add_task(handled_by=SERVICE, task=TASK, body={"attempt": 1}, name="cmd_1")
        second = await task_queue.add_task(handled_by=SERVICE, task=TASK, body={"attempt": 2}, name="cmd_1")

        assert first is None
        assert second is None
        assert [(task.name, task.body) for task in read_recorded_tasks()] == [("cmd_1", {"attempt": 1})]

    async def test_different_names_are_both_delivered(
        self, task_queue: ITaskQueue, read_recorded_tasks: Callable[[], list[RecordedTask]]
    ) -> None:
        await task_queue.add_task(handled_by=SERVICE, task=TASK, body={}, name="cmd_1")
        await task_queue.add_task(handled_by=SERVICE, task=TASK, body={}, name="cmd_2")

        assert [task.name for task in read_recorded_tasks()] == ["cmd_1", "cmd_2"]

    async def test_unnamed_tasks_are_never_deduplicated(
        self, task_queue: ITaskQueue, read_recorded_tasks: Callable[[], list[RecordedTask]]
    ) -> None:
        await task_queue.add_task(handled_by=SERVICE, task=TASK, body={})
        await task_queue.add_task(handled_by=SERVICE, task=TASK, body={})

        assert len(read_recorded_tasks()) == 2

    async def test_a_name_is_scoped_to_its_task(
        self, task_queue: ITaskQueue, read_recorded_tasks: Callable[[], list[RecordedTask]]
    ) -> None:
        await task_queue.add_task(handled_by=SERVICE, task=TASK, body={}, name="cmd_1")
        await task_queue.add_task(handled_by=SERVICE, task="summarize", body={}, name="cmd_1")

        assert [task.task for task in read_recorded_tasks()] == [TASK, "summarize"]

    async def test_a_name_is_scoped_to_its_handler(
        self, task_queue: ITaskQueue, read_recorded_tasks: Callable[[], list[RecordedTask]]
    ) -> None:
        await task_queue.add_task(handled_by=SERVICE, task=TASK, body={}, name="cmd_1")
        await task_queue.add_task(handled_by=OTHER_HANDLER, task=TASK, body={}, name="cmd_1")

        assert sorted(task.handled_by for task in read_recorded_tasks()) == sorted([SERVICE, OTHER_HANDLER])

    async def test_a_scheduled_named_task_is_delivered_once_at_its_time(
        self, task_queue: ITaskQueue, read_recorded_tasks: Callable[[], list[RecordedTask]]
    ) -> None:
        await task_queue.add_task(handled_by=SERVICE, task=TASK, body={}, scheduled_time=SCHEDULED_TIME, name="cmd_1")
        await task_queue.add_task(handled_by=SERVICE, task=TASK, body={}, scheduled_time=SCHEDULED_TIME, name="cmd_1")

        assert [(task.name, task.scheduled_time) for task in read_recorded_tasks()] == [("cmd_1", SCHEDULED_TIME)]

    @pytest.mark.parametrize("name", ["", "cmd.1", "cmd/1", "x" * 129])
    async def test_a_name_outside_the_portable_pattern_is_refused(self, task_queue: ITaskQueue, name: str) -> None:
        with pytest.raises(InfrastructureError) as exc_info:
            await task_queue.add_task(handled_by=SERVICE, task=TASK, body={}, name=name)

        assert exc_info.value.error_type == InfrastructureErrorType.VALIDATION_ERROR
