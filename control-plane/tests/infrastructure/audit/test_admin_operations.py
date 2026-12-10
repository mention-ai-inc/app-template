from collections.abc import Generator
from typing import Any

import pytest

from control_plane.application.audit.context import flush_audit_context, get_audit_context, init_audit_context
from control_plane.application.ports.jobs import JobExecution
from control_plane.domain.audit.action import AuditAction
from control_plane.domain.audit.actor import AuditActor, AuditActorType
from control_plane.domain.audit.change import FieldChange
from control_plane.domain.audit.event import AuditEventID, AuditSource
from control_plane.domain.value_objects.users import OrganizationID
from control_plane.infrastructure.audit.admin_operations import (
    ADMIN_OPERATION_RESOURCE_TYPE,
    AdminAuditor,
    JobAudit,
    open_job_audit,
)
from control_plane.infrastructure.audit.publisher import AuditEventPublisher
from control_plane.providers.local.jobs import LocalJobRunner

OPERATOR = "engineer@acme.example.com"
EXECUTION_ID = "devadmin-j-seed-abc"


class RecordingPublisher(AuditEventPublisher):
    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []

    async def quick_save(
        self,
        *,
        action: AuditAction,
        resource_type: str,
        resource_id: str,
        organization_id: OrganizationID | None,
        changes: list[FieldChange] | None,
    ) -> AuditEventID:
        context = get_audit_context()
        assert context is not None
        self.records.append(
            {
                "action": action,
                "resource_type": resource_type,
                "resource_id": resource_id,
                "organization_id": organization_id,
                "changes": {change.field: change.after for change in changes or []},
                "actor": context.actor,
                "source": context.source,
            }
        )
        return AuditEventID()


class StubJobRunner(LocalJobRunner):
    def __init__(self, started_by: str | None, *, in_a_job: bool = True) -> None:
        super().__init__()
        self.started_by = started_by
        self.in_a_job = in_a_job

    async def current_execution(self) -> JobExecution | None:
        if not self.in_a_job:
            return None
        return JobExecution(
            execution_id=EXECUTION_ID, job_name="devadmin-j-seed", status="running", args=[], started_by=self.started_by
        )


@pytest.fixture(autouse=True)
def _audit_context() -> Generator[None]:  # pyright: ignore[reportUnusedFunction]
    token = init_audit_context()
    yield
    flush_audit_context(token=token)


@pytest.fixture
def publisher() -> RecordingPublisher:
    return RecordingPublisher()


async def open_audit(
    publisher: RecordingPublisher,
    *,
    started_by: str | None,
    requested_by: str | None = OPERATOR,
    organization_ids: list[OrganizationID | None] | None = None,
    in_a_job: bool = True,
) -> JobAudit:
    return await open_job_audit(
        auditor=AdminAuditor(publisher=publisher),
        job_runner=StubJobRunner(started_by, in_a_job=in_a_job),
        operation="seed.run",
        parameters={"apply": True},
        organization_ids=organization_ids if organization_ids is not None else [OrganizationID("org_1")],
        requested_by=requested_by,
    )


async def test_opening_records_a_request_per_organization_with_the_execution_and_who_asked(
    publisher: RecordingPublisher,
) -> None:
    await open_audit(
        publisher, started_by=OPERATOR, organization_ids=[OrganizationID("org_1"), OrganizationID("org_2")]
    )

    assert [(record["action"], record["organization_id"]) for record in publisher.records] == [
        (AuditAction.ADMIN_OPERATION_REQUESTED, "org_1"),
        (AuditAction.ADMIN_OPERATION_REQUESTED, "org_2"),
    ]
    assert publisher.records[0]["resource_type"] == ADMIN_OPERATION_RESOURCE_TYPE
    assert publisher.records[0]["resource_id"] == "seed.run"
    assert publisher.records[0]["source"] == AuditSource.JOB
    assert publisher.records[0]["changes"] == {
        "apply": True,
        "execution_id": EXECUTION_ID,
        "requested_by": OPERATOR,
        "started_by": OPERATOR,
        "requested_by_attested": True,
    }


async def test_the_actor_is_who_asked(publisher: RecordingPublisher) -> None:
    await open_audit(publisher, started_by=None)

    assert publisher.records[0]["actor"] == AuditActor(
        actor_type=AuditActorType.OPERATOR,
        actor_id=OPERATOR,
        actor_email=OPERATOR,
        actor_role=None,
        impersonated_by=None,
    )


async def test_a_claim_the_cloud_does_not_attest_is_marked_claimed(publisher: RecordingPublisher) -> None:
    await open_audit(publisher, started_by=None)

    assert publisher.records[0]["changes"]["requested_by_attested"] is False
    assert "started_by" not in publisher.records[0]["changes"]


async def test_a_claim_that_differs_from_the_attested_starter_is_not_attested(publisher: RecordingPublisher) -> None:
    await open_audit(publisher, started_by="admin-s@project.iam.gserviceaccount.com")

    assert publisher.records[0]["changes"]["started_by"] == "admin-s@project.iam.gserviceaccount.com"
    assert publisher.records[0]["changes"]["requested_by_attested"] is False


async def test_without_a_claim_the_attested_starter_is_the_actor(publisher: RecordingPublisher) -> None:
    await open_audit(publisher, started_by=OPERATOR, requested_by=None)

    assert publisher.records[0]["actor"].actor_id == OPERATOR


async def test_with_no_one_to_name_the_actor_is_the_system(publisher: RecordingPublisher) -> None:
    await open_audit(publisher, started_by=None, requested_by=None, in_a_job=False)

    assert publisher.records[0]["actor"] == AuditActor.system()
    assert "execution_id" not in publisher.records[0]["changes"]


async def test_a_request_can_name_no_organization(publisher: RecordingPublisher) -> None:
    await open_audit(publisher, started_by=None, organization_ids=[None])

    assert publisher.records[0]["organization_id"] is None


async def test_closing_records_the_outcome_against_the_same_organizations(publisher: RecordingPublisher) -> None:
    audit = await open_audit(publisher, started_by=OPERATOR)

    await audit.close(outcome="failed")

    completed = publisher.records[-1]
    assert completed["action"] == AuditAction.ADMIN_OPERATION_COMPLETED
    assert completed["organization_id"] == "org_1"
    assert completed["changes"]["outcome"] == "failed"
    assert completed["changes"]["execution_id"] == EXECUTION_ID


async def test_closing_can_name_the_organization_the_operation_ended_up_acting_on(
    publisher: RecordingPublisher,
) -> None:
    audit = await open_audit(publisher, started_by=OPERATOR, organization_ids=[None])

    await audit.close(
        outcome="succeeded",
        organization_ids=[OrganizationID("org_new")],
        parameters={"created_organization": "org_new"},
    )

    completed = publisher.records[-1]
    assert completed["organization_id"] == "org_new"
    assert completed["changes"]["created_organization"] == "org_new"
    assert completed["changes"]["outcome"] == "succeeded"
