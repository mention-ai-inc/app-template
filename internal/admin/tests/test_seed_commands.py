from collections.abc import Generator
from typing import Any

import pytest
from typer.testing import CliRunner

from admin.client import api, local_jobs
from admin.seed import commands
from control_plane.infrastructure.audit.publisher import AuditEventPublisher
from control_plane.providers.local.operators import LOCAL_CALLER_IDENTITY
from control_plane.providers.local.provider import PROVIDER as LOCAL_PROVIDER
from control_plane.providers.registry import reset_cloud_provider, set_cloud_provider

runner = CliRunner()


@pytest.fixture(autouse=True)
def _on_the_local_provider(monkeypatch: pytest.MonkeyPatch) -> Generator[None]:  # pyright: ignore[reportUnusedFunction]
    monkeypatch.setenv("FEATURE_ENVIRONMENT", "dev")
    monkeypatch.delenv("COMPONENT_TYPE", raising=False)
    monkeypatch.delenv("FEATURE_ENVIRONMENT_SEED_ORGANIZATION_ID", raising=False)
    monkeypatch.setattr(api, "POLL_INTERVAL_SECONDS", 0)
    set_cloud_provider(LOCAL_PROVIDER)
    LOCAL_PROVIDER.job_runner().clear()
    yield
    LOCAL_PROVIDER.job_runner().clear()
    reset_cloud_provider()


@pytest.fixture
def seeds(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    async def run_audited_seed(**kwargs: Any) -> None:
        calls.append(kwargs)

    monkeypatch.setattr(local_jobs, "run_audited_seed", run_audited_seed)
    return calls


@pytest.fixture
def laptop_audit_writes(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    writes: list[dict[str, Any]] = []

    async def record(self: AuditEventPublisher, **kwargs: Any) -> None:  # noqa: ARG001
        writes.append(kwargs)

    monkeypatch.setattr(AuditEventPublisher, "quick_save", record)
    return writes


def test_run_hands_the_organization_and_the_callers_identity_to_the_job(seeds: list[dict[str, Any]]) -> None:
    result = runner.invoke(commands.app, ["--organization-id", "org_seed"])

    assert result.exit_code == 0, result.output
    assert seeds == [{"organization_id": "org_seed", "requested_by": LOCAL_CALLER_IDENTITY}]
    assert LOCAL_PROVIDER.job_runner().executions
    assert next(iter(LOCAL_PROVIDER.job_runner().executions.values())).args == [
        "run",
        "--organization-id",
        "org_seed",
        "--requested-by",
        LOCAL_CALLER_IDENTITY,
    ]


@pytest.mark.usefixtures("seeds")
def test_run_writes_no_audit_record_from_the_laptop(laptop_audit_writes: list[dict[str, Any]]) -> None:
    result = runner.invoke(commands.app, [])

    assert result.exit_code == 0, result.output
    assert laptop_audit_writes == []


def test_inside_the_job_run_seeds_audited(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, Any]] = []

    async def run_audited_seed(**kwargs: Any) -> None:
        calls.append(kwargs)

    monkeypatch.setenv("COMPONENT_TYPE", "job")
    monkeypatch.setattr(commands, "run_audited_seed", run_audited_seed)

    result = runner.invoke(commands.app, ["--organization-id", "org_seed", "--requested-by", "someone"])

    assert result.exit_code == 0, result.output
    assert calls == [{"organization_id": "org_seed", "requested_by": "someone"}]
