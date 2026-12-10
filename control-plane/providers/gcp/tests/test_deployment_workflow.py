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

    assert f'$(jq -r ".{surface}" <<< "$CHANGED") == "true"' in script
    assert f"deploy_{surface} &\n" in script.split("elif [ $# -eq 0 ]; then")[1]


@pytest.mark.parametrize("surface", ["web", "mcp"])
def test_a_manual_run_deploys_a_selected_surface_once(surface: str) -> None:
    commands = _commands(_plan(merged=False, web=surface == "web", mcp=surface == "mcp"))

    assert commands.count(f"./infrastructure/cli/_bin/m deploy-{surface}") == 1
    assert "./infrastructure/cli/_bin/m deploy-changes" not in commands


def test_a_manual_run_deploys_no_surface_it_did_not_select() -> None:
    commands = _commands(_plan(merged=False, web=False, mcp=False))

    assert not {"./infrastructure/cli/_bin/m deploy-web", "./infrastructure/cli/_bin/m deploy-mcp"} & set(commands)
