from typing import Any

import pytest
from typer.testing import CliRunner

from backfills import cli
from backfills.registry import Backfill
from control_plane.application.ports.jobs import JobExecution
from control_plane.domain.audit.action import AuditAction
from control_plane.domain.audit.actor import AuditActorType
from control_plane.domain.audit.event import AuditSource
from control_plane.infrastructure.audit.admin_operations import ADMIN_OPERATION_RESOURCE_TYPE
from control_plane.providers.local.jobs import LocalJobRunner
from tests.conftest import RecordingPublisher

OPERATOR = "engineer@acme.example.com"
EXECUTION_ID = "devadmin-j-backfill-abc123"

runner = CliRunner()

pytestmark = pytest.mark.usefixtures("organizations")


def started_by(monkeypatch: pytest.MonkeyPatch, identity: str | None) -> None:
    async def current_execution(self: LocalJobRunner) -> JobExecution:  # noqa: ARG001
        return JobExecution(
            execution_id=EXECUTION_ID, job_name="devadmin-j-backfill", status="running", args=[], started_by=identity
        )

    monkeypatch.setattr(LocalJobRunner, "current_execution", current_execution)


def a_backfill(monkeypatch: pytest.MonkeyPatch, *, fails: bool = False) -> list[str]:
    calls: list[str] = []

    def run(**kwargs: object) -> None:  # noqa: ARG001
        calls.append("ran")
        if fails:
            raise RuntimeError("the backfill broke")

    monkeypatch.setattr(cli, "get", lambda name: Backfill(name=name, description="A test backfill.", run=run))
    return calls


def changes_of(record: dict[str, Any]) -> dict[str, object]:
    return {change.field: change.after for change in record["changes"] or []}


def test_a_run_records_its_request_before_the_backfill_and_its_outcome_after(
    monkeypatch: pytest.MonkeyPatch, published: RecordingPublisher
) -> None:
    a_backfill(monkeypatch)
    started_by(monkeypatch, OPERATOR)

    result = runner.invoke(cli.app, ["run", "known", "--apply", "--requested-by", OPERATOR])

    assert result.exit_code == 0, result.output
    assert [(record["action"], record["organization_id"]) for record in published.records] == [
        (AuditAction.ADMIN_OPERATION_REQUESTED, "org_1"),
        (AuditAction.ADMIN_OPERATION_REQUESTED, "org_2"),
        (AuditAction.ADMIN_OPERATION_COMPLETED, "org_1"),
        (AuditAction.ADMIN_OPERATION_COMPLETED, "org_2"),
    ]
    assert all(record["service"] == "admin" for record in published.records)
    assert all(record["resource_type"] == ADMIN_OPERATION_RESOURCE_TYPE for record in published.records)
    assert all(record["resource_id"] == "backfill.run" for record in published.records)
    assert all(record["source"] == AuditSource.JOB for record in published.records)
    assert changes_of(published.records[0]) == {
        "backfill": "known",
        "apply": True,
        "execution_id": EXECUTION_ID,
        "requested_by": OPERATOR,
        "started_by": OPERATOR,
        "requested_by_attested": True,
    }
    assert changes_of(published.records[-1])["outcome"] == "succeeded"


def test_the_actor_is_the_operator_the_cloud_attests(
    monkeypatch: pytest.MonkeyPatch, published: RecordingPublisher
) -> None:
    a_backfill(monkeypatch)
    started_by(monkeypatch, OPERATOR)

    runner.invoke(cli.app, ["run", "known", "--organization-id", "org_1", "--requested-by", OPERATOR])

    actor = published.records[0]["actor"]
    assert actor.actor_type == AuditActorType.OPERATOR
    assert actor.actor_id == OPERATOR
    assert actor.actor_email == OPERATOR


def test_a_claim_the_cloud_does_not_attest_is_recorded_as_claimed(
    monkeypatch: pytest.MonkeyPatch, published: RecordingPublisher
) -> None:
    a_backfill(monkeypatch)
    started_by(monkeypatch, None)

    runner.invoke(cli.app, ["run", "known", "--organization-id", "org_1", "--requested-by", OPERATOR])

    changes = changes_of(published.records[0])
    assert changes["requested_by"] == OPERATOR
    assert changes["requested_by_attested"] is False
    assert "started_by" not in changes
    assert published.records[0]["actor"].actor_id == OPERATOR


def test_a_claim_that_differs_from_the_attested_starter_is_not_attested(
    monkeypatch: pytest.MonkeyPatch, published: RecordingPublisher
) -> None:
    a_backfill(monkeypatch)
    started_by(monkeypatch, "admin-s@project.iam.gserviceaccount.com")

    runner.invoke(cli.app, ["run", "known", "--organization-id", "org_1", "--requested-by", OPERATOR])

    changes = changes_of(published.records[0])
    assert changes["started_by"] == "admin-s@project.iam.gserviceaccount.com"
    assert changes["requested_by_attested"] is False


def test_without_a_claim_the_attested_starter_is_the_actor(
    monkeypatch: pytest.MonkeyPatch, published: RecordingPublisher
) -> None:
    a_backfill(monkeypatch)
    started_by(monkeypatch, OPERATOR)

    runner.invoke(cli.app, ["run", "known", "--organization-id", "org_1"])

    assert published.records[0]["actor"].actor_id == OPERATOR
    assert changes_of(published.records[0])["requested_by_attested"] is False


def test_a_dry_run_is_audited_too(monkeypatch: pytest.MonkeyPatch, published: RecordingPublisher) -> None:
    a_backfill(monkeypatch)

    result = runner.invoke(cli.app, ["run", "known", "--organization-id", "org_1", "--requested-by", OPERATOR])

    assert result.exit_code == 0, result.output
    assert [record["action"] for record in published.records] == [
        AuditAction.ADMIN_OPERATION_REQUESTED,
        AuditAction.ADMIN_OPERATION_COMPLETED,
    ]
    assert changes_of(published.records[0])["apply"] is False


def test_a_failing_backfill_is_recorded_as_failed_and_exits_non_zero(
    monkeypatch: pytest.MonkeyPatch, published: RecordingPublisher
) -> None:
    a_backfill(monkeypatch, fails=True)

    result = runner.invoke(cli.app, ["run", "known", "--organization-id", "org_1", "--requested-by", OPERATOR])

    assert result.exit_code != 0
    assert published.records[-1]["action"] == AuditAction.ADMIN_OPERATION_COMPLETED
    assert changes_of(published.records[-1])["outcome"] == "failed"


def test_a_run_whose_request_cannot_be_recorded_touches_nothing(
    monkeypatch: pytest.MonkeyPatch, published: RecordingPublisher
) -> None:
    calls = a_backfill(monkeypatch)
    published.fail = True

    result = runner.invoke(cli.app, ["run", "known", "--organization-id", "org_1", "--requested-by", OPERATOR])

    assert result.exit_code != 0
    assert calls == []
