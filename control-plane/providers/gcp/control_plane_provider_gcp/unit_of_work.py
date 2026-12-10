from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from contextvars import ContextVar

from google.api_core.exceptions import InvalidArgument, NotFound
from google.cloud.firestore_v1 import ReadAfterWriteError

from control_plane.application.errors import ApplicationError, ApplicationErrorType
from control_plane.infrastructure.errors import InfrastructureError, InfrastructureErrorType
from control_plane_provider_gcp.firestore import CONTENTION_ERRORS, UOW, Firestore, contention_conflict

_transaction: ContextVar[UOW | None] = ContextVar("uow", default=None)


@asynccontextmanager
async def gcp_unit_of_work() -> AsyncGenerator[None]:
    transaction = Firestore.get_client().transaction()
    old_uow = _transaction.get()
    try:
        transaction._clean_up()  # pyright: ignore[reportPrivateUsage]
        await transaction._begin()  # pyright: ignore[reportPrivateUsage]
        uow = UOW(transaction)
        _transaction.set(uow)
        yield
        await _commit_once(uow)
    except Exception as error:
        if transaction.in_progress:
            try:
                await transaction._rollback()  # pyright: ignore[reportPrivateUsage]
            except Exception:
                pass
        if isinstance(error, CONTENTION_ERRORS):
            raise contention_conflict(error) from error
        if isinstance(error, ReadAfterWriteError):
            raise InfrastructureError(
                error_type=InfrastructureErrorType.CLOUD_ERROR,
                message=(
                    "Read after write inside a unit of work. Phase every read before the first write "
                    "(see .agents/rules/read-after-write.md)"
                ),
            ) from error
        if isinstance(error, InvalidArgument):
            if __is_transient_transaction_error(error):
                raise ApplicationError(
                    error_type=ApplicationErrorType.TRANSACTION_CONFLICT,
                    message=f"The database transaction was no longer valid: {error}",
                    public_message="Error connecting to the database. Probably temporary! Please try again.",
                ) from error
            raise InfrastructureError(
                error_type=InfrastructureErrorType.CLOUD_ERROR,
                message=f"Firestore rejected the transaction as invalid: {error}",
                public_message="The database rejected the request. Please try again later.",
            ) from error
        raise error
    finally:
        _transaction.set(old_uow)


def get_current_gcp_transaction() -> UOW:
    uow = _transaction.get()
    if uow is None:
        raise InfrastructureError(
            error_type=InfrastructureErrorType.ENVIRONMENT_ERROR, message="Unit of work not initialized"
        )

    return uow


async def _commit_once(transaction: UOW) -> None:
    client = transaction._client  # pyright: ignore[reportPrivateUsage]
    try:
        await client._firestore_api.commit(  # pyright: ignore[reportPrivateUsage]
            request={
                "database": client._database_string,  # pyright: ignore[reportPrivateUsage]
                "writes": transaction._write_pbs,  # pyright: ignore[reportPrivateUsage]
                "transaction": transaction._id,  # pyright: ignore[reportPrivateUsage]
            },
            metadata=client._rpc_metadata,  # pyright: ignore[reportPrivateUsage]
            retry=None,
        )
    except NotFound as error:
        raise ApplicationError(
            error_type=ApplicationErrorType.RESOURCE_NOT_FOUND,
            message=f"A document the unit of work updates does not exist: {error}",
            public_message="The requested resource was not found",
        ) from error
    transaction._clean_up()  # pyright: ignore[reportPrivateUsage]


def __is_transient_transaction_error(error: InvalidArgument) -> bool:
    message = str(error).lower()
    return "transaction" in message and ("expired" in message or "no longer valid" in message)
