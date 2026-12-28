from __future__ import annotations

import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
SCRIPT = "infrastructure/cli/provider/test-firestore-emulator"
FAKE_DOCKER = """#!/bin/bash
echo "$*" >> "$TRACE"
case "$1" in
    info) exit "${DOCKER_STATUS:-0}" ;;
    run) exit "${RUN_STATUS:-0}" ;;
    port) echo 127.0.0.1:54321 ;;
    inspect) echo "${RUNNING:-true}" ;;
    logs) echo "java stopped" ;;
esac
"""
FAKE_CURL = '#!/bin/bash\nexit "${CURL_STATUS:-0}"\n'
FAKE_M = '#!/bin/bash\necho "m $* at $FIRESTORE_EMULATOR_HOST" >> "$TRACE"\n[ -z "$HANG" ] || sleep 30\nexit "${TESTS_STATUS:-0}"\n'


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    for relative, content in {
        "bin/docker": FAKE_DOCKER,
        "bin/curl": FAKE_CURL,
        "infrastructure/cli/_bin/m": FAKE_M,
    }.items():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        path.chmod(0o755)
    (tmp_path / SCRIPT).parent.mkdir(parents=True)
    shutil.copy2(ROOT / SCRIPT, tmp_path / SCRIPT)
    return tmp_path


def environment(repository: Path, **overrides: str) -> dict[str, str]:
    path = f"{repository / 'bin'}{os.pathsep}{os.environ['PATH']}"
    return {**os.environ, "PATH": path, "TRACE": str(repository / "trace"), **overrides}


def run(repository: Path, **overrides: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [repository / SCRIPT],
        cwd=repository,
        env=environment(repository, **overrides),
        capture_output=True,
        text=True,
        timeout=30,
    )


def trace(repository: Path) -> list[str]:
    path = repository / "trace"
    return path.read_text().splitlines() if path.exists() else []


def assert_container_removed(repository: Path) -> None:
    (started,) = [line.split() for line in trace(repository) if line.startswith("run ")]
    name = started[started.index("--name") + 1]
    assert trace(repository)[-1] == f"rm --force {name}"


@pytest.mark.parametrize("status", [0, 5])
def test_the_tests_run_against_the_emulator_and_decide_the_status(repository: Path, status: int) -> None:
    result = run(repository, TESTS_STATUS=str(status))

    assert result.returncode == status, result.stderr
    assert "m test-provider-gcp at 127.0.0.1:54321" in trace(repository)
    assert any("--publish 127.0.0.1::8681" in line for line in trace(repository))
    assert_container_removed(repository)


def test_without_docker_nothing_is_started(repository: Path) -> None:
    result = run(repository, DOCKER_STATUS="1")

    assert result.returncode == 1
    assert "Docker is not running" in result.stderr
    assert trace(repository) == ["info"]


def test_a_container_that_does_not_start_is_removed(repository: Path) -> None:
    result = run(repository, RUN_STATUS="125")

    assert result.returncode == 1
    assert "could not be started" in result.stderr
    assert_container_removed(repository)


def test_an_emulator_that_stops_early_shows_its_log(repository: Path) -> None:
    result = run(repository, CURL_STATUS="7", RUNNING="false")

    assert result.returncode == 1
    assert "java stopped" in result.stdout + result.stderr
    assert not [line for line in trace(repository) if line.startswith("m ")]
    assert_container_removed(repository)


@pytest.mark.parametrize("interruption", [signal.SIGINT, signal.SIGTERM, signal.SIGHUP])
def test_an_interrupted_run_removes_the_container(repository: Path, interruption: signal.Signals) -> None:
    process = subprocess.Popen(
        [repository / SCRIPT], cwd=repository, env=environment(repository, HANG="yes"), start_new_session=True
    )
    deadline = time.monotonic() + 10
    while not any(line.startswith("m ") for line in trace(repository)):
        assert time.monotonic() < deadline
        time.sleep(0.05)

    os.killpg(process.pid, interruption)

    assert process.wait(timeout=10) == 128 + interruption
    assert_container_removed(repository)
