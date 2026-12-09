import pytest

from control_plane.infrastructure.errors import InfrastructureError
from control_plane.infrastructure.unit_of_work import after_commit
from library._testutils.unit_of_work import FakeUnitOfWork, require_transaction


async def test_enter_count_starts_at_zero() -> None:
    uow = FakeUnitOfWork()

    assert uow.enter_count == 0


async def test_enter_count_increments_on_each_enter() -> None:
    uow = FakeUnitOfWork()

    async with uow():
        pass
    async with uow():
        pass

    assert uow.enter_count == 2


async def test_yields_none() -> None:
    uow = FakeUnitOfWork()

    async with uow() as value:
        assert value is None


async def test_after_commit_callbacks_run_once_the_block_exits_cleanly() -> None:
    uow = FakeUnitOfWork()
    ran: list[str] = []

    async def record() -> None:
        ran.append("committed")

    async with uow():
        after_commit(record)
        assert ran == []

    assert ran == ["committed"]


async def test_after_commit_callbacks_are_dropped_when_the_block_fails() -> None:
    uow = FakeUnitOfWork()
    ran: list[str] = []

    async def record() -> None:
        ran.append("committed")

    with pytest.raises(RuntimeError):
        async with uow():
            after_commit(record)
            raise RuntimeError

    assert ran == []


async def test_writing_outside_a_block_is_refused_as_it_is_in_production() -> None:
    with pytest.raises(InfrastructureError, match="Unit of work not initialized"):
        require_transaction()
