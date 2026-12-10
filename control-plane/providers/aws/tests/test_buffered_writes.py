from collections.abc import Awaitable, Callable, Generator
from typing import Any

import boto3
import pytest
from aws_under_test import TABLE_NAME
from conftest import REGION

from control_plane._testutils.deployables import a_service
from control_plane.application.errors import ApplicationError, ApplicationErrorType
from control_plane.application.ports.documents import ArrayUnion, DocumentID, Increment
from control_plane_provider_aws.dynamodb import MUTATE_ATTEMPTS, DynamoDbDocumentStore
from control_plane_provider_aws.serialization import from_item
from control_plane_provider_aws.transactions import (
    PARTITION_KEY_ATTRIBUTE,
    ROOT_SORT_KEY,
    SORT_KEY_ATTRIBUTE,
    partition_key,
)
from control_plane_provider_aws.unit_of_work import aws_unit_of_work, get_current_aws_transaction
from tests.infrastructure.persistence.mocks import MainId, MockPartitionKey, SimpleEntity

type SimpleDynamoDbStore = DynamoDbDocumentStore[SimpleEntity, MockPartitionKey]


@pytest.fixture
def dynamodb(provider_under_test: Any, moto_endpoint: str) -> Generator[Any]:  # noqa: ARG001
    yield boto3.client("dynamodb", endpoint_url=moto_endpoint, region_name=REGION)  # pyright: ignore[reportUnknownMemberType]


@pytest.fixture
def store() -> SimpleDynamoDbStore:
    return DynamoDbDocumentStore(
        collection="composed", model=SimpleEntity, partition_key_type=MockPartitionKey, service=a_service()
    )


def _stored(dynamodb: Any, store: SimpleDynamoDbStore, document_id: DocumentID, /) -> dict[str, Any] | None:
    item = dynamodb.get_item(
        TableName=TABLE_NAME,
        Key={
            PARTITION_KEY_ATTRIBUTE: {"S": partition_key(collection_id=store.collection_id, document_id=document_id)},
            SORT_KEY_ATTRIBUTE: {"S": ROOT_SORT_KEY},
        },
        ConsistentRead=True,
    ).get("Item")
    return None if item is None else from_item(item)


async def _stored_entity(store: SimpleDynamoDbStore, /, *, name: str) -> DocumentID:
    entity = SimpleEntity(id=MainId(), name=name)
    document_id = store.to_document_id(entity.id)
    await store.set(document_id=document_id, document_data=entity)
    return document_id


class TestWritesToOneDocumentCompose:
    async def test_increments_add_up_and_a_later_value_wins(self, dynamodb: Any, store: SimpleDynamoDbStore) -> None:
        document_id = await _stored_entity(store, name="before")

        async with aws_unit_of_work():
            uow = get_current_aws_transaction()
            await store.update_fields(
                document_id=document_id, field_updates={"name": "first", "counter": Increment(2)}, uow=uow
            )
            await store.update_fields(
                document_id=document_id, field_updates={"name": "second", "counter": Increment(2)}, uow=uow
            )

        stored = _stored(dynamodb, store, document_id)
        assert stored is not None
        assert (stored["name"], stored["counter"]) == ("second", 4)

    async def test_an_increment_after_a_value_adds_to_it(self, dynamodb: Any, store: SimpleDynamoDbStore) -> None:
        document_id = await _stored_entity(store, name="before")

        async with aws_unit_of_work():
            uow = get_current_aws_transaction()
            await store.update_fields(document_id=document_id, field_updates={"counter": 5}, uow=uow)
            await store.update_fields(document_id=document_id, field_updates={"counter": Increment(1)}, uow=uow)

        stored = _stored(dynamodb, store, document_id)
        assert stored is not None
        assert stored["counter"] == 6

    async def test_array_unions_build_on_each_other(self, dynamodb: Any, store: SimpleDynamoDbStore) -> None:
        document_id = await _stored_entity(store, name="before")

        async with aws_unit_of_work():
            uow = get_current_aws_transaction()
            await store.update_fields(document_id=document_id, field_updates={"tags": ArrayUnion(["a"])}, uow=uow)
            await store.update_fields(document_id=document_id, field_updates={"tags": ArrayUnion(["b"])}, uow=uow)

        stored = _stored(dynamodb, store, document_id)
        assert stored is not None
        assert stored["tags"] == ["a", "b"]

    async def test_an_update_after_a_set_lands_on_what_was_set(self, dynamodb: Any, store: SimpleDynamoDbStore) -> None:
        entity = SimpleEntity(id=MainId(), name="set")
        document_id = store.to_document_id(entity.id)

        async with aws_unit_of_work():
            uow = get_current_aws_transaction()
            await store.set(document_id=document_id, document_data=entity, uow=uow)
            await store.update_fields(document_id=document_id, field_updates={"counter": Increment(3)}, uow=uow)

        assert (await store.get(document_id=document_id)).name == "set"
        stored = _stored(dynamodb, store, document_id)
        assert stored is not None
        assert stored["counter"] == 3

    async def test_a_delete_after_an_update_removes_the_document(
        self, dynamodb: Any, store: SimpleDynamoDbStore
    ) -> None:
        document_id = await _stored_entity(store, name="before")

        async with aws_unit_of_work():
            uow = get_current_aws_transaction()
            await store.update_fields(document_id=document_id, field_updates={"name": "after"}, uow=uow)
            await store.delete(document_id=document_id, uow=uow)

        assert _stored(dynamodb, store, document_id) is None

    async def test_an_update_after_a_delete_is_not_found_and_the_delete_is_not_written(
        self, dynamodb: Any, store: SimpleDynamoDbStore
    ) -> None:
        document_id = await _stored_entity(store, name="before")

        with pytest.raises(ApplicationError) as exc_info:
            async with aws_unit_of_work():
                uow = get_current_aws_transaction()
                await store.delete(document_id=document_id, uow=uow)
                await store.update_fields(document_id=document_id, field_updates={"counter": Increment(1)}, uow=uow)

        assert exc_info.value.error_type == ApplicationErrorType.RESOURCE_NOT_FOUND
        stored = _stored(dynamodb, store, document_id)
        assert stored is not None
        assert stored["name"] == "before"

    async def test_an_update_of_a_document_deleted_before_the_commit_is_not_found(
        self, store: SimpleDynamoDbStore
    ) -> None:
        document_id = await _stored_entity(store, name="before")

        with pytest.raises(ApplicationError) as exc_info:
            async with aws_unit_of_work():
                uow = get_current_aws_transaction()
                await store.update_fields(document_id=document_id, field_updates={"name": "after"}, uow=uow)
                await store.delete(document_id=document_id)

        assert exc_info.value.error_type == ApplicationErrorType.RESOURCE_NOT_FOUND
        assert await store.exists(document_id=document_id) is False

    async def test_an_update_of_a_document_changed_since_it_was_read_is_a_conflict_not_a_miss(
        self, store: SimpleDynamoDbStore
    ) -> None:
        document_id = await _stored_entity(store, name="before")

        with pytest.raises(ApplicationError) as exc_info:
            async with aws_unit_of_work():
                uow = get_current_aws_transaction()
                await store.get(document_id=document_id, uow=uow)
                await store.update_fields(document_id=document_id, field_updates={"name": "mine"}, uow=uow)
                await store.field_set(document_id=document_id, field="name", value="elsewhere")

        assert exc_info.value.error_type == ApplicationErrorType.TRANSACTION_CONFLICT

    async def test_a_deleted_update_target_beside_a_changed_read_is_a_conflict(
        self, store: SimpleDynamoDbStore
    ) -> None:
        read_id = await _stored_entity(store, name="read")
        updated_id = await _stored_entity(store, name="updated")

        with pytest.raises(ApplicationError) as exc_info:
            async with aws_unit_of_work():
                uow = get_current_aws_transaction()
                await store.get(document_id=read_id, uow=uow)
                await store.update_fields(document_id=updated_id, field_updates={"name": "after"}, uow=uow)
                await store.field_set(document_id=read_id, field="name", value="elsewhere")
                await store.delete(document_id=updated_id)

        assert exc_info.value.error_type == ApplicationErrorType.TRANSACTION_CONFLICT

    async def test_composed_writes_still_conflict_with_a_write_since_the_read(self, store: SimpleDynamoDbStore) -> None:
        document_id = await _stored_entity(store, name="before")

        with pytest.raises(ApplicationError) as exc_info:
            async with aws_unit_of_work():
                uow = get_current_aws_transaction()
                await store.get(document_id=document_id, uow=uow)
                await store.field_set(document_id=document_id, field="name", value="elsewhere")
                await store.update_fields(document_id=document_id, field_updates={"name": "first"}, uow=uow)
                await store.update_fields(document_id=document_id, field_updates={"counter": 1}, uow=uow)

        assert exc_info.value.error_type == ApplicationErrorType.TRANSACTION_CONFLICT
        assert (await store.get(document_id=document_id)).name == "elsewhere"


class TestArrayMutationsOutsideAUnitOfWork:
    async def test_a_document_that_changes_after_every_read_gives_up_with_a_transaction_conflict(
        self, monkeypatch: pytest.MonkeyPatch, dynamodb: Any, store: SimpleDynamoDbStore
    ) -> None:
        document_id = await _stored_entity(store, name="before")
        read_root: Callable[[DocumentID], Awaitable[dict[str, Any] | None]] = getattr(
            store, "_DynamoDbDocumentStore__read_root"
        )
        reads: list[DocumentID] = []

        async def read_then_change_elsewhere(read_id: DocumentID, /) -> dict[str, Any] | None:
            committed = await read_root(read_id)
            reads.append(read_id)
            await store.field_set(document_id=read_id, field="name", value=f"elsewhere {len(reads)}")
            return committed

        monkeypatch.setattr(store, "_DynamoDbDocumentStore__read_root", read_then_change_elsewhere)

        with pytest.raises(ApplicationError) as exc_info:
            await store.mutate_fields(document_id=document_id, field_updates={"tags": ArrayUnion(["x"])})

        assert exc_info.value.error_type == ApplicationErrorType.TRANSACTION_CONFLICT
        assert reads == [document_id] * MUTATE_ATTEMPTS
        stored = _stored(dynamodb, store, document_id)
        assert stored is not None
        assert stored["name"] == f"elsewhere {MUTATE_ATTEMPTS}"
        assert "tags" not in stored
