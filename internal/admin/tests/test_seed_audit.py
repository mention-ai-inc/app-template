from collections.abc import Generator
from pathlib import Path
from typing import Any

import pytest

from admin.seed import audited, state
from admin.seed.runner import SeedProgress
from control_plane.application.audit.context import get_audit_context
from control_plane.application.ports.jobs import JobExecution
from control_plane.domain.audit.action import AuditAction
from control_plane.domain.value_objects.users import OrganizationID
from control_plane.infrastructure.audit.publisher import AuditEventPublisher
from control_plane.providers.local.jobs import LocalJobRunner
from control_plane.providers.local.provider import PROVIDER as LOCAL_PROVIDER
from control_plane.providers.registry import reset_cloud_provider, set_cloud_provider

OPERATOR = "engineer@acme.example.com"
EXECUTION_ID = "devadmin-j-seed-abc"


class Journal:
    def __init__(self) -> None:
        self.entries: list[tuple[str, Any]] = []
        self.refuse_writes = False

    def records(self) -> list[dict[str, Any]]:
        return [entry for kind, entry in self.entries if kind == "record"]


@pytest.fixture(autouse=True)
def _in_a_seed_job(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Generator[None]:  # pyright: ignore[reportUnusedFunction]
    async def current_execution(self: LocalJobRunner) -> JobExecution:  # noqa: ARG001
        return JobExecution(
            execution_id=EXECUTION_ID, job_name="devadmin-j-seed", status="running", args=[], started_by=OPERATOR
        )

    monkeypatch.setenv("FEATURE_ENVIRONMENT", "dev")
    monkeypatch.setattr(state, "GENERATED_DATA_DIR", tmp_path)
    monkeypatch.setattr(LocalJobRunner, "current_execution", current_execution)
    set_cloud_provider(LOCAL_PROVIDER)
    yield
    reset_cloud_provider()


@pytest.fixture
def journal(monkeypatch: pytest.MonkeyPatch) -> Journal:
    recorded = Journal()

    async def record(self: AuditEventPublisher, **kwargs: Any) -> None:  # noqa: ARG001
        if recorded.refuse_writes:
            raise RuntimeError("the audit store refused the write")
        context = get_audit_context()
        assert context is not None
        changes = {change.field: change.after for change in kwargs["changes"] or []}
        recorded.entries.append(("record", {**kwargs, "changes": changes, "actor": context.actor}))

    monkeypatch.setattr(AuditEventPublisher, "quick_save", record)
    return recorded


def a_seed(
    monkeypatch: pytest.MonkeyPatch, journal: Journal, *, creates: str | None = None, fails: bool = False
) -> None:
    async def run_seed(*, organization_id: str | None, progress: SeedProgress) -> None:
        journal.entries.append(("seed", organization_id))
        if creates is not None:
            progress.created_organization_id = OrganizationID(creates)
        if fails:
            raise RuntimeError("the seed broke")

    monkeypatch.setattr(audited, "run_seed", run_seed)


async def test_a_seed_into_a_given_organization_is_recorded_against_it_before_and_after(
    monkeypatch: pytest.MonkeyPatch, journal: Journal
) -> None:
    a_seed(monkeypatch, journal)

    await audited.run_audited_seed(organization_id="org_seed", requested_by=OPERATOR)

    assert [kind for kind, _ in journal.entries] == ["record", "seed", "record"]
    requested, completed = journal.records()
    assert (requested["action"], requested["organization_id"]) == (AuditAction.ADMIN_OPERATION_REQUESTED, "org_seed")
    assert (completed["action"], completed["organization_id"]) == (AuditAction.ADMIN_OPERATION_COMPLETED, "org_seed")
    assert requested["resource_id"] == "seed.run"
    assert requested["changes"] == {
        "execution_id": EXECUTION_ID,
        "requested_by": OPERATOR,
        "started_by": OPERATOR,
        "requested_by_attested": True,
    }
    assert completed["changes"]["outcome"] == "succeeded"
    assert requested["actor"].actor_id == OPERATOR


async def test_a_seed_that_creates_its_organization_records_the_request_without_one_and_completes_against_it(
    monkeypatch: pytest.MonkeyPatch, journal: Journal
) -> None:
    a_seed(monkeypatch, journal, creates="org_new")

    await audited.run_audited_seed(organization_id=None, requested_by=OPERATOR)

    requested, completed = journal.records()
    assert requested["organization_id"] is None
    assert completed["organization_id"] == "org_new"
    assert completed["changes"]["created_organization"] == "org_new"
    assert completed["changes"]["outcome"] == "succeeded"


async def test_a_seed_that_fails_before_creating_an_organization_completes_without_one(
    monkeypatch: pytest.MonkeyPatch, journal: Journal
) -> None:
    a_seed(monkeypatch, journal, fails=True)

    with pytest.raises(RuntimeError):
        await audited.run_audited_seed(organization_id=None, requested_by=OPERATOR)

    completed = journal.records()[-1]
    assert completed["action"] == AuditAction.ADMIN_OPERATION_COMPLETED
    assert completed["organization_id"] is None
    assert completed["changes"]["outcome"] == "failed"


async def test_a_seed_that_fails_after_creating_an_organization_completes_against_it(
    monkeypatch: pytest.MonkeyPatch, journal: Journal
) -> None:
    a_seed(monkeypatch, journal, creates="org_new", fails=True)

    with pytest.raises(RuntimeError):
        await audited.run_audited_seed(organization_id=None, requested_by=OPERATOR)

    completed = journal.records()[-1]
    assert completed["organization_id"] == "org_new"
    assert completed["changes"]["outcome"] == "failed"


async def test_the_organization_a_previous_run_recorded_is_the_one_audited(
    monkeypatch: pytest.MonkeyPatch, journal: Journal
) -> None:
    state.save_state("dev", state.SeedState(organization_id="org_earlier"))
    a_seed(monkeypatch, journal)

    await audited.run_audited_seed(organization_id=None, requested_by=OPERATOR)

    assert journal.entries[1] == ("seed", "org_earlier")
    assert [record["organization_id"] for record in journal.records()] == ["org_earlier", "org_earlier"]


async def test_a_seed_whose_request_cannot_be_recorded_touches_nothing(
    monkeypatch: pytest.MonkeyPatch, journal: Journal
) -> None:
    a_seed(monkeypatch, journal)
    journal.refuse_writes = True

    with pytest.raises(RuntimeError):
        await audited.run_audited_seed(organization_id="org_seed", requested_by=OPERATOR)

    assert journal.entries == []


async def test_production_is_refused_before_anything_is_written(
    monkeypatch: pytest.MonkeyPatch, journal: Journal
) -> None:
    monkeypatch.setenv("FEATURE_ENVIRONMENT", "")
    a_seed(monkeypatch, journal)

    with pytest.raises(SystemExit):
        await audited.run_audited_seed(organization_id="org_seed", requested_by=OPERATOR)

    assert journal.entries == []
