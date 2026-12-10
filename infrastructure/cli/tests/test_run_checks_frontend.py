from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = "infrastructure/cli/code-quality/run-checks-frontend"
FAKE_PNPM = '#!/bin/bash\necho "$(basename "$(pwd)") $*" >> "$PNPM_CALLS"\n'


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    if shutil.which("node") is None:
        pytest.fail("node is required; run m init")
    repository = tmp_path / "repository"
    (repository / SCRIPT).parent.mkdir(parents=True)
    shutil.copy2(ROOT / SCRIPT, repository / SCRIPT)
    for app in ("web", "mcp", "mobile"):
        (repository / "apps" / app).mkdir(parents=True)
        (repository / "apps" / app / "package.json").write_text('{"scripts": {}}')
    fake = tmp_path / "bin" / "pnpm"
    fake.parent.mkdir()
    fake.write_text(FAKE_PNPM)
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    return repository


def run(repository: Path) -> subprocess.CompletedProcess[str]:
    environment = {
        **os.environ,
        "PATH": f"{repository.parent / 'bin'}{os.pathsep}{os.environ['PATH']}",
        "PNPM_CALLS": str(repository.parent / "pnpm-calls"),
    }
    return subprocess.run([SCRIPT], cwd=repository, text=True, capture_output=True, env=environment)


def calls(repository: Path) -> list[str]:
    return (repository.parent / "pnpm-calls").read_text().splitlines()


def test_a_package_directory_without_a_manifest_is_skipped(repository: Path) -> None:
    (repository / "packages/left-behind/src").mkdir(parents=True)
    (repository / "packages/client").mkdir(parents=True)
    (repository / "packages/client/package.json").write_text('{"scripts": {"test": "vitest"}}')

    result = run(repository)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "Cannot find module" not in result.stderr
    assert "client run test" in calls(repository)
    assert not any(call.startswith("left-behind") for call in calls(repository))


def test_an_unreadable_package_manifest_fails_the_checks(repository: Path) -> None:
    (repository / "packages/broken").mkdir(parents=True)
    (repository / "packages/broken/package.json").write_text("{ not json")

    result = run(repository)

    assert result.returncode == 1
    assert "Reading the scripts of packages/broken failed." in result.stdout


def test_an_app_that_can_check_its_bundle_has_it_checked(repository: Path) -> None:
    (repository / "apps/web/package.json").write_text('{"scripts": {"check-bundle": "vite build"}}')

    result = run(repository)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "web run check-bundle" in calls(repository)
    assert not any(call.startswith(("mcp", "mobile")) and "check-bundle" in call for call in calls(repository))
