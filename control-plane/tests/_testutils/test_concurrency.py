import asyncio
from collections.abc import Awaitable, Callable

import pytest

from control_plane._testutils.concurrency import deliver_together, race, rerun_on_conflict, transaction_conflicts
from control_plane.application.errors import ApplicationError, ApplicationErrorType


def __conflict() -> ApplicationError:
    return ApplicationError(error_type=ApplicationErrorType.TRANSACTION_CONFLICT, message="written by another")


async def test_race_holds_every_contender_at_the_barrier_until_all_have_arrived() -> None:
    arrived: list[str] = []
    seen_at_release: list[list[str]] = []

    def contender(name: str) -> Callable[[asyncio.Barrier], Awaitable[str]]:
        async def run(barrier: asyncio.Barrier) -> str:
            arrived.append(name)
            await barrier.wait()
            seen_at_release.append(sorted(arrived))
            return name

        return run

    outcomes = await race(contender("a"), contender("b"), contender("c"))

    assert outcomes == ["a", "b", "c"]
    assert seen_at_release == [["a", "b", "c"]] * 3


async def test_race_returns_what_a_contender_raised_instead_of_raising_it() -> None:
    async def wins(barrier: asyncio.Barrier) -> str:
        await barrier.wait()
        return "won"

    async def loses(barrier: asyncio.Barrier) -> str:
        await barrier.wait()
        raise __conflict()

    outcomes = await race(wins, loses)

    assert outcomes[0] == "won"
    assert len(transaction_conflicts(outcomes)) == 1


def test_transaction_conflicts_keeps_only_conflicts() -> None:
    other = ApplicationError(error_type=ApplicationErrorType.VALIDATION_ERROR, message="bad")

    assert transaction_conflicts([None, other, __conflict(), RuntimeError("x")])[0].error_type == (
        ApplicationErrorType.TRANSACTION_CONFLICT
    )
    assert transaction_conflicts([None, other]) == []


async def test_deliver_together_redelivers_a_delivery_that_lost_on_a_conflict() -> None:
    attempts: list[str] = []

    async def first() -> None:
        attempts.append("first")

    async def second() -> None:
        attempts.append("second")
        if attempts.count("second") == 1:
            raise __conflict()

    await deliver_together(first, second)

    assert attempts.count("second") == 2


async def test_deliver_together_raises_any_other_failure() -> None:
    async def fails() -> None:
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        await deliver_together(fails)


async def test_rerun_on_conflict_runs_the_entry_again_once() -> None:
    attempts: list[int] = []

    async def entry() -> int:
        attempts.append(1)
        if len(attempts) == 1:
            raise __conflict()
        return len(attempts)

    assert await rerun_on_conflict(entry) == 2


async def test_rerun_on_conflict_does_not_rerun_other_errors() -> None:
    async def entry() -> None:
        raise ApplicationError(error_type=ApplicationErrorType.VALIDATION_ERROR, message="bad")

    with pytest.raises(ApplicationError):
        await rerun_on_conflict(entry)
