from typing import Any

import pytest
from botocore.exceptions import ClientError

from control_plane.domain.value_objects.common import Service
from control_plane.infrastructure.errors import InfrastructureError, InfrastructureErrorType
from control_plane_provider_aws.dynamodb import DynamoDbDocumentStore
from control_plane_provider_aws.unit_of_work import is_contention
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


@pytest.fixture
def store_on_a_missing_table(
    provider_under_test: Any,  # noqa: ARG001
    monkeypatch: pytest.MonkeyPatch,
) -> DynamoDbDocumentStore[SimpleEntity, MockPartitionKey]:
    monkeypatch.setenv("DYNAMODB_TABLE_NAME", "missing")
    return DynamoDbDocumentStore(
        collection="refused", model=SimpleEntity, partition_key_type=MockPartitionKey, service=Service.NOTES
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
