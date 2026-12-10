import stat
from collections.abc import Generator
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from admin.backfill import commands
from admin.client import api
from admin.client.local_jobs import BACKFILL_COMMAND_VARIABLE
from control_plane.infrastructure.audit.publisher import AuditEventPublisher
from control_plane.providers.local.operators import LOCAL_CALLER_IDENTITY
from control_plane.providers.local.provider import PROVIDER as LOCAL_PROVIDER
from control_plane.providers.registry import reset_cloud_provider, set_cloud_provider

FAKE_BACKFILL = """#!/bin/bash
echo "args: $*"
"""

runner = CliRunner()


@pytest.fixture(autouse=True)
def _on_the_local_provider(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Generator[None]:  # pyright: ignore[reportUnusedFunction]
    script = tmp_path / "backfill"
    script.write_text(FAKE_BACKFILL)
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv(BACKFILL_COMMAND_VARIABLE, str(script))
    monkeypatch.setenv("FEATURE_ENVIRONMENT", "dev")
    monkeypatch.setattr(api, "POLL_INTERVAL_SECONDS", 0)
    set_cloud_provider(LOCAL_PROVIDER)
    LOCAL_PROVIDER.job_runner().clear()
    yield
    LOCAL_PROVIDER.job_runner().clear()
    reset_cloud_provider()


@pytest.fixture
def laptop_audit_writes(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    writes: list[dict[str, Any]] = []

    async def record(self: AuditEventPublisher, **kwargs: Any) -> None:  # noqa: ARG001
        writes.append(kwargs)

    monkeypatch.setattr(AuditEventPublisher, "quick_save", record)
    return writes


def test_run_hands_the_callers_identity_to_the_job() -> None:
    result = runner.invoke(commands.app, ["run", "fake", "--apply", "--organization-id", "org_1"])

    assert result.exit_code == 0, result.output
    assert f"args: run fake --apply --organization-id org_1 --requested-by {LOCAL_CALLER_IDENTITY}" in result.stdout


def test_run_writes_no_audit_record_from_the_laptop(laptop_audit_writes: list[dict[str, Any]]) -> None:
    result = runner.invoke(commands.app, ["run", "fake"])

    assert result.exit_code == 0, result.output
    assert laptop_audit_writes == []
