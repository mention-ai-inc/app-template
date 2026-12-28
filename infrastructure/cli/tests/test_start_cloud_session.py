from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = "infrastructure/cli/env-setup/start-cloud-session"
FAKE_M = '#!/bin/bash\necho "m $* in $PWD" >> "$TRACE"\n'
WORKING_M = f"{FAKE_M}echo installed\n"
FAILING_M = f"{FAKE_M}seq 1 30\necho 'no route to registry' >&2\nexit 7\n"
INHERITED = ("CLAUDE_CODE_REMOTE", "CLAUDE_PROJECT_DIR", "CLAUDE_ENV_FILE")


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    repository = tmp_path / "a repository"
    (repository / SCRIPT).parent.mkdir(parents=True)
    shutil.copy2(ROOT / SCRIPT, repository / SCRIPT)
    install_m(repository, WORKING_M)
    return repository


def install_m(repository: Path, content: str) -> None:
    m = repository / "infrastructure/cli/_bin/m"
    m.parent.mkdir(parents=True, exist_ok=True)
    m.write_text(content)
    m.chmod(m.stat().st_mode | stat.S_IXUSR)


def start(repository: Path, **overrides: str) -> subprocess.CompletedProcess[str]:
    home = repository.parent
    inherited = {key: value for key, value in os.environ.items() if key not in INHERITED}
    session = {
        "CLAUDE_CODE_REMOTE": "true",
        "CLAUDE_PROJECT_DIR": str(repository),
        "CLAUDE_ENV_FILE": str(home / "session.env"),
        "TMPDIR": str(home),
        "TRACE": str(home / "trace"),
    }
    return subprocess.run(
        [repository / SCRIPT], cwd=home, text=True, capture_output=True, env=inherited | session | overrides
    )


@pytest.mark.parametrize("remote", ["", "false"])
def test_a_local_session_is_left_alone(repository: Path, remote: str) -> None:
    before = sorted(repository.parent.rglob("*"))

    result = start(repository, CLAUDE_CODE_REMOTE=remote)

    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")
    assert sorted(repository.parent.rglob("*")) == before


def test_a_cloud_session_is_initialized_from_the_project_directory(repository: Path) -> None:
    result = start(repository)

    assert (result.returncode, result.stderr) == (0, "")
    assert len(result.stdout.splitlines()) == 1
    assert "ready" in result.stdout
    assert "m is on the PATH" in result.stdout
    assert (repository.parent / "trace").read_text() == f"m init in {repository}\n"


@pytest.mark.parametrize("ending", ["\n", ""])
def test_resuming_keeps_other_hooks_lines_and_repeats_none(repository: Path, ending: str) -> None:
    environment = repository.parent / "session.env"
    environment.write_text(f"export OTHER=kept{ending}")

    start(repository)
    start(repository)

    assert environment.read_text().splitlines() == [
        "export OTHER=kept",
        f'export PATH="{repository}/infrastructure/cli/_bin:$PATH"',
        "export PYRIGHT_PYTHON_FORCE_VERSION=latest",
    ]


def test_later_commands_find_m(repository: Path) -> None:
    start(repository)

    found = subprocess.run(
        ["bash", "-c", 'source "$1"; command -v m; echo "$PYRIGHT_PYTHON_FORCE_VERSION"', "-", "session.env"],
        cwd=repository.parent,
        text=True,
        capture_output=True,
        check=True,
    )

    assert found.stdout.splitlines() == [f"{repository}/infrastructure/cli/_bin/m", "latest"]


def test_a_failed_install_reports_the_end_of_its_log_and_still_puts_m_on_the_path(repository: Path) -> None:
    install_m(repository, FAILING_M)

    result = start(repository)

    summary, *tail = result.stdout.splitlines()
    assert result.returncode == 0
    assert "failed" in summary
    assert str(repository.parent / "start-cloud-session.log") in summary
    assert tail == [*map(str, range(12, 31)), "no route to registry"]
    assert "_bin:$PATH" in (repository.parent / "session.env").read_text()


@pytest.mark.parametrize("environment", ["", "missing/session.env", "."])
@pytest.mark.parametrize(("m", "outcome"), [(WORKING_M, "ready"), (FAILING_M, "failed")])
def test_without_a_writable_environment_file_the_session_is_told_how_to_call_m(
    repository: Path, environment: str, m: str, outcome: str
) -> None:
    install_m(repository, m)

    result = start(repository, CLAUDE_ENV_FILE=environment and str(repository.parent / environment))

    assert (result.returncode, result.stderr) == (0, "")
    assert outcome in result.stdout
    assert "m is on the PATH" not in result.stdout
    assert f"call it as {repository}/infrastructure/cli/_bin/m." in result.stdout


def test_the_session_start_hook_runs_the_script() -> None:
    settings = json.loads((ROOT / ".claude/settings.json").read_text())

    (group,) = settings["hooks"]["SessionStart"]
    (hook,) = group["hooks"]
    assert group["matcher"] == "startup|resume"
    assert hook["command"] == f'"$CLAUDE_PROJECT_DIR"/{SCRIPT}'
    assert os.access(ROOT / SCRIPT, os.X_OK)
