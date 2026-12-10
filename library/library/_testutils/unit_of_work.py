from collections.abc import AsyncGenerator, Iterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from contextvars import ContextVar
from itertools import count
from typing import ClassVar

from control_plane.infrastructure.errors import InfrastructureError, InfrastructureErrorType
from control_plane.infrastructure.unit_of_work import collect_after_commit


class FakeTransactionState:
    """Per-block state for the active fake transaction.

    Mirrors the read-before-write constraint every provider's transaction enforces:
    once a write has been buffered, any subsequent read in the same block is a
    read-after-write error. `InMemoryRepository` consults this to fail tests that
    interleave reads and writes inside a `unit_of_work()` (the most common bug
    we ship — see `.claude/rules/read-after-write.md`).
    """

    _started: ClassVar[Iterator[int]] = count()

    def __init__(self) -> None:
        self.has_written = False
        self.is_open = True
        self.is_wounded = False
        self.started = next(self._started)


_active_transaction: ContextVar[FakeTransactionState | None] = ContextVar("fake_unit_of_work_transaction", default=None)


def active_transaction() -> FakeTransactionState | None:
    """The current fake transaction, or `None` when no `FakeUnitOfWork` is open.

    This is the test-side analog of production's `get_current_uow()` — it lets a
    repository fake know whether it is running inside a transaction.
    """
    return _active_transaction.get()


def require_transaction() -> FakeTransactionState:
    transaction = active_transaction()
    if transaction is None:
        raise InfrastructureError(
            error_type=InfrastructureErrorType.ENVIRONMENT_ERROR, message="Unit of work not initialized"
        )
    return transaction


@asynccontextmanager
async def in_uow() -> AsyncGenerator[None]:
    """Async context manager for a single fake transaction block in tests."""
    uow = FakeUnitOfWork()
    async with uow():
        yield


class FakeUnitOfWork:
    """No-op async context manager satisfying `IUnitOfWork`.

    Tracks `enter_count` (how many times the context manager was entered) so
    tests can assert that a use case wrapped its work in a transaction.

    While entered, it publishes a `FakeTransactionState` via a `ContextVar` —
    exactly how production's `unit_of_work()` publishes the real transaction via
    `get_current_uow()`. `InMemoryRepository` reads that state to enforce the
    read-before-write rule, so read-after-write bugs fail in tests
    instead of only in production. Callbacks registered with `after_commit` run when the block exits cleanly, as
    they do after production's commit.
    """

    def __init__(self) -> None:
        self.enter_count = 0

    def __call__(self) -> AbstractAsyncContextManager[None]:
        return self.__enter()

    @asynccontextmanager
    async def __enter(self) -> AsyncGenerator[None]:
        self.enter_count += 1
        async with collect_after_commit():
            transaction = FakeTransactionState()
            token = _active_transaction.set(transaction)
            try:
                yield
            finally:
                transaction.is_open = False
                _active_transaction.reset(token)
