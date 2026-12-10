from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
COPIED = (
    "infrastructure/cli/_helpers/load-project-settings",
    "infrastructure/cli/_helpers/set-feature-environment",
    "infrastructure/cli/provider/feature-environment",
    "infrastructure/cli/provider/deployment/create-feature-environment",
)
DEPLOYMENT = "infrastructure/cli/provider/deployment"


def create(tmp_path: Path, web: bool) -> subprocess.CompletedProcess[str]:
    for relative in COPIED:
        destination = tmp_path / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / relative, destination)
    (tmp_path / "infrastructure/cli/_helpers/project_setup.py").write_text(
        f"print('export PROJECT_ENABLE_WEB={str(web).lower()} PROJECT_ENABLE_MCP=false PROJECT_ENABLE_ADMIN=false')\n"
    )
    (tmp_path / DEPLOYMENT / "run-terraform").write_text("true\n")
    for script in ("deploy", "wait-for-api-health"):
        path = tmp_path / DEPLOYMENT / script
        path.write_text("#!/bin/bash\n")
        path.chmod(0o755)
    return subprocess.run(
        [str(tmp_path / DEPLOYMENT / "create-feature-environment")],
        cwd=tmp_path,
        env={**os.environ, "FEATURE_ENVIRONMENT": "demo"},
        capture_output=True,
        text=True,
        timeout=30,
    )


@pytest.mark.parametrize("web", [True, False])
def test_creation_reports_the_web_url_of_an_enabled_web_app(tmp_path: Path, web: bool) -> None:
    result = create(tmp_path, web)

    assert result.returncode == 0, result.stdout + result.stderr
    assert ("Web app: https://demoapp.acme.example.com" in result.stdout) == web
