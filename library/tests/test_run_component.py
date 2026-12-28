import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
LANGUAGE_SLOT = "infrastructure/cli/language"
REQUIRED_TOOLS = ("basename", "uv")
MANIFEST = """
[project.scripts]
run-server-rest = "notes_service.app:main"
run-pool-triggers = "notes_service.pool:main"
"""
REPORT = """#!/bin/bash
echo "{\\"pid\\": $$, \\"directory\\": \\"$(basename "$PWD")\\", \\"service\\": \\"$SERVICE\\", \\"name\\": \\"$(basename "$0")\\"}"
exit 7
"""


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    shutil.copytree(ROOT / LANGUAGE_SLOT, tmp_path / LANGUAGE_SLOT)
    service = tmp_path / "services/notes"
    service.mkdir(parents=True)
    (service / "pyproject.toml").write_text(MANIFEST)
    executables = service / ".venv/bin"
    executables.mkdir(parents=True)
    for name in ("run-server-rest", "run-job-unlisted"):
        (executables / name).write_text(REPORT)
        (executables / name).chmod(0o755)
    tools = tmp_path / "tools"
    tools.mkdir()
    for name in REQUIRED_TOOLS:
        (tools / name).symlink_to(shutil.which(name) or name)
    return tmp_path


def run_component(repository: Path, *arguments: str) -> tuple[subprocess.Popen[str], str, str]:
    process = subprocess.Popen(
        [f"{LANGUAGE_SLOT}/run-component", *arguments],
        cwd=repository,
        env={"PATH": str(repository / "tools"), "HOME": str(Path.home()), "SERVICE": "notes"},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    output, errors = process.communicate(timeout=60)
    return process, output, errors


def test_it_becomes_the_component_in_the_services_directory(repository: Path) -> None:
    process, output, errors = run_component(repository, "notes", "run-server-rest")

    assert process.returncode == 7, errors
    assert json.loads(output) == {
        "pid": process.pid,
        "directory": "notes",
        "service": "notes",
        "name": "run-server-rest",
    }


@pytest.mark.parametrize(
    ("arguments", "complaint"),
    [
        (("billing", "run-server-rest"), "No service named billing"),
        (("notes", "run-job-unlisted"), "services/notes has no component named run-job-unlisted"),
        (("notes", "rest"), "services/notes has no component named rest"),
        (("notes", "../../bin/run-server-rest"), "has no component named"),
        (("notes",), "Usage"),
    ],
)
def test_what_service_components_does_not_list_is_refused(
    repository: Path, arguments: tuple[str, ...], complaint: str
) -> None:
    process, output, errors = run_component(repository, *arguments)

    assert process.returncode == 2
    assert complaint in errors
    assert output == ""


def test_a_missing_environment_says_how_to_make_it(repository: Path) -> None:
    process, _, errors = run_component(repository, "notes", "run-pool-triggers")

    assert process.returncode == 1
    assert "run m init first" in errors
