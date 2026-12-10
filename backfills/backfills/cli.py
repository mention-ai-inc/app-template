from __future__ import annotations

import json
import warnings
from typing import Annotated

import typer

from backfills._audit import open_run_audit
from backfills._options import ApplyOption, OrganizationIdOption, RequestedByOption, feature_environment, run_async
from backfills.registry import Backfill, discover, get
from control_plane.application.audit.context import flush_audit_context, init_audit_context
from control_plane.infrastructure.audit.admin_operations import JobOutcome

warnings.filterwarnings("ignore", category=ResourceWarning)

app = typer.Typer(no_args_is_help=True, add_completion=False, help="Schema-change backfills.")

JsonOption = Annotated[bool, typer.Option("--json", help="Print the catalogue as one JSON line.")]


def catalogue(backfills: list[Backfill]) -> str:
    return json.dumps(
        {"backfills": [{"name": backfill.name, "description": backfill.description} for backfill in backfills]}
    )


@app.command(name="list")
def list_backfills(as_json: JsonOption = False) -> None:
    """List the available schema-change backfills."""
    backfills = discover()
    if as_json:
        print(catalogue(backfills))
        return

    if not backfills:
        print("No backfills found.")
        return

    for backfill in backfills:
        print(f"{backfill.name}\n    {backfill.description}")


@app.command()
def run(
    name: Annotated[str, typer.Argument(help="Backfill name (see `backfill list`).")],
    apply: ApplyOption = False,
    organization_id: OrganizationIdOption = None,
    requested_by: RequestedByOption = None,
) -> None:
    """Run a schema-change backfill, audited. Defaults to a dry run; pass --apply to write."""
    backfill = get(name)
    environment = feature_environment()
    state = "apply" if apply else "dry-run"
    print(f"Backfill '{backfill.name}' — environment: {environment or 'production'} ({state})")

    token = init_audit_context()
    try:
        audit = run_async(
            open_run_audit(
                name=backfill.name,
                environment=environment,
                apply=apply,
                organization_id=organization_id,
                requested_by=requested_by,
            )
        )
        outcome: JobOutcome = "failed"
        try:
            backfill.run(environment=environment, apply=apply, organization_id=organization_id)
            outcome = "succeeded"
        finally:
            run_async(audit.close(outcome=outcome))
    finally:
        flush_audit_context(token=token)
