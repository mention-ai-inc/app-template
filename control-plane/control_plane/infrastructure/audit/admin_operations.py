from collections.abc import AsyncGenerator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, Literal

from control_plane.application.audit.context import set_actor, set_source
from control_plane.application.ports.jobs import IJobRunner
from control_plane.domain.audit.action import AuditAction
from control_plane.domain.audit.actor import AuditActor, AuditActorType
from control_plane.domain.audit.change import FieldChange
from control_plane.domain.audit.event import AuditSource
from control_plane.domain.value_objects.users import OrganizationID
from control_plane.infrastructure.audit.publisher import AuditEventPublisher

ADMIN_SERVICE = "admin"
ADMIN_OPERATION_RESOURCE_TYPE = "AdminOperation"

type JobOutcome = Literal["succeeded", "failed"]


class AdminAuditor:
    def __init__(self, *, publisher: AuditEventPublisher) -> None:
        self._publisher = publisher

    @asynccontextmanager
    async def operation(
        self,
        *,
        operation: str,
        organization_id: OrganizationID | None,
        parameters: Mapping[str, Any],
    ) -> AsyncGenerator[None]:
        await self.operation_requested(operation=operation, organization_id=organization_id, parameters=parameters)
        yield
        await self.operation_completed(operation=operation, organization_id=organization_id, parameters=parameters)

    async def operation_requested(
        self,
        *,
        operation: str,
        organization_id: OrganizationID | None,
        parameters: Mapping[str, Any],
    ) -> None:
        await self.__publish(
            action=AuditAction.ADMIN_OPERATION_REQUESTED,
            operation=operation,
            organization_id=organization_id,
            parameters=parameters,
        )

    async def operation_completed(
        self,
        *,
        operation: str,
        organization_id: OrganizationID | None,
        parameters: Mapping[str, Any],
    ) -> None:
        await self.__publish(
            action=AuditAction.ADMIN_OPERATION_COMPLETED,
            operation=operation,
            organization_id=organization_id,
            parameters=parameters,
        )

    async def __publish(
        self,
        *,
        action: AuditAction,
        operation: str,
        organization_id: OrganizationID | None,
        parameters: Mapping[str, Any],
    ) -> None:
        changes = [
            FieldChange(field=field, before=None, after=value, value_captured=True)
            for field, value in parameters.items()
            if value is not None
        ]
        await self._publisher.quick_save(
            action=action,
            resource_type=ADMIN_OPERATION_RESOURCE_TYPE,
            resource_id=operation,
            organization_id=organization_id,
            changes=changes or None,
        )


@dataclass(frozen=True)
class JobAudit:
    auditor: AdminAuditor
    operation: str
    organization_ids: list[OrganizationID | None]
    parameters: dict[str, Any]

    async def close(
        self,
        *,
        outcome: JobOutcome,
        organization_ids: Sequence[OrganizationID | None] | None = None,
        parameters: Mapping[str, Any] | None = None,
    ) -> None:
        for organization_id in self.organization_ids if organization_ids is None else organization_ids:
            await self.auditor.operation_completed(
                operation=self.operation,
                organization_id=organization_id,
                parameters={**self.parameters, **(parameters or {}), "outcome": outcome},
            )


async def open_job_audit(
    *,
    auditor: AdminAuditor,
    job_runner: IJobRunner,
    operation: str,
    parameters: Mapping[str, Any],
    organization_ids: Sequence[OrganizationID | None],
    requested_by: str | None,
) -> JobAudit:
    execution = await job_runner.current_execution()
    started_by = execution.started_by if execution is not None else None
    set_actor(_operator(requested_by or started_by))
    set_source(AuditSource.JOB)

    audit = JobAudit(
        auditor=auditor,
        operation=operation,
        organization_ids=list(organization_ids),
        parameters={
            **parameters,
            "execution_id": execution.execution_id if execution is not None else None,
            "requested_by": requested_by,
            "started_by": started_by,
            "requested_by_attested": requested_by is not None and requested_by == started_by,
        },
    )
    for organization_id in audit.organization_ids:
        await auditor.operation_requested(
            operation=operation, organization_id=organization_id, parameters=audit.parameters
        )
    return audit


def _operator(identity: str | None, /) -> AuditActor:
    if identity is None:
        return AuditActor.system()
    return AuditActor(
        actor_type=AuditActorType.OPERATOR,
        actor_id=identity,
        actor_email=identity if "@" in identity else None,
        actor_role=None,
        impersonated_by=None,
    )
