from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar

from control_plane.application.ports.transactions import ITransaction
from control_plane.infrastructure.errors import InfrastructureError, InfrastructureErrorType
from control_plane.providers.registry import get_cloud_provider

type AfterCommit = Callable[[], Awaitable[object]]

_active_transaction: ContextVar[ITransaction | None] = ContextVar("active_transaction", default=None)
_after_commit: ContextVar[list[AfterCommit] | None] = ContextVar("after_commit", default=None)


def after_commit(callback: AfterCommit, /) -> None:
    callbacks = _after_commit.get()
    if callbacks is None:
        raise InfrastructureError(
            error_type=InfrastructureErrorType.ENVIRONMENT_ERROR, message="Unit of work not initialized"
        )

    callbacks.append(callback)


@asynccontextmanager
async def collect_after_commit() -> AsyncGenerator[None]:
    callbacks: list[AfterCommit] = []
    token = _after_commit.set(callbacks)
    try:
        yield
    finally:
        _after_commit.reset(token)

    for callback in callbacks:
        await callback()


@asynccontextmanager
async def unit_of_work() -> AsyncGenerator[None]:
    async with collect_after_commit(), _transaction():
        yield


def active_uow() -> ITransaction | None:
    return _active_transaction.get()


def get_current_uow() -> ITransaction:
    return get_cloud_provider().current_transaction()


@asynccontextmanager
async def _transaction() -> AsyncGenerator[None]:
    provider = get_cloud_provider()
    async with provider.unit_of_work():
        token = _active_transaction.set(provider.current_transaction())
        try:
            yield
        finally:
            _active_transaction.reset(token)
