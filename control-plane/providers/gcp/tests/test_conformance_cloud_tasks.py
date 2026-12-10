import base64
import json
import re
from collections.abc import Generator
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from urllib.parse import parse_qsl, urlsplit

import pytest
from httpx import Request, Response

from control_plane_provider_gcp.cloud.base import AuthenticatedClient
from control_plane_provider_gcp.cloud.constants import FEATURE_PROJECT_ID, REGION
from control_plane_provider_gcp.cloud.project import get_project_id
from control_plane_provider_gcp.provider import GcpProvider
from tests.application.ports.conformance.providers import ProviderUnderTest, RecordedTask
from tests.application.ports.conformance.test_task_queue import (
    OTHER_HANDLER,
    SERVICE,
    TASK,
    TestEnqueueing,
    TestNamedTasks,
    TestTaskUrls,
)

OTHER_TASK = "summarize"
QUEUES = {
    f"{SERVICE}:{TASK}": f"{SERVICE}-{TASK}-0a1b2c3d",
    f"{SERVICE}:{OTHER_TASK}": f"{SERVICE}-{OTHER_TASK}-4e5f6a7b",
    f"{OTHER_HANDLER}:{TASK}": f"{OTHER_HANDLER}-{TASK}-8c9d0e1f",
}
POOLS = {key: "default" for key in QUEUES}
TASKS_PATH = re.compile(rf"/projects/{FEATURE_PROJECT_ID}/locations/{REGION}/queues/(?P<queue>[^/]+)/tasks")
TASK_ID = re.compile(r"[A-Za-z0-9_-]{1,500}")


@dataclass
class FakeCloudTasks:
    accepted: list[tuple[str, dict[str, Any]]] = field(default_factory=list[tuple[str, dict[str, Any]]])

    def clear(self) -> None:
        self.accepted.clear()

    def create_task(self, path: str, task: dict[str, Any], /) -> Response:
        request = Request("POST", f"https://cloudtasks.googleapis.com/v2beta3{path}")
        match = TASKS_PATH.fullmatch(path)
        if match is None:
            return Response(404, request=request)
        queue = match["queue"]
        name = task.get("name")
        if name is not None:
            queue_path = path.removeprefix("/").removesuffix("/tasks")
            task_id = str(name).removeprefix(f"{queue_path}/tasks/")
            if not str(name).startswith(f"{queue_path}/tasks/") or TASK_ID.fullmatch(task_id) is None:
                return Response(400, json={"error": {"status": "INVALID_ARGUMENT"}}, request=request)
            if any(accepted.get("name") == name for _, accepted in self.accepted):
                return Response(409, json={"error": {"status": "ALREADY_EXISTS"}}, request=request)
        self.accepted.append((queue, task))
        return Response(200, json=task, request=request)

    def recorded(self) -> list[RecordedTask]:
        handlers_and_tasks = {queue: key.split(":", 1) for key, queue in QUEUES.items()}
        recorded: list[RecordedTask] = []
        for queue, task in self.accepted:
            handled_by, command = handlers_and_tasks[queue]
            http_request = task["httpRequest"]
            query = urlsplit(str(http_request["url"])).query
            headers = {key: value for key, value in http_request["headers"].items() if key != "Content-Type"}
            recorded.append(
                RecordedTask(
                    handled_by=handled_by,
                    task=command,
                    body=json.loads(base64.b64decode(http_request["body"])),
                    params=dict(parse_qsl(query)) if query else None,
                    headers=headers or None,
                    scheduled_time=datetime.fromisoformat(task["scheduleTime"]) if "scheduleTime" in task else None,
                    name=str(task["name"]).rsplit("/", 1)[-1] if "name" in task else None,
                )
            )
        return recorded


CLOUD_TASKS = FakeCloudTasks()

CLOUD_TASKS_FAKE = ProviderUnderTest(
    name="gcp-cloud-tasks-fake",
    factory=GcpProvider,
    reset=CLOUD_TASKS.clear,
    recorded_tasks=CLOUD_TASKS.recorded,
)

pytestmark = pytest.mark.parametrize(
    "provider_under_test", [CLOUD_TASKS_FAKE], ids=[CLOUD_TASKS_FAKE.name], indirect=True
)


@pytest.fixture(autouse=True)
def cloud_tasks(monkeypatch: pytest.MonkeyPatch) -> Generator[FakeCloudTasks]:
    async def create_task(
        self: AuthenticatedClient,  # noqa: ARG001
        path: str,
        *,
        json: dict[str, Any] | None = None,
        **kwargs: Any,  # noqa: ARG001
    ) -> Response:
        return CLOUD_TASKS.create_task(path, (json or {})["task"])

    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", FEATURE_PROJECT_ID)
    monkeypatch.setenv("EXECUTOR_POOLS_JSON", json.dumps(POOLS))
    monkeypatch.setenv("CLOUD_TASKS_QUEUES_JSON", json.dumps(QUEUES))
    monkeypatch.delenv("FEATURE_ENVIRONMENT", raising=False)
    monkeypatch.setattr(AuthenticatedClient, "post", create_task)
    get_project_id.cache_clear()
    yield CLOUD_TASKS
    get_project_id.cache_clear()


__all__ = ["TestEnqueueing", "TestNamedTasks", "TestTaskUrls"]
