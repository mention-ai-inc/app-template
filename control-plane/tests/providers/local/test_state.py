import os
import sqlite3
import stat
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from control_plane._testutils.deployables import a_service
from control_plane.application.errors import ApplicationError, ApplicationErrorType
from control_plane.infrastructure.errors import InfrastructureError, InfrastructureErrorType
from control_plane.providers.local import state as state_module
from control_plane.providers.local.database import LocalDatabase
from control_plane.providers.local.state import SCHEMA_VERSION, STATE_PATH_VARIABLE, LocalState, shared_state
from tests.providers.local.state_worker import COUNTER_ID, INCREMENTS, counter_store

COLLECTION = "things"
CONTROL_PLANE = Path(__file__).parents[3]


@pytest.fixture
def state_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "nested" / "state.sqlite3"
    monkeypatch.setenv(STATE_PATH_VARIABLE, f"{path}")
    monkeypatch.setenv("SERVICE", a_service())
    return path


def _write(document_id: str, /, *, label: str = "a") -> None:
    LocalDatabase.write(collection_id=COLLECTION, document_id=document_id, data={"label": label})


def _labels() -> dict[str, str]:
    return {
        document_id: stored.data["label"]
        for document_id, stored in LocalDatabase.read_all(collection_id=COLLECTION).items()
    }


class TestWhereStateLives:
    def test_without_a_path_nothing_reaches_the_disk_or_another_state(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        with LocalState().transaction() as connection:
            connection.execute("INSERT INTO signing_keys VALUES ('a', 'pem')")

        with LocalState().connect() as connection:
            assert connection.execute("SELECT * FROM signing_keys").fetchall() == []
        assert list(tmp_path.iterdir()) == []

    def test_state_in_a_file_survives_a_restart(self, state_path: Path) -> None:
        _write("one")
        shared_state().close()

        assert state_path.exists()
        assert _labels() == {"one": "a"}

    def test_the_file_is_readable_by_its_owner_alone(self, state_path: Path) -> None:
        _write("one")

        assert stat.S_IMODE(state_path.stat().st_mode) == 0o600

    def test_a_file_uses_write_ahead_logging(
        self,
        state_path: Path,  # noqa: ARG002
    ) -> None:
        with shared_state().connect() as connection:
            assert connection.execute("PRAGMA journal_mode").fetchone() == ("wal",)


class TestSchema:
    @pytest.mark.parametrize(
        "statement", [f"PRAGMA user_version = {SCHEMA_VERSION + 1}", "CREATE TABLE somebody_elses (id TEXT)"]
    )
    def test_a_file_in_another_schema_is_refused_and_left_alone(self, state_path: Path, statement: str) -> None:
        state_path.parent.mkdir()
        connection = sqlite3.connect(state_path)
        connection.execute(statement)
        connection.commit()
        connection.close()

        with pytest.raises(InfrastructureError) as exc_info:
            _write("one")

        assert exc_info.value.error_type == InfrastructureErrorType.ENVIRONMENT_ERROR
        assert f"{state_path}" in exc_info.value.message
        assert "delete the file" in exc_info.value.message


class TestTransactions:
    def test_a_failure_undoes_every_write_in_the_block(
        self,
        state_path: Path,  # noqa: ARG002
    ) -> None:
        with pytest.raises(RuntimeError), LocalDatabase.atomic():
            _write("one")
            raise RuntimeError("stopped halfway")

        assert _labels() == {}

    def test_a_lock_held_too_long_is_a_conflict(self, state_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(state_module, "BUSY_TIMEOUT_SECONDS", 0.05)
        other = LocalState(f"{state_path}")

        with other.transaction(), pytest.raises(ApplicationError) as exc_info:
            _write("one")

        assert exc_info.value.error_type == ApplicationErrorType.TRANSACTION_CONFLICT

    def test_threads_share_one_state_without_losing_a_write(
        self,
        state_path: Path,  # noqa: ARG002
    ) -> None:
        threads = [
            threading.Thread(target=lambda name=name: [_write(f"{name}-{index}") for index in range(20)])
            for name in ("a", "b", "c", "d")
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert len(_labels()) == 80


class TestForking:
    def test_a_forked_process_and_its_parent_both_keep_writing_to_the_file(self, state_path: Path) -> None:
        _write("before")

        children = [self.__fork_writing(f"child-{number}") for number in range(3)]
        for index in range(20):
            _write(f"parent-{index}")

        assert [os.waitpid(child, 0)[1] for child in children] == [0, 0, 0]
        assert len(_labels()) == 1 + 20 + 3 * 20
        shared_state().close()
        assert sqlite3.connect(state_path).execute("PRAGMA integrity_check").fetchone() == ("ok",)

    def test_a_forked_process_inherits_private_memory_and_its_writes_stay_its_own(self) -> None:
        LocalDatabase.clear()
        _write("before")

        child = os.fork()
        if child == 0:
            inherited = _labels() == {"before": "a"}
            _write("child")
            os._exit(0 if inherited and len(_labels()) == 2 else 1)

        assert os.waitpid(child, 0)[1] == 0
        assert _labels() == {"before": "a"}
        LocalDatabase.clear()

    def __fork_writing(self, name: str, /) -> int:
        child = os.fork()
        if child != 0:
            return child
        try:
            for index in range(20):
                _write(f"{name}-{index}")
        except BaseException:
            os._exit(1)
        os._exit(0)


class TestTwoProcesses:
    async def test_two_processes_race_on_one_document(self, state_path: Path) -> None:
        workers = [
            subprocess.Popen(
                [sys.executable, "-m", "tests.providers.local.state_worker"],
                cwd=CONTROL_PLANE,
                env={**os.environ, STATE_PATH_VARIABLE: f"{state_path}"},
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
            )
            for _ in range(2)
        ]

        assert self.__outcomes(workers) == ["ready", "ready"]
        self.__release(workers)
        assert self.__outcomes(workers) == ["False", "True"]
        self.__release(workers)
        assert self.__outcomes(workers) == ["incremented", "incremented"]
        self.__release(workers)
        assert self.__outcomes(workers) == [f"{2 * INCREMENTS}", f"{2 * INCREMENTS}"]
        self.__release(workers)
        assert self.__outcomes(workers) == [ApplicationErrorType.TRANSACTION_CONFLICT, "committed"]
        for worker in workers:
            worker.communicate()
            assert worker.returncode == 0

        assert (await counter_store().get(document_id=COUNTER_ID)).count == 2 * INCREMENTS + 1

    def __outcomes(self, workers: list[subprocess.Popen[str]], /) -> list[str]:
        outcomes: list[str] = []
        for worker in workers:
            assert worker.stdout is not None
            outcomes.append(worker.stdout.readline().strip())
        return sorted(outcomes)

    def __release(self, workers: list[subprocess.Popen[str]], /) -> None:
        for worker in workers:
            assert worker.stdin is not None
            worker.stdin.write("\n")
            worker.stdin.flush()
