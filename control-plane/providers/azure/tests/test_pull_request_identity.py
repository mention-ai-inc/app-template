import re
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[4]
WORKFLOWS = ROOT / ".github" / "workflows"
DEPLOYS = re.compile(r"vars\.(AZURE_(OPERATIONS_)?CLIENT_ID)")


def _parsed(path: Path, /) -> Any:
    return yaml.safe_load(path.read_text())


def _workflows() -> dict[str, dict[Any, Any]]:
    return {path.name: _parsed(path) for path in WORKFLOWS.glob("*.yaml")}


def _runs_on_an_open_pull_request(workflow: dict[Any, Any], /) -> bool:
    triggers = workflow[True]
    if "pull_request" not in triggers:
        return False
    return (triggers["pull_request"] or {}).get("types") != ["closed"]


def test_no_check_of_an_open_pull_request_names_the_identity_that_deploys() -> None:
    checks = [name for name, workflow in _workflows().items() if _runs_on_an_open_pull_request(workflow)]

    assert "pull-request-cloud-checks.yaml" in checks
    for name in checks:
        assert not DEPLOYS.search((WORKFLOWS / name).read_text()), name


def test_only_the_stored_data_check_signs_in_on_an_open_pull_request() -> None:
    signs_in = {
        job_name
        for workflow in _workflows().values()
        if _runs_on_an_open_pull_request(workflow)
        for job_name, job in workflow["jobs"].items()
        if job.get("permissions", {}).get("id-token") == "write"
    }

    assert signs_in == {"validate-schemas"}


def test_the_stored_data_check_reads_demo_and_waits_for_its_identity() -> None:
    job = _workflows()["pull-request-cloud-checks.yaml"]["jobs"]["validate-schemas"]
    steps = {step.get("id"): step for step in job["steps"]}
    environments = [
        scope["env"]["FEATURE_ENVIRONMENT"]
        for scope in [job, *job["steps"]]
        if "FEATURE_ENVIRONMENT" in scope.get("env", {})
    ]

    assert environments == ["demo"]
    assert steps["hook"]["env"] == {"CHECKS_IDENTITY": "${{ vars.PULL_REQUEST_CLIENT_ID }}"}
    assert all("if" in step for step in job["steps"][2:])
