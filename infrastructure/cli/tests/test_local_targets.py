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
    "infrastructure/cli/_helpers/validation_outcome.py",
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


@pytest.mark.parametrize("environment", ["production", "main"])
def test_the_walk_refuses_every_name_for_production(repository: Path, environment: str) -> None:
    install_walk(repository)

    result = run(repository, "infrastructure/cli/local/run-walk", FEATURE_ENVIRONMENT=environment)

    assert result.returncode == 1
    assert "never targets production" in result.stderr


@pytest.mark.parametrize("environment", ["wip/x", "Issue12", "12issue", "issue_12"])
def test_the_walk_refuses_a_name_that_is_not_an_environment(repository: Path, environment: str) -> None:
    install_walk(repository)

    result = run(repository, "infrastructure/cli/local/run-walk", FEATURE_ENVIRONMENT=environment)

    assert result.returncode == 1
    assert "is not an environment name" in result.stderr


@pytest.mark.parametrize(("branch", "accepted"), [("issue-12", True), ("wip/x", False), ("main", False)])
def test_the_walk_defaults_to_the_branchs_environment(repository: Path, branch: str, accepted: bool) -> None:
    install_walk(repository)
    subprocess.run(["git", "init", "-q", "-b", branch], cwd=repository, check=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=Walker",
            "-c",
            "user.email=walker@example.com",
            "commit",
            "-q",
            "--allow-empty",
            "-m",
            "x",
        ],
        cwd=repository,
        check=True,
    )
    environment = {key: value for key, value in os.environ.items() if key != "FEATURE_ENVIRONMENT"}
    environment["PATH"] = f"{repository.parent / 'bin'}{os.pathsep}{os.environ['PATH']}"

    result = subprocess.run(
        ["infrastructure/cli/local/run-walk"], cwd=repository, text=True, capture_output=True, env=environment
    )

    assert (result.returncode == 0) is accepted, result.stderr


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


def summary(result: subprocess.CompletedProcess[str]) -> dict[str, object]:
    return json.loads(result.stdout.splitlines()[-1])


def install_hook(repository: Path, report: list[dict[str, object]], exit_code: int) -> None:
    lines = "".join(f"echo '{json.dumps(line)}'\n" for line in report)
    executable(
        repository / VALIDATE_HOOK, f'#!/bin/bash\necho "$FEATURE_ENVIRONMENT $*" >&2\n{lines}exit {exit_code}\n'
    )


def service(name: str, errors: int) -> dict[str, object]:
    error = {"service": name, "table_name": "t", "organization_id": "o", "document_id": "d", "error": "missing title"}
    return {"service": name, "total_collections": 2, "total_records_validated": 5, "errors": [error] * errors}


def test_without_a_language_there_is_no_data_to_validate(repository: Path) -> None:
    result = run(repository, "infrastructure/cli/local/validate-data", "--service", "notes")

    assert result.returncode == 0
    assert "No backend language installed" in result.stderr
    assert result.stdout.splitlines() == [
        json.dumps(
            {
                "outcome": "valid",
                "hook_exit_code": 0,
                "services": 0,
                "total_collections": 0,
                "total_records_validated": 0,
                "total_errors": 0,
            }
        )
    ]


def test_the_language_hook_validates_with_the_arguments(repository: Path) -> None:
    install_hook(repository, [service("notes", 0)], 0)

    result = run(repository, "infrastructure/cli/local/validate-data", "--service", "notes", FEATURE_ENVIRONMENT="a-b")

    assert result.returncode == 0
    assert result.stderr.strip() == "ab --service notes"
    assert result.stdout.splitlines()[0] == json.dumps(service("notes", 0))
    assert summary(result) == {
        "outcome": "valid",
        "hook_exit_code": 0,
        "services": 1,
        "total_collections": 2,
        "total_records_validated": 5,
        "total_errors": 0,
    }


@pytest.mark.parametrize("exit_code", [0, 1])
def test_errors_in_the_report_are_invalid_data(repository: Path, exit_code: int) -> None:
    install_hook(repository, [service("notes", 2), service("billing", 0)], exit_code)

    result = run(repository, "infrastructure/cli/local/validate-data")

    assert result.returncode == 1
    assert len(result.stdout.splitlines()) == 3
    assert summary(result)["outcome"] == "invalid"
    assert summary(result)["total_errors"] == 2
    assert summary(result)["services"] == 2


@pytest.mark.parametrize(
    ("report", "exit_code"),
    [
        ([], 2),
        ([service("notes", 1)], 2),
        ([], 1),
        ([service("notes", 0)], 1),
        ([service("notes", 0)], 137),
        ([{"service": "notes"}], 0),
    ],
)
def test_a_hook_that_could_not_finish_is_never_read_as_valid_or_invalid(
    repository: Path, report: list[dict[str, object]], exit_code: int
) -> None:
    install_hook(repository, report, exit_code)

    result = run(repository, "infrastructure/cli/local/validate-data")

    assert result.returncode == 1
    assert summary(result)["outcome"] == "could_not_run"
    assert summary(result)["hook_exit_code"] == exit_code


def test_output_that_is_not_json_could_not_run(repository: Path) -> None:
    executable(repository / VALIDATE_HOOK, "#!/bin/bash\nprintf 'Traceback'\nexit 0\n")

    result = run(repository, "infrastructure/cli/local/validate-data")

    assert result.returncode == 1
    assert result.stdout.splitlines()[0] == "Traceback"
    assert summary(result)["outcome"] == "could_not_run"
