import asyncio
from collections.abc import Awaitable, Callable, Iterable

from control_plane.application.errors import ApplicationError, ApplicationErrorType


async def race[ResultT](*contenders: Callable[[asyncio.Barrier], Awaitable[ResultT]]) -> list[ResultT | BaseException]:
    """Run every contender at once, each handed the same barrier, and return what each produced or raised.

    A contender awaits `barrier.wait()` at the point it must not pass until all of them have reached it, so the race is
    the same on every run rather than decided by scheduling.
    """
    barrier = asyncio.Barrier(len(contenders))
    return list(await asyncio.gather(*(contender(barrier) for contender in contenders), return_exceptions=True))


def transaction_conflicts(outcomes: Iterable[object], /) -> list[ApplicationError]:
    return [
        outcome
        for outcome in outcomes
        if isinstance(outcome, ApplicationError) and outcome.error_type == ApplicationErrorType.TRANSACTION_CONFLICT
    ]


async def deliver_together(*deliveries: Callable[[], Awaitable[object]]) -> None:
    """Deliver every message at once, then redeliver each one that lost on a transaction conflict, as a queue would."""
    results = await asyncio.gather(*(delivery() for delivery in deliveries), return_exceptions=True)
    for delivery, result in zip(deliveries, results, strict=True):
        if isinstance(result, ApplicationError) and result.error_type == ApplicationErrorType.TRANSACTION_CONFLICT:
            await delivery()
        elif isinstance(result, BaseException):
            raise result


async def rerun_on_conflict[ResultT](entry: Callable[[], Awaitable[ResultT]], /) -> ResultT:
    try:
        return await entry()
    except ApplicationError as error:
        if error.error_type != ApplicationErrorType.TRANSACTION_CONFLICT:
            raise
        return await entry()
