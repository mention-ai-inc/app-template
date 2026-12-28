import re
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[4]
WORKFLOW = ROOT / ".github" / "workflows" / "deployment.yaml"
DEPLOY = ROOT / "infrastructure" / "cli" / "provider" / "deployment" / "deploy"
OUTPUT = re.compile(r"needs\.plan\.outputs\.(\w+)")


def _deploy_steps() -> list[dict[str, Any]]:
    workflow: Any = yaml.safe_load(WORKFLOW.read_text())
    return workflow["jobs"]["deploy"]["steps"]


def _runs(step: dict[str, Any], outputs: dict[str, str], /) -> bool:
    condition = step.get("if")
    if condition is None:
        return True
    expression = OUTPUT.sub(lambda match: repr(outputs.get(match.group(1), "")), condition)
    expression = expression.replace("&&", " and ").replace("||", " or ").replace("success()", "True")
    return bool(eval(expression, {"__builtins__": {}}))


def _commands(outputs: dict[str, str], /) -> list[str]:
    return [step["run"].strip() for step in _deploy_steps() if "run" in step and _runs(step, outputs)]


def _plan(*, merged: bool, web: bool, mcp: bool) -> dict[str, str]:
    return {
        "merged": str(merged).lower(),
        "web": str(web).lower(),
        "mcp": str(mcp).lower(),
        "admin": "false",
        "services": "",
        "terraform_operations": "false",
        "full_demo": "false",
    }


@pytest.mark.parametrize("surface", ["web", "mcp"])
def test_after_a_merge_only_deploy_changes_deploys_a_surface(surface: str) -> None:
    commands = _commands(_plan(merged=True, web=True, mcp=True))

    assert "./infrastructure/cli/_bin/m deploy-changes" in commands
    assert f"./infrastructure/cli/_bin/m deploy-{surface}" not in commands


@pytest.mark.parametrize("surface", ["web", "mcp"])
def test_deploy_changes_deploys_a_surface_whose_files_changed(surface: str) -> None:
    script = DEPLOY.read_text()

    assert f'$(jq -r ".{surface}" <<< $CHANGED) == "true"' in script
    assert f"deploy_{surface}\n" in script.split("elif [ $# -eq 0 ]; then")[1]


@pytest.mark.parametrize("surface", ["web", "mcp"])
def test_a_manual_run_deploys_a_selected_surface_once(surface: str) -> None:
    commands = _commands(_plan(merged=False, web=surface == "web", mcp=surface == "mcp"))

    assert commands.count(f"./infrastructure/cli/_bin/m deploy-{surface}") == 1
    assert "./infrastructure/cli/_bin/m deploy-changes" not in commands


def test_a_manual_run_deploys_no_surface_it_did_not_select() -> None:
    commands = _commands(_plan(merged=False, web=False, mcp=False))

    assert not {"./infrastructure/cli/_bin/m deploy-web", "./infrastructure/cli/_bin/m deploy-mcp"} & set(commands)


WORKFLOWS = ROOT / ".github" / "workflows"
AZURE_WORKFLOWS = [
    "deployment.yaml",
    "create-feature-environment.yaml",
    "destroy-feature-environment.yaml",
    "pull-request-cloud-checks.yaml",
]


def _jobs(name: str, /) -> dict[str, dict[str, Any]]:
    workflow: Any = yaml.safe_load((WORKFLOWS / name).read_text())
    return workflow["jobs"]


def _client_ids(job: dict[str, Any], /) -> list[str]:
    return [
        step["with"]["client-id"]
        for step in job.get("steps", [])
        if str(step.get("uses", "")).startswith("azure/login@")
    ]


def test_operations_terraform_runs_only_in_the_protected_operations_job() -> None:
    jobs = _jobs("deployment.yaml")
    operations = jobs["operations"]

    assert operations["environment"] == "operations"
    assert _client_ids(operations) == ["${{ vars.AZURE_OPERATIONS_CLIENT_ID }}"]
    assert [step["run"].strip() for step in operations["steps"] if "run" in step][-1] == (
        "./infrastructure/cli/_bin/m terraform-operations"
    )
    assert "needs.plan.outputs.terraform_operations == 'true'" in operations["if"]
    assert "./infrastructure/cli/_bin/m terraform-operations" not in _commands(
        {**_plan(merged=False, web=False, mcp=False), "terraform_operations": "true"}
    )


def test_a_merge_deploys_from_a_push_because_a_pull_request_run_has_no_main_subject() -> None:
    workflow: Any = yaml.safe_load(WORKFLOW.read_text())

    assert workflow[True]["push"] == {"branches": ["main"]}
    assert "pull_request" not in workflow[True]


def test_the_deploy_waits_for_operations_and_runs_when_it_was_skipped() -> None:
    deploy = _jobs("deployment.yaml")["deploy"]

    assert "operations" in deploy["needs"]
    assert "needs.operations.result == 'skipped'" in deploy["if"]
    assert "needs.operations.result == 'success'" in deploy["if"]


@pytest.mark.parametrize("name", AZURE_WORKFLOWS)
def test_every_other_job_signs_in_as_the_ci_or_the_checks_identity_outside_any_environment(name: str) -> None:
    for job_name, job in _jobs(name).items():
        if name == "deployment.yaml" and job_name == "operations":
            continue
        assert "environment" not in job, f"{name}:{job_name}"
        identity = "PULL_REQUEST_CLIENT_ID" if name == "pull-request-cloud-checks.yaml" else "AZURE_CLIENT_ID"
        assert set(_client_ids(job)) <= {f"${{{{ vars.{identity} }}}}"}, f"{name}:{job_name}"
