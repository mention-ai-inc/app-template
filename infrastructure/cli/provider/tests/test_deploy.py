from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections.abc import Mapping
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
COPIED = (
    "infrastructure/cli/_helpers/load-project-settings",
    "infrastructure/cli/_helpers/set-feature-environment",
    "infrastructure/cli/provider/feature-environment",
    "infrastructure/cli/provider/deployment/deploy",
    "infrastructure/cli/provider/deployment/build-app",
    "infrastructure/cli/provider/deployment/build-service",
)
NOTHING_CHANGED: dict[str, object] = {
    "services": [],
    "python_apps": [],
    "internal": [],
    "control_plane": False,
    "library": False,
    "web": False,
    "mcp": False,
}


def run_deploy(
    tmp_path: Path, *arguments: str, changed: Mapping[str, object], apps: list[str], detection: str | None = None
) -> subprocess.CompletedProcess[str]:
    for relative in COPIED:
        destination = tmp_path / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / relative, destination)
    helpers = tmp_path / "infrastructure/cli/_helpers"
    (helpers / "project_setup.py").write_text(
        "print('export PRODUCTION_PROJECT_ID=example-production FEATURE_PROJECT_ID=example-feature "
        "OPERATIONS_PROJECT_ID=example-operations PROJECT_ENABLE_WEB=false PROJECT_ENABLE_MCP=false')\n"
    )
    (helpers / "get_changed.py").write_text(detection or f"print({json.dumps(json.dumps(changed))})\n")
    (tmp_path / "infrastructure/terraform/configurations/services/.terraform").mkdir(parents=True)
    (tmp_path / "services/billing").mkdir(parents=True)
    (tmp_path / "apps/web").mkdir(parents=True)
    (tmp_path / "apps/web/package.json").write_text("{}\n")
    components = {
        "billing-server-rest": {
            "cloud_run_name": "demobilling-s-rest",
            "command": "run-server-rest",
            "kind": "service",
        },
    }
    for app in apps:
        (tmp_path / "apps" / app).mkdir(parents=True)
        (tmp_path / "apps" / app / "pyproject.toml").write_text(f'[project]\nname = "{app}"\n')
        components[f"{app}-pool-listeners"] = {
            "cloud_run_name": f"demo{app}-p-listeners",
            "command": "run-pool-listeners",
            "kind": "service",
        }
    binary = tmp_path / "bin"
    binary.mkdir()
    trace = tmp_path / "trace"
    for name, body in {
        "gcloud": 'printf \'gcloud %s\\n\' "$*" >> "$FAKE_TRACE"',
        "terraform": f"printf '%s' '{json.dumps(components)}'",
        "uv": 'shift 2\nexec python3 "$@"',
    }.items():
        (binary / name).write_text(f"#!/bin/bash\n{body}\n")
        (binary / name).chmod(0o755)
    subprocess.run(["git", "init", "--quiet", str(tmp_path)], check=True)
    return subprocess.run(
        ["bash", "infrastructure/cli/provider/deployment/deploy", *arguments],
        cwd=tmp_path,
        env={
            **os.environ,
            "PATH": f"{binary}:{os.environ['PATH']}",
            "FEATURE_ENVIRONMENT": "demo",
            "FAKE_TRACE": str(trace),
            "CI": "",
        },
        capture_output=True,
        text=True,
    )


def deploy(tmp_path: Path, *arguments: str, changed: Mapping[str, object], apps: list[str]) -> tuple[str, str]:
    result = run_deploy(tmp_path, *arguments, changed=changed, apps=apps)
    assert result.returncode == 0, result.stdout + result.stderr
    trace = tmp_path / "trace"
    return result.stdout, trace.read_text() if trace.exists() else ""


def test_nothing_changed_and_no_apps_deploys_nothing(tmp_path: Path) -> None:
    output, trace = deploy(tmp_path, changed=NOTHING_CHANGED, apps=[])

    assert "No changes found" in output
    assert trace == ""


@pytest.mark.parametrize(
    "detection",
    [
        "import sys\nsys.exit('cannot compare to demo-deployed')\n",
        "print('not json')\n",
    ],
)
def test_a_failed_change_detection_fails_the_deploy_instead_of_deploying_nothing(
    tmp_path: Path, detection: str
) -> None:
    result = run_deploy(tmp_path, changed=NOTHING_CHANGED, apps=[], detection=detection)

    assert result.returncode != 0
    assert "No changes found" not in result.stdout
    assert "could not work out what changed" in result.stderr
    assert not (tmp_path / "trace").exists()


def test_a_changed_app_builds_from_the_apps_recipe_and_deploys_its_components(tmp_path: Path) -> None:
    _, trace = deploy(tmp_path, changed={**NOTHING_CHANGED, "python_apps": ["bot"]}, apps=["bot"])

    assert "--config infrastructure/docker/provider/apps/cloudbuild.yaml" in trace
    assert "_APP=bot," in trace
    assert "run deploy demobot-p-listeners" in trace
    assert "example-feature/demoapps/bot:main" in trace
    assert "demobilling-s-rest" not in trace


@pytest.mark.parametrize("apps", [[], ["bot"]])
def test_a_shared_change_deploys_every_service_and_backend_app(tmp_path: Path, apps: list[str]) -> None:
    _, trace = deploy(tmp_path, changed={**NOTHING_CHANGED, "library": True}, apps=apps)

    assert "run deploy demobilling-s-rest" in trace
    assert ("run deploy demobot-p-listeners" in trace) == bool(apps)
    assert "_APP=web" not in trace


def test_an_app_deploys_by_name(tmp_path: Path) -> None:
    _, trace = deploy(tmp_path, "bot", changed=NOTHING_CHANGED, apps=["bot"])

    assert "_APP=bot," in trace
    assert "run deploy demobot-p-listeners" in trace
