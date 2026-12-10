from collections.abc import Generator
from typing import Any

import httpx
import pytest

from control_plane_provider_gcp.cloud.base import AuthenticatedClient
from control_plane_provider_gcp.cloud.constants import FEATURE_PROJECT_ID
from control_plane_provider_gcp.cloud.project import get_project_id
from control_plane_provider_gcp.jobs import CloudRunJobRunner

JOB_NAME = "devadmin-j-backfill"
EXECUTION_NAME = f"{JOB_NAME}-x7k2p"
CREATOR = "engineer@acme.example.com"


@pytest.fixture
def requested_paths(monkeypatch: pytest.MonkeyPatch) -> Generator[list[str]]:
    paths: list[str] = []

    async def get(self: AuthenticatedClient, path: str, **kwargs: Any) -> httpx.Response:  # noqa: ARG001
        paths.append(path)
        return httpx.Response(
            200,
            json={
                "name": f"projects/{FEATURE_PROJECT_ID}/locations/europe-west1/jobs/{JOB_NAME}/executions/{EXECUTION_NAME}",
                "creator": CREATOR,
                "runningCount": 1,
                "template": {"containers": [{"image": "backfills@sha256:abc", "args": ["run", "known"]}]},
            },
            request=httpx.Request("GET", path),
        )

    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", FEATURE_PROJECT_ID)
    monkeypatch.setattr(AuthenticatedClient, "get", get)
    get_project_id.cache_clear()
    yield paths
    get_project_id.cache_clear()


async def test_an_execution_carries_the_creator_cloud_run_attests(requested_paths: list[str]) -> None:  # noqa: ARG001
    execution = await CloudRunJobRunner().get_execution(job_name=JOB_NAME, execution_id=EXECUTION_NAME)

    assert execution.started_by == CREATOR


async def test_inside_a_job_the_current_execution_is_read_from_cloud_run(
    monkeypatch: pytest.MonkeyPatch, requested_paths: list[str]
) -> None:
    monkeypatch.setenv("CLOUD_RUN_JOB", JOB_NAME)
    monkeypatch.setenv("CLOUD_RUN_EXECUTION", EXECUTION_NAME)

    execution = await CloudRunJobRunner().current_execution()

    assert execution is not None
    assert execution.execution_id == EXECUTION_NAME
    assert execution.job_name == JOB_NAME
    assert execution.started_by == CREATOR
    assert execution.args == ["run", "known"]
    assert requested_paths[0].endswith(f"/jobs/{JOB_NAME}/executions/{EXECUTION_NAME}")


@pytest.mark.parametrize("variable", ["CLOUD_RUN_JOB", "CLOUD_RUN_EXECUTION"])
async def test_without_cloud_runs_job_variables_there_is_no_current_execution(
    monkeypatch: pytest.MonkeyPatch, requested_paths: list[str], variable: str
) -> None:
    monkeypatch.setenv("CLOUD_RUN_JOB", JOB_NAME)
    monkeypatch.setenv("CLOUD_RUN_EXECUTION", EXECUTION_NAME)
    monkeypatch.delenv(variable)

    assert await CloudRunJobRunner().current_execution() is None
    assert requested_paths == []
