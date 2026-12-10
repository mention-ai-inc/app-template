from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
LINK_MAIN_ENV = "infrastructure/cli/_helpers/link-main-env"
CLEAN_WORKTREES = "infrastructure/cli/local/clean-worktrees"
TWO_HOURS_AGO = f"@{int(time.time()) - 7200} +0000"


def git(directory: Path, *arguments: str, **environment: str) -> str:
    result = subprocess.run(
        ["git", *arguments],
        cwd=directory,
        text=True,
        capture_output=True,
        env={**os.environ, **environment},
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def commit(directory: Path, name: str, *, at: str | None = None) -> None:
    (directory / name).write_text(name)
    git(directory, "add", name)
    dates = {"GIT_AUTHOR_DATE": at, "GIT_COMMITTER_DATE": at} if at else {}
    git(directory, "commit", "-q", "-m", name, **dates)


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    repository = (tmp_path / "repository").resolve()
    repository.mkdir()
    git(repository, "init", "-q", "-b", "main")
    git(repository, "config", "user.email", "walker@example.com")
    git(repository, "config", "user.name", "Walker")
    for script in (LINK_MAIN_ENV, CLEAN_WORKTREES):
        (repository / script).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / script, repository / script)
    (repository / ".gitignore").write_text(".claude/worktrees/\n.env\n")
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "base", GIT_AUTHOR_DATE=TWO_HOURS_AGO, GIT_COMMITTER_DATE=TWO_HOURS_AGO)
    return repository


def add_worktree(repository: Path, path: Path, branch: str, *, at: str | None = TWO_HOURS_AGO) -> Path:
    dates = {"GIT_COMMITTER_DATE": at} if at else {}
    git(repository, "worktree", "add", "-q", "-b", branch, str(path), **dates)
    return path


def agent_worktree(repository: Path, name: str, *, at: str | None = TWO_HOURS_AGO) -> Path:
    return add_worktree(repository, repository / ".claude" / "worktrees" / name, name, at=at)


def run(directory: Path, script: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run([str(script)], cwd=directory, text=True, capture_output=True)


def worktrees(repository: Path) -> set[str]:
    listing = git(repository, "worktree", "list", "--porcelain")
    return {line.removeprefix("worktree ") for line in listing.splitlines() if line.startswith("worktree ")}


def clean(repository: Path) -> subprocess.CompletedProcess[str]:
    result = run(repository, repository / CLEAN_WORKTREES)
    assert result.returncode == 0, result.stdout + result.stderr
    return result


def test_a_worktree_links_the_main_checkouts_env(repository: Path, tmp_path: Path) -> None:
    (repository / ".env").write_text("SECRET=1\n")
    worktree = add_worktree(repository, tmp_path / "elsewhere", "feature")

    result = run(worktree, repository / LINK_MAIN_ENV)

    assert result.returncode == 0
    assert (worktree / ".env").is_symlink()
    assert (worktree / ".env").resolve() == (repository / ".env").resolve()


def test_a_real_env_in_the_worktree_is_never_replaced(repository: Path, tmp_path: Path) -> None:
    (repository / ".env").write_text("SECRET=1\n")
    worktree = add_worktree(repository, tmp_path / "elsewhere", "feature")
    (worktree / ".env").write_text("SECRET=own\n")

    run(worktree, repository / LINK_MAIN_ENV)

    assert not (worktree / ".env").is_symlink()
    assert (worktree / ".env").read_text() == "SECRET=own\n"


def test_a_dangling_link_in_the_worktree_is_left_alone(repository: Path, tmp_path: Path) -> None:
    (repository / ".env").write_text("SECRET=1\n")
    worktree = add_worktree(repository, tmp_path / "elsewhere", "feature")
    (worktree / ".env").symlink_to(tmp_path / "missing")

    run(worktree, repository / LINK_MAIN_ENV)

    assert os.readlink(worktree / ".env") == str(tmp_path / "missing")


def test_without_an_env_in_the_main_checkout_nothing_is_linked(repository: Path, tmp_path: Path) -> None:
    worktree = add_worktree(repository, tmp_path / "elsewhere", "feature")

    result = run(worktree, repository / LINK_MAIN_ENV)

    assert result.returncode == 0
    assert not (worktree / ".env").exists()
    assert not (worktree / ".env").is_symlink()


def test_the_main_checkout_is_left_alone(repository: Path) -> None:
    result = run(repository, repository / LINK_MAIN_ENV)

    assert result.returncode == 0
    assert not (repository / ".env").is_symlink()
    assert not (repository / ".env").exists()


def test_outside_a_repository_nothing_happens(repository: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()

    result = run(outside, repository / LINK_MAIN_ENV)

    assert result.returncode == 0
    assert list(outside.iterdir()) == []


def test_a_clean_merged_idle_agent_worktree_is_removed_with_its_branch(repository: Path) -> None:
    worktree = agent_worktree(repository, "done")

    result = clean(repository)

    assert f"Removed {worktree}." in result.stdout
    assert str(worktree) not in worktrees(repository)
    assert git(repository, "branch", "--list", "done") == ""


def test_a_dirty_agent_worktree_is_kept(repository: Path) -> None:
    worktree = agent_worktree(repository, "dirty")
    (worktree / "notes.txt").write_text("unsaved")

    result = clean(repository)

    assert f"Keeping {worktree}: uncommitted changes." in result.stdout
    assert str(worktree) in worktrees(repository)


def test_an_unmerged_agent_worktree_is_kept(repository: Path) -> None:
    worktree = agent_worktree(repository, "unmerged")
    commit(worktree, "work.txt", at=TWO_HOURS_AGO)

    result = clean(repository)

    assert f"Keeping {worktree}: not merged." in result.stdout
    assert str(worktree) in worktrees(repository)
    assert git(repository, "branch", "--list", "unmerged") != ""


def test_a_recently_active_agent_worktree_is_kept(repository: Path) -> None:
    worktree = agent_worktree(repository, "active", at=None)

    result = clean(repository)

    assert f"Keeping {worktree}: active in the last hour." in result.stdout
    assert str(worktree) in worktrees(repository)


def test_the_main_checkout_and_unrelated_worktrees_are_never_touched(repository: Path, tmp_path: Path) -> None:
    unrelated = add_worktree(repository, tmp_path / "unrelated", "unrelated")
    before = worktrees(repository)

    result = clean(repository)

    assert worktrees(repository) == before
    assert str(repository) in before
    assert str(unrelated) in before
    assert result.stdout == ""
    assert git(repository, "branch", "--list", "unrelated") != ""


def test_the_agent_worktree_it_runs_from_is_kept(repository: Path) -> None:
    worktree = agent_worktree(repository, "self")

    result = run(worktree, repository / CLEAN_WORKTREES)

    assert result.returncode == 0, result.stderr
    assert str(worktree) in worktrees(repository)
