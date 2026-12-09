from collections.abc import Generator
from typing import Any

import boto3
import pytest
from aws_under_test import TABLE_NAME
from conftest import REGION

from control_plane.application.errors import ApplicationError, ApplicationErrorType
from control_plane.application.ports.documents import ArrayUnion, DocumentID
from control_plane.application.ports.provider import ICloudProvider
from control_plane.domain.value_objects.common import Service
from control_plane_provider_aws.dynamodb import DynamoDbDocumentStore
from control_plane_provider_aws.transactions import (
    COLLECTION_ATTRIBUTE,
    DOCUMENT_ID_ATTRIBUTE,
    PARTITION_KEY_ATTRIBUTE,
    ROOT_SORT_KEY,
    SORT_KEY_ATTRIBUTE,
    VERSION_ATTRIBUTE,
    partition_key,
)
from tests.infrastructure.persistence.mocks import MainId, MockPartitionKey, SimpleEntity

type SimpleDynamoDbStore = DynamoDbDocumentStore[SimpleEntity, MockPartitionKey]


@pytest.fixture
def dynamodb(provider_under_test: Any, moto_endpoint: str) -> Generator[Any]:  # noqa: ARG001
    yield boto3.client("dynamodb", endpoint_url=moto_endpoint, region_name=REGION)  # pyright: ignore[reportUnknownMemberType]


@pytest.fixture
def store() -> SimpleDynamoDbStore:
    return DynamoDbDocumentStore(
        collection="versioned", model=SimpleEntity, partition_key_type=MockPartitionKey, service=Service.NOTES
    )


def _key(store: SimpleDynamoDbStore, document_id: DocumentID, /) -> dict[str, Any]:
    return {
        PARTITION_KEY_ATTRIBUTE: {"S": partition_key(collection_id=store.collection_id, document_id=document_id)},
        SORT_KEY_ATTRIBUTE: {"S": ROOT_SORT_KEY},
    }


def _write_item_from_before_tokens(
    dynamodb: Any, store: SimpleDynamoDbStore, /, *, version: dict[str, str] | None, extra: dict[str, Any] | None = None
) -> tuple[DocumentID, MainId]:
    entity_id = MainId()
    document_id = store.to_document_id(entity_id)
    item: dict[str, Any] = {
        **_key(store, document_id),
        COLLECTION_ATTRIBUTE: {"S": store.collection_id},
        DOCUMENT_ID_ATTRIBUTE: {"S": document_id},
        "id": {"S": str(entity_id)},
        "name": {"S": "original"},
        **(extra or {}),
    }
    if version is not None:
        item[VERSION_ATTRIBUTE] = version
    dynamodb.put_item(TableName=TABLE_NAME, Item=item)
    return (document_id, entity_id)


def _stored(dynamodb: Any, store: SimpleDynamoDbStore, document_id: DocumentID, /) -> dict[str, Any]:
    return dynamodb.get_item(TableName=TABLE_NAME, Key=_key(store, document_id), ConsistentRead=True)["Item"]


class TestTokens:
    async def test_every_write_stores_a_token_no_earlier_write_had(
        self, dynamodb: Any, store: SimpleDynamoDbStore
    ) -> None:
        entity = SimpleEntity(id=MainId(), name="first")
        document_id = store.to_document_id(entity.id)
        seen: list[dict[str, str]] = []

        await store.set(document_id=document_id, document_data=entity)
        seen.append(_stored(dynamodb, store, document_id)[VERSION_ATTRIBUTE])
        await store.field_set(document_id=document_id, field="name", value="second")
        seen.append(_stored(dynamodb, store, document_id)[VERSION_ATTRIBUTE])
        await store.delete(document_id=document_id)
        await store.create(document_id=document_id, document_data=entity)
        seen.append(_stored(dynamodb, store, document_id)[VERSION_ATTRIBUTE])

        assert len({str(token) for token in seen}) == 3


@pytest.mark.parametrize("version", [{"N": "3"}, None], ids=["numeric", "missing"])
class TestItemsWrittenBeforeTokens:
    async def test_a_read_then_write_commits_and_leaves_a_token(
        self, dynamodb: Any, store: SimpleDynamoDbStore, provider: ICloudProvider, version: dict[str, str] | None
    ) -> None:
        document_id, _ = _write_item_from_before_tokens(dynamodb, store, version=version)

        async with provider.unit_of_work():
            uow = provider.current_transaction()
            read = await store.get(document_id=document_id, uow=uow)
            read.name = "mine"
            await store.set(document_id=document_id, document_data=read, uow=uow)

        stored = _stored(dynamodb, store, document_id)
        assert stored["name"] == {"S": "mine"}
        assert "S" in stored[VERSION_ATTRIBUTE]

    async def test_a_write_elsewhere_after_the_read_aborts_the_commit(
        self, dynamodb: Any, store: SimpleDynamoDbStore, provider: ICloudProvider, version: dict[str, str] | None
    ) -> None:
        document_id, _ = _write_item_from_before_tokens(dynamodb, store, version=version)

        with pytest.raises(ApplicationError) as exc_info:
            async with provider.unit_of_work():
                uow = provider.current_transaction()
                read = await store.get(document_id=document_id, uow=uow)
                await store.field_set(document_id=document_id, field="name", value="elsewhere")
                read.name = "mine"
                await store.set(document_id=document_id, document_data=read, uow=uow)

        assert exc_info.value.error_type == ApplicationErrorType.TRANSACTION_CONFLICT
        assert (await store.get(document_id=document_id)).name == "elsewhere"

    async def test_a_delete_and_create_elsewhere_after_the_read_aborts_the_commit(
        self, dynamodb: Any, store: SimpleDynamoDbStore, provider: ICloudProvider, version: dict[str, str] | None
    ) -> None:
        document_id, entity_id = _write_item_from_before_tokens(dynamodb, store, version=version)

        with pytest.raises(ApplicationError) as exc_info:
            async with provider.unit_of_work():
                uow = provider.current_transaction()
                read = await store.get(document_id=document_id, uow=uow)
                await store.delete(document_id=document_id)
                await store.create(document_id=document_id, document_data=SimpleEntity(id=entity_id, name="again"))
                read.name = "mine"
                await store.set(document_id=document_id, document_data=read, uow=uow)

        assert exc_info.value.error_type == ApplicationErrorType.TRANSACTION_CONFLICT
        assert (await store.get(document_id=document_id)).name == "again"

    async def test_an_array_mutation_applies(
        self, dynamodb: Any, store: SimpleDynamoDbStore, version: dict[str, str] | None
    ) -> None:
        document_id, _ = _write_item_from_before_tokens(
            dynamodb, store, version=version, extra={"tags": {"L": [{"S": "a"}]}}
        )

        await store.mutate_fields(document_id=document_id, field_updates={"tags": ArrayUnion(["b"])})

        assert _stored(dynamodb, store, document_id)["tags"] == {"L": [{"S": "a"}, {"S": "b"}]}
