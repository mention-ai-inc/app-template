import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPOSITORY = Path(__file__).resolve().parents[4]
COPIED = (
    "infrastructure/cli/provider/deployment/deploy",
    "infrastructure/cli/provider/helpers/terraform-output",
    "infrastructure/cli/provider/helpers/az-extensions",
    "infrastructure/cli/provider/helpers/container-app-name",
    "infrastructure/cli/provider/helpers/container-app-deployment",
    "infrastructure/cli/provider/helpers/acr-login",
)
NOTHING_CHANGED = {
    "services": [],
    "python_apps": [],
    "library": False,
    "control_plane": False,
    "web": False,
    "mcp": False,
}


def deploy_changes(tmp_path: Path, detection: str) -> subprocess.CompletedProcess[str]:
    for relative in COPIED:
        (tmp_path / relative).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPOSITORY / relative, tmp_path / relative)
    helpers = tmp_path / "infrastructure/cli/_helpers"
    helpers.mkdir(parents=True)
    (helpers / "load-project-settings").write_text("export PROJECT_ENABLE_WEB=true PROJECT_ENABLE_MCP=true\n")
    (helpers / "set-feature-environment").write_text("export FEATURE_ENVIRONMENT=issue1\n")
    (helpers / "get_changed.py").write_text(detection)
    calls = tmp_path / "calls"
    binary = tmp_path / "bin"
    binary.mkdir()
    for name, body in {
        "az": f'echo "az $*" >> "{calls}"',
        "terraform": f'echo "terraform $*" >> "{calls}"',
        "docker": f'echo "docker $*" >> "{calls}"',
        "uv": 'shift 2; exec python3 "$@"',
    }.items():
        (binary / name).write_text(f"#!/bin/bash\n{body}\n")
        (binary / name).chmod(0o755)
    return subprocess.run(
        ["bash", "infrastructure/cli/provider/deployment/deploy"],
        cwd=tmp_path,
        env={**os.environ, "CI": "true", "PATH": f"{binary}:{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        check=False,
    )


def test_nothing_changed_deploys_nothing_and_succeeds(tmp_path: Path) -> None:
    result = deploy_changes(tmp_path, f"print({json.dumps(json.dumps(NOTHING_CHANGED))})\n")

    assert result.returncode == 0, result.stderr
    assert "No changes found" in result.stdout


@pytest.mark.parametrize(
    "detection",
    ["import sys\nsys.exit('cannot compare to demo-deployed')\n", "print('not json')\n", "print('{}')\n"],
)
def test_a_failed_change_detection_fails_the_deploy_instead_of_deploying_nothing(
    tmp_path: Path, detection: str
) -> None:
    result = deploy_changes(tmp_path, detection)

    assert result.returncode != 0
    assert "No changes found" not in result.stdout
    assert "could not work out what changed" in result.stderr
    assert "docker" not in ((tmp_path / "calls").read_text() if (tmp_path / "calls").exists() else "")
