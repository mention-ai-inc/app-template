from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from contextvars import ContextVar
from typing import Any, cast

from botocore.exceptions import ClientError

from control_plane.application.errors import ApplicationError, ApplicationErrorType
from control_plane.infrastructure.errors import InfrastructureError, InfrastructureErrorType
from control_plane_provider_aws.clients import client, cloud_error, error_code, get_document_table_name
from control_plane_provider_aws.serialization import AttributeValue, to_attribute_value
from control_plane_provider_aws.transactions import (
    COMMIT_ITEM_LIMIT,
    PARTITION_KEY_ATTRIBUTE,
    SORT_KEY_ATTRIBUTE,
    AwsTransaction,
    BufferedWrite,
    Condition,
    DocumentKey,
    ObservedVersion,
    document_not_found,
    existence_condition,
    update_expression,
    version_condition,
)

CONFLICT_PUBLIC_MESSAGE = "Error connecting to the database. Probably temporary! Please try again."
CANCELLED_ERROR_CODE = "TransactionCanceledException"
CONTENDED_ERROR_CODES = frozenset({"TransactionConflictException", "ConditionalCheckFailedException"})
CONDITION_FAILED_REASON = "ConditionalCheckFailed"
CONTENDED_CANCELLATION_REASONS = frozenset({CONDITION_FAILED_REASON, "TransactionConflict"})
UNCANCELLED_ITEM_REASON = "None"

_transaction: ContextVar[AwsTransaction | None] = ContextVar("aws_transaction", default=None)


@asynccontextmanager
async def aws_unit_of_work() -> AsyncGenerator[None]:
    token = _transaction.set(AwsTransaction())
    try:
        yield
        transaction = _transaction.get()
        if transaction is not None:
            await commit(transaction)
    finally:
        _transaction.reset(token)


def get_current_aws_transaction() -> AwsTransaction:
    transaction = _transaction.get()
    if transaction is None:
        raise InfrastructureError(
            error_type=InfrastructureErrorType.ENVIRONMENT_ERROR, message="Unit of work not initialized"
        )
    return transaction


async def commit(transaction: AwsTransaction, /) -> None:
    transact_items = __transact_items(transaction)
    if len(transact_items) == 0:
        return

    if len(transact_items) > COMMIT_ITEM_LIMIT:
        raise InfrastructureError(
            error_type=InfrastructureErrorType.CLOUD_ERROR,
            message=(
                f"A unit of work may touch at most {COMMIT_ITEM_LIMIT} documents in one commit, "
                f"and this one touches {len(transact_items)}"
            ),
        )

    async with client("dynamodb") as dynamodb:
        try:
            await dynamodb.transact_write_items(TransactItems=transact_items)
        except ClientError as error:
            absent = absent_update_targets(error, writes=list(transaction.writes.values()))
            if absent:
                raise document_not_found(absent[0]) from error
            if is_contention(error):
                raise ApplicationError(
                    error_type=ApplicationErrorType.TRANSACTION_CONFLICT,
                    message=f"A document changed during the transaction: {error}",
                    public_message=CONFLICT_PUBLIC_MESSAGE,
                ) from error
            raise cloud_error("the transaction", error) from error


def absent_update_targets(error: ClientError, /, *, writes: list[BufferedWrite]) -> list[DocumentKey]:
    if error_code(error) != CANCELLED_ERROR_CODE:
        return []

    reasons = cast(list[dict[str, Any]], error.response.get("CancellationReasons", []))
    failed = [
        (position, reason)
        for position, reason in enumerate(reasons)
        if str(reason.get("Code", "")) != UNCANCELLED_ITEM_REASON
    ]
    if not failed or not all(
        reason.get("Code") == CONDITION_FAILED_REASON
        and "Item" not in reason
        and position < len(writes)
        and writes[position].operation == "update"
        for position, reason in failed
    ):
        return []
    return [writes[position].key for position, _ in failed]


def is_contention(error: ClientError, /) -> bool:
    code = error_code(error)
    if code in CONTENDED_ERROR_CODES:
        return True
    if code != CANCELLED_ERROR_CODE:
        return False

    reasons = cast(list[dict[str, Any]], error.response.get("CancellationReasons", []))
    codes = {str(reason.get("Code", "")) for reason in reasons} - {UNCANCELLED_ITEM_REASON}
    return len(codes) > 0 and codes <= CONTENDED_CANCELLATION_REASONS


def __transact_items(transaction: AwsTransaction, /) -> list[dict[str, Any]]:
    table_name = get_document_table_name()
    writes = transaction.writes

    transact_items = [
        __transact_item(write, table_name=table_name, expected_version=transaction.read_versions.get(write.key))
        for write in writes.values()
    ]

    transact_items.extend(
        __condition_check(key, table_name=table_name, expected_version=expected_version)
        for key, expected_version in transaction.read_versions.items()
        if key not in writes
    )

    return transact_items


def __transact_item(
    write: BufferedWrite, /, *, table_name: str, expected_version: ObservedVersion | None
) -> dict[str, Any]:
    condition = None if expected_version is None else version_condition(expected_version)

    if write.operation == "put":
        request: dict[str, Any] = {"TableName": table_name, "Item": write.item or {}}
        return {"Put": __with_condition(request, condition)}

    if write.operation == "delete":
        request = {"TableName": table_name, "Key": __key_attributes(write.key)}
        return {"Delete": __with_condition(request, condition)}

    expression, names, values = update_expression(write.field_updates or {})
    request = {
        "TableName": table_name,
        "Key": __key_attributes(write.key),
        "UpdateExpression": expression,
        "ExpressionAttributeNames": names,
        "ExpressionAttributeValues": values,
        "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
    }
    return {"Update": __with_condition(request, existence_condition(expected_version))}


def __condition_check(key: DocumentKey, /, *, table_name: str, expected_version: ObservedVersion) -> dict[str, Any]:
    request: dict[str, Any] = {"TableName": table_name, "Key": __key_attributes(key)}
    return {"ConditionCheck": __with_condition(request, version_condition(expected_version))}


def __with_condition(request: dict[str, Any], condition: Condition | None, /) -> dict[str, Any]:
    if condition is None:
        return request

    expression, names, values = condition
    request["ConditionExpression"] = expression
    if len(names) > 0:
        request["ExpressionAttributeNames"] = {**request.get("ExpressionAttributeNames", {}), **names}
    if len(values) > 0:
        request["ExpressionAttributeValues"] = {**request.get("ExpressionAttributeValues", {}), **values}
    return request


def __key_attributes(key: DocumentKey, /) -> dict[str, AttributeValue]:
    return {
        PARTITION_KEY_ATTRIBUTE: to_attribute_value(key[0]),
        SORT_KEY_ATTRIBUTE: to_attribute_value(key[1]),
    }
