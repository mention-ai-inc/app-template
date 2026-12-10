from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from control_plane.application.audit.context import set_actor, set_source
from control_plane.application.ports.jobs import JobExecution
from control_plane.domain.audit.actor import AuditActor, AuditActorType
from control_plane.domain.audit.event import AuditSource
from control_plane.domain.value_objects.users import OrganizationID
from control_plane.infrastructure.audit.admin_operations import ADMIN_SERVICE, AdminAuditor
from control_plane.infrastructure.audit.publisher import AuditEventPublisher
from control_plane.presentation.dependencies import get_users_client
from control_plane.providers.registry import get_cloud_provider

__all__ = ["Outcome", "RunAudit", "open_run_audit"]

OPERATION = "backfill.run"

type Outcome = Literal["succeeded", "failed"]


@dataclass(frozen=True)
class RunAudit:
    auditor: AdminAuditor
    organization_ids: list[OrganizationID]
    parameters: dict[str, Any]

    async def close(self, *, outcome: Outcome) -> None:
        for organization_id in self.organization_ids:
            await self.auditor.operation_completed(
                operation=OPERATION,
                organization_id=organization_id,
                parameters={**self.parameters, "outcome": outcome},
            )


async def open_run_audit(
    *, name: str, environment: str, apply: bool, organization_id: str | None, requested_by: str | None
) -> RunAudit:
    execution = await get_cloud_provider().job_runner().current_execution()
    started_by = execution.started_by if execution is not None else None
    set_actor(_actor(requested_by or started_by))
    set_source(AuditSource.JOB)

    audit = RunAudit(
        auditor=AdminAuditor(publisher=AuditEventPublisher(service=ADMIN_SERVICE, feature_environment=environment)),
        organization_ids=await _organization_ids(organization_id),
        parameters=_parameters(
            name=name, apply=apply, execution=execution, requested_by=requested_by, started_by=started_by
        ),
    )
    for audited_organization_id in audit.organization_ids:
        await audit.auditor.operation_requested(
            operation=OPERATION, organization_id=audited_organization_id, parameters=audit.parameters
        )
    return audit


def _parameters(
    *, name: str, apply: bool, execution: JobExecution | None, requested_by: str | None, started_by: str | None
) -> dict[str, Any]:
    return {
        "backfill": name,
        "apply": apply,
        "execution_id": execution.execution_id if execution is not None else None,
        "requested_by": requested_by,
        "started_by": started_by,
        "requested_by_attested": requested_by is not None and requested_by == started_by,
    }


def _actor(identity: str | None, /) -> AuditActor:
    if identity is None:
        return AuditActor.system()
    return AuditActor(
        actor_type=AuditActorType.OPERATOR,
        actor_id=identity,
        actor_email=identity if "@" in identity else None,
        actor_role=None,
        impersonated_by=None,
    )


async def _organization_ids(organization_id: str | None, /) -> list[OrganizationID]:
    if organization_id is not None:
        return [OrganizationID(organization_id)]
    return sorted(organization.id for organization in await get_users_client().list_organizations())
