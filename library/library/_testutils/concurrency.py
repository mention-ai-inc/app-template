from collections.abc import Callable
from typing import Any

from control_plane.application.errors import ApplicationError, ApplicationErrorType
from library.domain.repositories import IRepository


def conflict_once(repository: IRepository[Any, Any, Any, Any], /, *, when: Callable[[Any], bool]) -> None:
    save = repository.save
    fired = False

    async def conflicting_save(aggregate: Any, /) -> None:
        nonlocal fired
        if not fired and when(aggregate):
            fired = True
            raise ApplicationError(
                error_type=ApplicationErrorType.TRANSACTION_CONFLICT,
                message=f"{aggregate.id} was written by another transaction",
            )
        await save(aggregate)

    setattr(repository, "save", conflicting_save)  # noqa: B010
