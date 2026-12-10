from typing import Any

import pytest
from botocore.exceptions import ClientError

from control_plane._testutils.deployables import a_service
from control_plane.infrastructure.errors import InfrastructureError, InfrastructureErrorType
from control_plane_provider_aws.dynamodb import DynamoDbDocumentStore
from control_plane_provider_aws.transactions import BufferedWrite
from control_plane_provider_aws.unit_of_work import absent_update_targets, is_contention
from tests.infrastructure.persistence.mocks import MainId, MockPartitionKey, SimpleEntity


def _cancelled(*reasons: str) -> ClientError:
    return ClientError(
        {  # pyright: ignore[reportArgumentType]
            "Error": {"Code": "TransactionCanceledException", "Message": "Transaction cancelled"},
            "CancellationReasons": [{"Code": reason} for reason in reasons],
        },
        "TransactWriteItems",
    )


class TestCommitFailures:
    @pytest.mark.parametrize(
        "reasons",
        [
            ("ConditionalCheckFailed",),
            ("None", "TransactionConflict"),
            ("ConditionalCheckFailed", "TransactionConflict"),
        ],
    )
    def test_a_cancellation_by_conditions_or_conflicts_is_contention(self, reasons: tuple[str, ...]) -> None:
        assert is_contention(_cancelled(*reasons))

    @pytest.mark.parametrize(
        "reasons",
        [
            ("ValidationError",),
            ("None", "ItemCollectionSizeLimitExceeded"),
            ("ConditionalCheckFailed", "ValidationError"),
            (),
        ],
    )
    def test_a_cancellation_for_any_other_reason_is_not_contention(self, reasons: tuple[str, ...]) -> None:
        assert not is_contention(_cancelled(*reasons))


UPDATE = BufferedWrite(key=("notes#a", "root"), operation="update", field_updates={"name": "after"})
PUT = BufferedWrite(key=("notes#b", "root"), operation="put", item={})
FAILED_WITHOUT_ITEM: dict[str, Any] = {"Code": "ConditionalCheckFailed"}
FAILED_WITH_ITEM: dict[str, Any] = {"Code": "ConditionalCheckFailed", "Item": {"pk": {"S": "notes#a"}}}
UNCANCELLED: dict[str, Any] = {"Code": "None"}


def _cancelled_by(*reasons: dict[str, Any]) -> ClientError:
    return ClientError(
        {  # pyright: ignore[reportArgumentType]
            "Error": {"Code": "TransactionCanceledException", "Message": "Transaction cancelled"},
            "CancellationReasons": list(reasons),
        },
        "TransactWriteItems",
    )


class TestAbsentUpdateTargets:
    def test_an_update_whose_condition_failed_with_no_item_is_an_absent_target(self) -> None:
        error = _cancelled_by(UNCANCELLED, FAILED_WITHOUT_ITEM)

        assert absent_update_targets(error, writes=[PUT, UPDATE]) == [UPDATE.key]

    @pytest.mark.parametrize(
        ("reasons", "writes"),
        [
            pytest.param((FAILED_WITH_ITEM,), [UPDATE], id="the_item_is_there_so_its_version_moved"),
            pytest.param((FAILED_WITHOUT_ITEM,), [PUT], id="a_put_never_needs_the_item"),
            pytest.param((UNCANCELLED, FAILED_WITHOUT_ITEM), [UPDATE], id="a_read_condition_check_failed"),
            pytest.param(
                (FAILED_WITHOUT_ITEM, FAILED_WITH_ITEM), [UPDATE, UPDATE], id="another_update_lost_its_version"
            ),
            pytest.param(
                (FAILED_WITHOUT_ITEM, {"Code": "TransactionConflict"}), [UPDATE, PUT], id="a_concurrent_transaction"
            ),
            pytest.param((), [UPDATE], id="no_reasons"),
        ],
    )
    def test_anything_else_is_not_an_absent_target(
        self, reasons: tuple[dict[str, Any], ...], writes: list[BufferedWrite]
    ) -> None:
        assert absent_update_targets(_cancelled_by(*reasons), writes=writes) == []


@pytest.fixture
def store_on_a_missing_table(
    provider_under_test: Any,  # noqa: ARG001
    monkeypatch: pytest.MonkeyPatch,
) -> DynamoDbDocumentStore[SimpleEntity, MockPartitionKey]:
    monkeypatch.setenv("DYNAMODB_TABLE_NAME", "missing")
    return DynamoDbDocumentStore(
        collection="refused", model=SimpleEntity, partition_key_type=MockPartitionKey, service=a_service()
    )


class TestRefusedCalls:
    async def test_a_refused_create_is_an_infrastructure_error(
        self, store_on_a_missing_table: DynamoDbDocumentStore[SimpleEntity, MockPartitionKey]
    ) -> None:
        entity = SimpleEntity(id=MainId(), name="refused")

        with pytest.raises(InfrastructureError) as exc_info:
            await store_on_a_missing_table.create(
                document_id=store_on_a_missing_table.to_document_id(entity.id), document_data=entity
            )

        assert exc_info.value.error_type == InfrastructureErrorType.CLOUD_ERROR

    async def test_a_refused_field_query_is_an_infrastructure_error(
        self, store_on_a_missing_table: DynamoDbDocumentStore[SimpleEntity, MockPartitionKey]
    ) -> None:
        with pytest.raises(InfrastructureError) as exc_info:
            await store_on_a_missing_table.query_fields(fields=["name"])

        assert exc_info.value.error_type == InfrastructureErrorType.CLOUD_ERROR
