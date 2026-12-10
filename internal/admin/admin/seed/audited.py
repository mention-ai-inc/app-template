from __future__ import annotations

from admin.common.environment import require_feature_environment
from admin.seed.runner import SeedProgress, run_seed
from admin.seed.state import load_state
from control_plane.application.audit.context import flush_audit_context, init_audit_context
from control_plane.domain.value_objects.users import OrganizationID
from control_plane.infrastructure.audit.admin_operations import (
    ADMIN_SERVICE,
    AdminAuditor,
    JobOutcome,
    open_job_audit,
)
from control_plane.infrastructure.audit.publisher import AuditEventPublisher
from control_plane.providers.registry import get_cloud_provider

OPERATION = "seed.run"


async def run_audited_seed(*, organization_id: str | None, requested_by: str | None) -> None:
    environment = require_feature_environment()
    known_organization_id = organization_id or load_state(environment).organization_id
    token = init_audit_context()
    try:
        audit = await open_job_audit(
            auditor=AdminAuditor(publisher=AuditEventPublisher(service=ADMIN_SERVICE)),
            job_runner=get_cloud_provider().job_runner(),
            operation=OPERATION,
            parameters={},
            organization_ids=[OrganizationID(known_organization_id) if known_organization_id else None],
            requested_by=requested_by,
        )
        progress = SeedProgress()
        outcome: JobOutcome = "failed"
        try:
            await run_seed(organization_id=known_organization_id, progress=progress)
            outcome = "succeeded"
        finally:
            created = progress.created_organization_id
            await audit.close(
                outcome=outcome,
                organization_ids=None if created is None else [created],
                parameters=None if created is None else {"created_organization": created},
            )
    finally:
        flush_audit_context(token=token)
