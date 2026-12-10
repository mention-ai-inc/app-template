import json
import re
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from control_plane.infrastructure.errors import InfrastructureError, InfrastructureErrorType
from control_plane_provider_azure import jobs
from control_plane_provider_azure.jobs import (
    JOB_CONTAINER_NAME,
    ContainerAppJobRunner,
    _as_job_execution,  # pyright: ignore[reportPrivateUsage]
    _execution_name_of,  # pyright: ignore[reportPrivateUsage]
)

JOB_NAME = "testadmin-j-backfill"
EXECUTION_ID = f"{JOB_NAME}-x4k9p"
ARGS = ["run", "known-backfill", "--apply"]


def _execution(*, status: str) -> dict[str, Any]:
    return {
        "name": EXECUTION_ID,
        "properties": {
            "status": status,
            "startTime": "2026-07-26T10:00:05Z",
            "endTime": "2026-07-26T10:01:00Z",
            "template": {"containers": [{"name": "job", "args": ARGS}]},
        },
    }


class TestExecutionNames:
    def test_a_started_job_names_its_execution(self) -> None:
        assert _execution_name_of({"name": EXECUTION_ID}, job_name=JOB_NAME) == EXECUTION_ID

    def test_an_execution_name_is_prefixed_with_its_job(self) -> None:
        assert _execution_name_of({"name": EXECUTION_ID}, job_name=JOB_NAME).startswith(f"{JOB_NAME}-")

    def test_a_start_that_named_nothing_is_not_found(self) -> None:
        with pytest.raises(InfrastructureError) as error:
            _execution_name_of({}, job_name=JOB_NAME)

        assert error.value.error_type == InfrastructureErrorType.NOT_FOUND_ERROR


class TestExecutionStatus:
    def test_a_succeeded_execution_reports_success(self) -> None:
        execution = _as_job_execution(_execution(status="Succeeded"), execution_id=EXECUTION_ID, job_name=JOB_NAME)

        assert execution.status == "succeeded"
        assert execution.succeeded_count == 1

    @pytest.mark.parametrize("status", ["Failed", "Degraded", "Stopped", "Cancelled"])
    def test_every_unhappy_ending_is_a_failure(self, status: str) -> None:
        execution = _as_job_execution(_execution(status=status), execution_id=EXECUTION_ID, job_name=JOB_NAME)

        assert execution.status == "failed"
        assert execution.failed_count == 1

    @pytest.mark.parametrize("status", ["Running", "Processing"])
    def test_a_live_execution_is_running(self, status: str) -> None:
        execution = _as_job_execution(_execution(status=status), execution_id=EXECUTION_ID, job_name=JOB_NAME)

        assert execution.status == "running"

    def test_an_unrecognised_status_is_pending_rather_than_terminal(self) -> None:
        execution = _as_job_execution(_execution(status="Unknown"), execution_id=EXECUTION_ID, job_name=JOB_NAME)

        assert execution.status == "pending"


class TestExecutionDetail:
    def test_the_arguments_come_from_the_container_override(self) -> None:
        execution = _as_job_execution(_execution(status="Succeeded"), execution_id=EXECUTION_ID, job_name=JOB_NAME)

        assert execution.args == ARGS

    def test_the_timestamps_travel(self) -> None:
        execution = _as_job_execution(_execution(status="Succeeded"), execution_id=EXECUTION_ID, job_name=JOB_NAME)

        assert execution.started_at == datetime(2026, 7, 26, 10, 0, 5, tzinfo=UTC)
        assert execution.completed_at == datetime(2026, 7, 26, 10, 1, tzinfo=UTC)


JOB_MODULE = (
    Path(__file__).parents[4] / "infrastructure/terraform/modules/container-app-job/azurerm_container_app_job.tf"
)
JOB_DEFINITION = {
    "properties": {
        "template": {
            "containers": [
                {
                    "name": "job",
                    "image": "operations0000.azurecr.io/admin@sha256:abc",
                    "command": ["backfill"],
                    "env": [{"name": "FEATURE_ENVIRONMENT", "value": "test"}],
                    "resources": {"cpu": 0.5, "memory": "1Gi"},
                    "probes": [],
                    "volumeMounts": [],
                }
            ]
        }
    }
}


def _job_path(name: str, /) -> str:
    return f"/jobs/{name}"


class _Credential:
    async def get_token(self, *_scopes: str) -> SimpleNamespace:
        return SimpleNamespace(token="token")


@pytest.fixture
def arm(monkeypatch: pytest.MonkeyPatch) -> list[httpx.Request]:
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "GET":
            return httpx.Response(200, json=JOB_DEFINITION)
        return httpx.Response(202, json={"name": EXECUTION_ID})

    transport = httpx.MockTransport(handle)
    real_client = httpx.AsyncClient
    monkeypatch.setattr(jobs.httpx, "AsyncClient", lambda **kwargs: real_client(transport=transport, **kwargs))  # pyright: ignore[reportUnknownLambdaType, reportUnknownArgumentType]
    monkeypatch.setattr(jobs.AzureClients, "credential", lambda: _Credential())
    monkeypatch.setattr(jobs, "arm_endpoint", lambda: "https://management.example")
    monkeypatch.setattr(jobs, "job_resource_path", _job_path)
    return requests


class TestStart:
    async def test_a_start_overrides_the_jobs_own_container_with_its_arguments(self, arm: list[httpx.Request]) -> None:
        execution = await ContainerAppJobRunner().run_job(job_name=JOB_NAME, args=ARGS)

        start = arm[-1]
        assert execution == EXECUTION_ID
        assert start.url.path == f"/jobs/{JOB_NAME}/start"
        assert json.loads(start.content) == {
            "containers": [
                {
                    "name": "job",
                    "image": "operations0000.azurecr.io/admin@sha256:abc",
                    "command": ["backfill"],
                    "env": [{"name": "FEATURE_ENVIRONMENT", "value": "test"}],
                    "resources": {"cpu": 0.5, "memory": "1Gi"},
                    "args": ARGS,
                }
            ]
        }

    async def test_a_job_without_its_container_is_not_found(
        self, arm: list[httpx.Request], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setitem(JOB_DEFINITION["properties"]["template"], "containers", [{"name": "app"}])

        with pytest.raises(InfrastructureError) as error:
            await ContainerAppJobRunner().run_job(job_name=JOB_NAME, args=ARGS)

        assert error.value.error_type == InfrastructureErrorType.NOT_FOUND_ERROR
        assert all(request.method == "GET" for request in arm)

    def test_the_container_name_is_the_one_the_job_module_declares(self) -> None:
        declared = re.search(r'container \{\s*name\s*=\s*"([^"]+)"', JOB_MODULE.read_text())

        assert declared is not None
        assert declared.group(1) == JOB_CONTAINER_NAME


class TestWhoStartedAnExecution:
    def test_the_creator_arm_records_is_the_starter(self) -> None:
        payload = {**_execution(status="Running"), "systemData": {"createdBy": "engineer@acme.example.com"}}

        execution = _as_job_execution(payload, execution_id=EXECUTION_ID, job_name=JOB_NAME)

        assert execution.started_by == "engineer@acme.example.com"

    def test_without_system_data_no_one_is_attested(self) -> None:
        execution = _as_job_execution(_execution(status="Running"), execution_id=EXECUTION_ID, job_name=JOB_NAME)

        assert execution.started_by is None


class TestTheCurrentExecution:
    async def test_inside_a_job_the_current_execution_is_read_from_arm(
        self, arm: list[httpx.Request], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("CONTAINER_APP_JOB_NAME", JOB_NAME)
        monkeypatch.setenv("CONTAINER_APP_JOB_EXECUTION_NAME", EXECUTION_ID)

        execution = await ContainerAppJobRunner().current_execution()

        assert execution is not None
        assert execution.execution_id == EXECUTION_ID
        assert execution.job_name == JOB_NAME
        assert arm[-1].url.path == f"/jobs/{JOB_NAME}/executions/{EXECUTION_ID}"

    @pytest.mark.parametrize("variable", ["CONTAINER_APP_JOB_NAME", "CONTAINER_APP_JOB_EXECUTION_NAME"])
    async def test_without_the_job_variables_there_is_no_current_execution(
        self, arm: list[httpx.Request], monkeypatch: pytest.MonkeyPatch, variable: str
    ) -> None:
        monkeypatch.setenv("CONTAINER_APP_JOB_NAME", JOB_NAME)
        monkeypatch.setenv("CONTAINER_APP_JOB_EXECUTION_NAME", EXECUTION_ID)
        monkeypatch.delenv(variable)

        assert await ContainerAppJobRunner().current_execution() is None
        assert arm == []
