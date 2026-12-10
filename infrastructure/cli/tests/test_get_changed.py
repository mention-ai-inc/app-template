from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

GET_CHANGED = Path(__file__).resolve().parents[1] / "_helpers" / "get_changed.py"
CONTROL_PLANE_SOURCE = '[tool.uv.sources]\ncontrol-plane = { path = "../../control-plane", editable = true }\n'
LIBRARY_SOURCE = '[tool.uv.sources]\nlibrary = { path = "../../library", editable = true }\n'


def git(directory: Path, *arguments: str) -> None:
    result = subprocess.run(["git", *arguments], cwd=directory, text=True, capture_output=True)
    assert result.returncode == 0, result.stderr


def write(repository: Path, path: str, content: str = "x\n") -> None:
    (repository / path).parent.mkdir(parents=True, exist_ok=True)
    (repository / path).write_text(content)


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    repository = tmp_path / "repository"
    repository.mkdir()
    git(repository, "init", "-q", "-b", "main")
    git(repository, "config", "user.email", "walker@example.com")
    git(repository, "config", "user.name", "Walker")
    write(repository, "control-plane/pyproject.toml", '[project]\nname = "control-plane"\n')
    write(repository, "library/pyproject.toml", '[tool.uv.sources]\ncontrol-plane = { path = "../control-plane" }\n')
    write(repository, "services/notes/pyproject.toml")
    write(repository, "services/README.md")
    write(repository, "internal/admin/pyproject.toml", CONTROL_PLANE_SOURCE)
    write(repository, "internal/review/pyproject.toml", LIBRARY_SOURCE)
    write(repository, "apps/channels/pyproject.toml", LIBRARY_SOURCE)
    write(repository, "apps/web/package.json", "{}\n")
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "base")
    return repository


def changed(repository: Path, *paths: str) -> dict[str, Any]:
    for path in paths:
        write(repository, path, "changed\n")
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "change")
    result = subprocess.run(
        [sys.executable, str(GET_CHANGED), "--compare-to", "previous"],
        cwd=repository,
        text=True,
        capture_output=True,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_a_removed_service_is_not_a_changed_service(repository: Path) -> None:
    git(repository, "rm", "-q", "services/notes/pyproject.toml")
    write(repository, "services/notes/.venv/lib/site.py")
    write(repository, ".gitignore", ".venv/\n")

    assert changed(repository)["services"] == []


def test_a_file_directly_under_services_is_not_a_service(repository: Path) -> None:
    assert changed(repository, "services/README.md")["services"] == []


def test_a_change_inside_a_service_directory_names_the_service(repository: Path) -> None:
    assert changed(repository, "services/notes/notes_service/app.py", "services/README.md")["services"] == ["notes"]


def test_a_python_app_is_listed_when_its_own_files_change(repository: Path) -> None:
    diff = changed(repository, "apps/channels/channels/bot.py")

    assert diff["python_apps"] == ["channels"]
    assert diff["internal"] == []


def test_a_frontend_app_is_never_a_python_app(repository: Path) -> None:
    diff = changed(repository, "apps/web/src/main.tsx")

    assert diff["python_apps"] == []
    assert diff["web"] is True


def test_a_library_change_reaches_every_package_that_depends_on_it(repository: Path) -> None:
    diff = changed(repository, "library/library/events.py")

    assert diff["python_apps"] == ["channels"]
    assert diff["internal"] == ["review"]
    assert diff["library"] is True
    assert diff["admin"] is False


def test_a_control_plane_change_reaches_packages_through_the_library(repository: Path) -> None:
    diff = changed(repository, "control-plane/control_plane/ports.py")

    assert diff["python_apps"] == ["channels"]
    assert diff["internal"] == ["admin", "review"]
    assert diff["control_plane"] is True


def test_an_internal_deployable_beyond_admin_is_listed(repository: Path) -> None:
    diff = changed(repository, "internal/review/review/app.py")

    assert diff["internal"] == ["review"]
    assert diff["admin"] is False


def test_the_keys_the_deploy_scripts_read_are_kept(repository: Path) -> None:
    diff = changed(repository, "internal/admin/admin/cli.py")

    assert diff["admin"] is True
    assert diff["internal"] == ["admin"]
    assert set(diff) >= {"services", "library", "control_plane", "web", "mcp", "admin", "backfills", "providers"}


def detect(repository: Path, compare_to: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(GET_CHANGED), "--compare-to", compare_to, "--include-uncommitted"],
        cwd=repository,
        text=True,
        capture_output=True,
    )


def test_without_a_remote_main_is_compared_with_the_local_main_branch(repository: Path) -> None:
    git(repository, "checkout", "-q", "-b", "feature")
    write(repository, "internal/admin/admin/cli.py", "changed\n")

    result = detect(repository, "main")

    assert result.returncode == 0, result.stderr
    diff = json.loads(result.stdout)
    assert diff["admin"] is True
    assert diff["control_plane"] is False


def test_without_any_main_every_package_counts_as_changed(repository: Path) -> None:
    git(repository, "branch", "-q", "-m", "main", "trunk")

    result = detect(repository, "main")

    assert result.returncode == 0, result.stderr
    diff = json.loads(result.stdout)
    assert diff["control_plane"] is True
    assert diff["admin"] is True
    assert diff["backfills"] is True
    assert diff["services"] == ["notes"]
    assert diff["internal"] == ["admin", "review"]
    assert "treating every file as changed" in result.stderr


def test_a_first_commit_has_no_previous_and_counts_everything_as_changed(repository: Path) -> None:
    result = detect(repository, "previous")

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["services"] == ["notes"]
