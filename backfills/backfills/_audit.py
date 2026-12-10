from __future__ import annotations

from control_plane.domain.value_objects.users import OrganizationID
from control_plane.infrastructure.audit.admin_operations import ADMIN_SERVICE, AdminAuditor, JobAudit, open_job_audit
from control_plane.infrastructure.audit.publisher import AuditEventPublisher
from control_plane.presentation.dependencies import get_users_client
from control_plane.providers.registry import get_cloud_provider

OPERATION = "backfill.run"


async def open_run_audit(
    *, name: str, environment: str, apply: bool, organization_id: str | None, requested_by: str | None
) -> JobAudit:
    return await open_job_audit(
        auditor=AdminAuditor(publisher=AuditEventPublisher(service=ADMIN_SERVICE, feature_environment=environment)),
        job_runner=get_cloud_provider().job_runner(),
        operation=OPERATION,
        parameters={"backfill": name, "apply": apply},
        organization_ids=await _organization_ids(organization_id),
        requested_by=requested_by,
    )


async def _organization_ids(organization_id: str | None, /) -> list[OrganizationID]:
    if organization_id is not None:
        return [OrganizationID(organization_id)]
    return sorted(organization.id for organization in await get_users_client().list_organizations())
