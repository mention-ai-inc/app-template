from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = (
    "infrastructure/cli/local/run-walk",
    "infrastructure/cli/local/validate-data",
    "infrastructure/cli/_helpers/set-feature-environment",
)
VALIDATE_HOOK = "infrastructure/cli/language/validate-data"
FAKE_PNPM = '#!/bin/bash\necho "pnpm $* in $(basename "$PWD") with $CLERK_PUBLISHABLE_KEY"\n'


def executable(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    repository = tmp_path / "repository"
    for script in SCRIPTS:
        (repository / script).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / script, repository / script)
    (repository / "apps/web").mkdir(parents=True)
    (repository / "apps/web/package.json").write_text(json.dumps({"scripts": {"dev": "vite"}}))
    executable(tmp_path / "bin" / "pnpm", FAKE_PNPM)
    return repository


def run(repository: Path, script: str, *arguments: str, **environment: str) -> subprocess.CompletedProcess[str]:
    path = f"{repository.parent / 'bin'}{os.pathsep}{os.environ['PATH']}"
    return subprocess.run(
        [script, *arguments],
        cwd=repository,
        text=True,
        capture_output=True,
        env={**os.environ, "PATH": path, "FEATURE_ENVIRONMENT": "walk", **environment},
    )


def install_walk(repository: Path) -> None:
    (repository / "apps/web/package.json").write_text(json.dumps({"scripts": {"walk": "playwright test"}}))
    executable(repository / "apps/web/node_modules/.bin/playwright", "#!/bin/bash\n")


def test_the_walk_never_targets_production(repository: Path) -> None:
    install_walk(repository)

    result = run(repository, "infrastructure/cli/local/run-walk", FEATURE_ENVIRONMENT="")

    assert result.returncode == 1
    assert "never targets production" in result.stderr


def test_without_a_walk_script_the_walk_says_so(repository: Path) -> None:
    result = run(repository, "infrastructure/cli/local/run-walk")

    assert result.returncode == 1
    assert "no 'walk' script" in result.stderr


def test_without_playwright_the_walk_says_how_to_install_it(repository: Path) -> None:
    (repository / "apps/web/package.json").write_text(json.dumps({"scripts": {"walk": "playwright test"}}))

    result = run(repository, "infrastructure/cli/local/run-walk")

    assert result.returncode == 1
    assert "Playwright is not installed in apps/web" in result.stderr


def test_the_walk_runs_the_web_apps_script_with_the_arguments(repository: Path) -> None:
    install_walk(repository)

    result = run(
        repository, "infrastructure/cli/local/run-walk", "--grep", "sign in", VITE_CLERK_PUBLISHABLE_KEY="pk_test"
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "pnpm run walk --grep sign in in web with pk_test"


def test_without_a_language_there_is_no_data_to_validate(repository: Path) -> None:
    result = run(repository, "infrastructure/cli/local/validate-data", "--service", "notes")

    assert result.returncode == 0
    assert "No backend language installed" in result.stdout


def test_the_language_hook_validates_with_the_arguments_and_its_exit_code(repository: Path) -> None:
    executable(repository / VALIDATE_HOOK, '#!/bin/bash\necho "$FEATURE_ENVIRONMENT $*"\nexit 1\n')

    result = run(repository, "infrastructure/cli/local/validate-data", "--service", "notes", FEATURE_ENVIRONMENT="a-b")

    assert result.returncode == 1
    assert result.stdout.strip() == "ab --service notes"
