import json
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from typing import Any

import boto3
import pytest
from aws_under_test import ACCOUNT_ID, TABLE_NAME
from botocore.exceptions import ClientError
from conftest import REGION

from control_plane._testutils.deployables import a_service
from control_plane.infrastructure.errors import InfrastructureError, InfrastructureErrorType
from control_plane_provider_aws.dynamodb import DynamoDbDocumentStore
from control_plane_provider_aws.messaging import TASK_NAME_SENT_ATTRIBUTE, TASK_NAME_WINDOW, SqsTaskQueue
from control_plane_provider_aws.serialization import from_item, to_item
from control_plane_provider_aws.transactions import (
    COLLECTION_ATTRIBUTE,
    DOCUMENT_ID_ATTRIBUTE,
    PARTITION_KEY_ATTRIBUTE,
    ROOT_SORT_KEY,
    SORT_KEY_ATTRIBUTE,
    VERSION_ATTRIBUTE,
    partition_key,
)
from tests.infrastructure.persistence.mocks import ExpiringEntity, MainId, MockPartitionKey

SERVICE = a_service().value
TASK = "reindex"


@pytest.fixture
def dynamodb(provider_under_test: Any, moto_endpoint: str) -> Generator[Any]:  # noqa: ARG001
    yield boto3.client("dynamodb", endpoint_url=moto_endpoint, region_name=REGION)  # pyright: ignore[reportUnknownMemberType]


def _stored_claim(dynamodb: Any, name: str, /) -> dict[str, Any] | None:
    response = dynamodb.get_item(
        TableName=TABLE_NAME,
        Key={
            PARTITION_KEY_ATTRIBUTE: {"S": SqsTaskQueue().name_partition_key(handled_by=SERVICE, task=TASK, name=name)},
            SORT_KEY_ATTRIBUTE: {"S": ROOT_SORT_KEY},
        },
        ConsistentRead=True,
    )
    return response.get("Item")


class TestStoredExpiry:
    def test_an_aware_expiry_is_stored_as_whole_epoch_seconds(self) -> None:
        expires_at = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)

        assert to_item({"ttl": expires_at}) == {"ttl": {"N": str(int(expires_at.timestamp()))}}

    def test_a_fractional_expiry_is_rounded_up_so_it_never_expires_early(self) -> None:
        expires_at = datetime(2026, 12, 9, 12, 0, 0, 500000, tzinfo=UTC)

        assert to_item({"ttl": expires_at}) == {"ttl": {"N": str(int(expires_at.timestamp()) + 1)}}

    def test_epoch_seconds_read_back_as_an_aware_instant(self) -> None:
        expires_at = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)

        assert from_item(to_item({"ttl": expires_at})) == {"ttl": expires_at}

    def test_a_legacy_iso_expiry_still_reads_back_as_an_aware_instant(self) -> None:
        expires_at = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)

        assert from_item({"ttl": {"S": expires_at.isoformat()}}) == {"ttl": expires_at}

    def test_only_the_expiry_field_is_converted(self) -> None:
        moment = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)

        assert to_item({"created_at": moment}) == {"created_at": {"S": moment.isoformat()}}

    async def test_a_document_written_before_the_fix_reads_back_through_the_store(self, dynamodb: Any) -> None:
        store = DynamoDbDocumentStore(
            collection="expiring", model=ExpiringEntity, partition_key_type=MockPartitionKey, service=a_service()
        )
        expires_at = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
        entity_id = MainId()
        document_id = store.to_document_id(entity_id)
        dynamodb.put_item(
            TableName=TABLE_NAME,
            Item={
                PARTITION_KEY_ATTRIBUTE: {
                    "S": partition_key(collection_id=store.collection_id, document_id=document_id)
                },
                SORT_KEY_ATTRIBUTE: {"S": ROOT_SORT_KEY},
                COLLECTION_ATTRIBUTE: {"S": store.collection_id},
                DOCUMENT_ID_ATTRIBUTE: {"S": document_id},
                VERSION_ATTRIBUTE: {"N": "1"},
                "id": {"S": str(entity_id)},
                "ttl": {"S": expires_at.isoformat()},
            },
        )

        assert (await store.get(document_id=document_id)).ttl == expires_at
        assert await store.query_fields(fields=["ttl"]) == [{"ttl": expires_at}]


class TestTaskNameClaims:
    async def test_a_claim_expires_a_window_after_the_scheduled_time(self, dynamodb: Any) -> None:
        scheduled_time = datetime.now(UTC).replace(microsecond=0) + timedelta(hours=3)

        await SqsTaskQueue().add_task(
            handled_by=SERVICE, task=TASK, body={}, scheduled_time=scheduled_time, name="cmd_1"
        )

        claim = _stored_claim(dynamodb, "cmd_1")
        assert claim is not None
        assert claim["ttl"] == {"N": str(int((scheduled_time + TASK_NAME_WINDOW).timestamp()))}

    async def test_a_claim_past_its_expiry_no_longer_holds_the_name(
        self, dynamodb: Any, read_recorded_tasks: Any
    ) -> None:
        dynamodb.put_item(
            TableName=TABLE_NAME,
            Item={
                PARTITION_KEY_ATTRIBUTE: {
                    "S": SqsTaskQueue().name_partition_key(handled_by=SERVICE, task=TASK, name="cmd_1")
                },
                SORT_KEY_ATTRIBUTE: {"S": ROOT_SORT_KEY},
                "ttl": {"N": str(int((datetime.now(UTC) - timedelta(minutes=1)).timestamp()))},
            },
        )

        await SqsTaskQueue().add_task(handled_by=SERVICE, task=TASK, body={}, name="cmd_1")

        assert [task.name for task in read_recorded_tasks()] == ["cmd_1"]

    async def test_a_send_that_fails_leaves_the_name_for_the_next_call_to_deliver(
        self, moto_endpoint: str, monkeypatch: pytest.MonkeyPatch, read_recorded_tasks: Any
    ) -> None:
        with monkeypatch.context() as failing:
            failing.setenv(
                "SQS_EXECUTOR_QUEUES_JSON", json.dumps({f"{SERVICE}:{TASK}": f"{moto_endpoint}/{ACCOUNT_ID}/missing"})
            )
            with pytest.raises(ClientError):
                await SqsTaskQueue().add_task(handled_by=SERVICE, task=TASK, body={}, name="cmd_1")

        await SqsTaskQueue().add_task(handled_by=SERVICE, task=TASK, body={}, name="cmd_1")

        assert [task.name for task in read_recorded_tasks()] == ["cmd_1"]

    async def test_a_claim_left_unsent_by_a_crash_is_delivered_by_the_next_call(
        self, dynamodb: Any, read_recorded_tasks: Any
    ) -> None:
        _put_claim(dynamodb, "cmd_1", sent={"BOOL": False})

        await SqsTaskQueue().add_task(handled_by=SERVICE, task=TASK, body={}, name="cmd_1")

        assert [task.name for task in read_recorded_tasks()] == ["cmd_1"]
        claim = _stored_claim(dynamodb, "cmd_1")
        assert claim is not None
        assert claim[TASK_NAME_SENT_ATTRIBUTE] == {"BOOL": True}

    async def test_a_name_already_sent_is_dropped(self, dynamodb: Any, read_recorded_tasks: Any) -> None:
        await SqsTaskQueue().add_task(handled_by=SERVICE, task=TASK, body={}, name="cmd_1")
        await SqsTaskQueue().add_task(handled_by=SERVICE, task=TASK, body={}, name="cmd_1")

        assert [task.name for task in read_recorded_tasks()] == ["cmd_1"]
        claim = _stored_claim(dynamodb, "cmd_1")
        assert claim is not None
        assert claim[TASK_NAME_SENT_ATTRIBUTE] == {"BOOL": True}

    async def test_a_claim_from_before_the_sent_marker_still_holds_the_name(
        self, dynamodb: Any, read_recorded_tasks: Any
    ) -> None:
        _put_claim(dynamodb, "cmd_1", sent=None)

        await SqsTaskQueue().add_task(handled_by=SERVICE, task=TASK, body={}, name="cmd_1")

        assert read_recorded_tasks() == []

    async def test_a_claim_the_table_refuses_is_an_infrastructure_error(
        self,
        provider_under_test: Any,  # noqa: ARG002
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("DYNAMODB_TABLE_NAME", "missing")

        with pytest.raises(InfrastructureError) as exc_info:
            await SqsTaskQueue().add_task(handled_by=SERVICE, task=TASK, body={}, name="cmd_1")

        assert exc_info.value.error_type == InfrastructureErrorType.CLOUD_ERROR


def _put_claim(dynamodb: Any, name: str, /, *, sent: dict[str, bool] | None) -> None:
    item: dict[str, Any] = {
        PARTITION_KEY_ATTRIBUTE: {"S": SqsTaskQueue().name_partition_key(handled_by=SERVICE, task=TASK, name=name)},
        SORT_KEY_ATTRIBUTE: {"S": ROOT_SORT_KEY},
        "ttl": {"N": str(int((datetime.now(UTC) + TASK_NAME_WINDOW).timestamp()))},
    }
    if sent is not None:
        item[TASK_NAME_SENT_ATTRIBUTE] = sent
    dynamodb.put_item(TableName=TABLE_NAME, Item=item)
