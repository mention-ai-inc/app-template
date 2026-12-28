import os
import sqlite3
import threading
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path
from weakref import WeakSet

from control_plane.application.errors import ApplicationError, ApplicationErrorType
from control_plane.infrastructure.errors import InfrastructureError, InfrastructureErrorType

STATE_PATH_VARIABLE = "LOCAL_STATE_PATH"
SCHEMA_VERSION = 1
BUSY_TIMEOUT_SECONDS = 5.0
WRITE_AHEAD_LOG_RETRY_SECONDS = 0.01
OWNER_ONLY = 0o600
PRIMARY_RESULT_CODE_MASK = 0xFF

TABLES = (
    """
    CREATE TABLE documents (
        collection_id TEXT NOT NULL,
        document_id TEXT NOT NULL,
        data TEXT NOT NULL,
        version INTEGER NOT NULL,
        PRIMARY KEY (collection_id, document_id)
    ) WITHOUT ROWID
    """,
    """
    CREATE TABLE versions (
        collection_id TEXT NOT NULL,
        document_id TEXT NOT NULL,
        version INTEGER NOT NULL,
        PRIMARY KEY (collection_id, document_id)
    ) WITHOUT ROWID
    """,
    """
    CREATE TABLE messages (
        sequence INTEGER PRIMARY KEY AUTOINCREMENT,
        topic TEXT NOT NULL,
        data TEXT NOT NULL,
        attributes TEXT NOT NULL,
        message_id TEXT NOT NULL UNIQUE,
        publish_time REAL NOT NULL
    )
    """,
    """
    CREATE TABLE tasks (
        sequence INTEGER PRIMARY KEY AUTOINCREMENT,
        handled_by TEXT NOT NULL,
        task TEXT NOT NULL,
        body TEXT NOT NULL,
        params TEXT,
        headers TEXT,
        scheduled_time REAL,
        name TEXT,
        UNIQUE (handled_by, task, name)
    )
    """,
    """
    CREATE TABLE deliveries (
        sequence INTEGER PRIMARY KEY AUTOINCREMENT,
        consumer TEXT NOT NULL,
        source_kind TEXT NOT NULL,
        source_id TEXT NOT NULL,
        body TEXT,
        attempts INTEGER NOT NULL DEFAULT 0,
        available_at REAL NOT NULL,
        leased_until REAL,
        state TEXT NOT NULL DEFAULT 'pending' CHECK (state IN ('pending', 'done', 'dead')),
        UNIQUE (consumer, source_kind, source_id)
    )
    """,
    "CREATE INDEX deliveries_by_availability ON deliveries (consumer, source_kind, state, available_at)",
    """
    CREATE TABLE blobs (
        bucket TEXT NOT NULL,
        path TEXT NOT NULL,
        content BLOB NOT NULL,
        saved_at REAL NOT NULL,
        PRIMARY KEY (bucket, path)
    )
    """,
    """
    CREATE TABLE signing_keys (
        identity TEXT PRIMARY KEY,
        private_key_pem TEXT NOT NULL
    )
    """,
)

_open_states: "WeakSet[LocalState]" = WeakSet()
_states_held_for_fork: list["LocalState"] = []
_shared_states: dict[str | None, "LocalState"] = {}


class LocalState:
    """The local provider's SQLite database: a file several processes share, or private memory when `path` is None.

    A connection to a file never crosses a fork: it is closed just before one, and each process opens its own on
    next use. Private memory is copied by the fork, so a child starts from what its parent held.
    """

    def __init__(self, path: str | None = None, /) -> None:
        self._path = path
        self._lock = threading.RLock()
        self._connection: sqlite3.Connection | None = None
        _open_states.add(self)

    @contextmanager
    def connect(self) -> Generator[sqlite3.Connection]:
        with self._lock, _contention_is_a_conflict():
            if self._connection is None:
                self._connection = self.__open()
            yield self._connection

    @contextmanager
    def transaction(self) -> Generator[sqlite3.Connection]:
        with self.connect() as connection:
            if connection.in_transaction:
                yield connection
                return
            with _immediate_transaction(connection):
                yield connection

    def close(self) -> None:
        with self._lock:
            if self._connection is not None:
                self._connection.close()
                self._connection = None

    def prepare_to_fork(self) -> None:
        self._lock.acquire()
        if self._path is not None:
            self.close()

    def resume_in_parent(self) -> None:
        self._lock.release()

    def resume_in_child(self) -> None:
        self._lock = threading.RLock()

    def __open(self) -> sqlite3.Connection:
        if self._path is not None:
            _create_private_file(Path(self._path))
        connection = sqlite3.connect(
            self._path or ":memory:",
            timeout=BUSY_TIMEOUT_SECONDS,
            isolation_level=None,
            check_same_thread=False,
        )
        try:
            if self._path is not None:
                _use_write_ahead_log(connection)
                connection.execute("PRAGMA synchronous = NORMAL")
            self.__prepare_schema(connection)
        except BaseException:
            connection.close()
            raise
        return connection

    def __prepare_schema(self, connection: sqlite3.Connection, /) -> None:
        if _schema_version(connection) == SCHEMA_VERSION:
            return
        with _immediate_transaction(connection):
            found = _schema_version(connection)
            if found == SCHEMA_VERSION:
                return
            if found != 0 or _has_tables(connection):
                raise InfrastructureError(
                    error_type=InfrastructureErrorType.ENVIRONMENT_ERROR,
                    message=(
                        f"{self._path} holds local state in schema {found}, and this code reads schema "
                        f"{SCHEMA_VERSION}. Stop every process using it, delete the file and its -wal and -shm "
                        "companions, and start again."
                    ),
                )
            for statement in TABLES:
                connection.execute(statement)
            connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")


def shared_state() -> LocalState:
    path = os.getenv(STATE_PATH_VARIABLE) or None
    if path not in _shared_states:
        _shared_states[path] = LocalState(path)
    return _shared_states[path]


def private_state() -> Callable[[], LocalState]:
    state = LocalState()
    return lambda: state


@contextmanager
def _immediate_transaction(connection: sqlite3.Connection, /) -> Generator[None]:
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield
        connection.execute("COMMIT")
    except BaseException:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        raise


@contextmanager
def _contention_is_a_conflict() -> Generator[None]:
    try:
        yield
    except sqlite3.OperationalError as error:
        if not _is_busy(error):
            raise
        raise ApplicationError(
            error_type=ApplicationErrorType.TRANSACTION_CONFLICT,
            message=f"The local state stayed locked by another process for {BUSY_TIMEOUT_SECONDS} seconds: {error}",
            public_message="Error connecting to the database. Probably temporary! Please try again.",
        ) from error


def _is_busy(error: sqlite3.OperationalError, /) -> bool:
    return error.sqlite_errorcode & PRIMARY_RESULT_CODE_MASK == sqlite3.SQLITE_BUSY


def _use_write_ahead_log(connection: sqlite3.Connection, /) -> None:
    """SQLite's own busy timeout does not cover this switch, so processes opening a new file together retry it here."""
    gives_up_at = time.monotonic() + BUSY_TIMEOUT_SECONDS
    while True:
        try:
            connection.execute("PRAGMA journal_mode = WAL")
            return
        except sqlite3.OperationalError as error:
            if not _is_busy(error) or time.monotonic() >= gives_up_at:
                raise
            time.sleep(WRITE_AHEAD_LOG_RETRY_SECONDS)


def _schema_version(connection: sqlite3.Connection, /) -> int:
    return connection.execute("PRAGMA user_version").fetchone()[0]


def _has_tables(connection: sqlite3.Connection, /) -> bool:
    return connection.execute("SELECT EXISTS (SELECT 1 FROM sqlite_master)").fetchone()[0] == 1


def _create_private_file(path: Path, /) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(mode=OWNER_ONLY)


def _prepare_to_fork() -> None:
    for state in list(_open_states):
        state.prepare_to_fork()
        _states_held_for_fork.append(state)


def _resume_in_parent() -> None:
    while _states_held_for_fork:
        _states_held_for_fork.pop().resume_in_parent()


def _resume_in_child() -> None:
    while _states_held_for_fork:
        _states_held_for_fork.pop().resume_in_child()


os.register_at_fork(before=_prepare_to_fork, after_in_parent=_resume_in_parent, after_in_child=_resume_in_child)
