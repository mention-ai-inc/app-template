import asyncio
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from azure.cosmos.aio import ContainerProxy
from azure_conformance import cosmos_entry, install
from pytest_mock import MockerFixture

from control_plane.application.errors import ApplicationError, ApplicationErrorType
from control_plane.application.ports.documents import (
    EXPIRY_FIELD,
    ArrayUnion,
    DocumentID,
    FieldUpdate,
    Increment,
)
from control_plane.application.ports.provider import ICloudProvider
from control_plane.infrastructure.errors import InfrastructureError, InfrastructureErrorType
from control_plane_provider_azure.transactions import MAX_PATCH_OPERATIONS
from tests.application.ports.conformance.providers import ProviderUnderTest
from tests.application.ports.conformance.stores import ExpiringStore, SimpleStore
from tests.infrastructure.persistence.mocks import ExpiringEntity, MainId, SimpleEntity

CONCURRENT_WRITERS = 20

FIELD_COUNTS = (MAX_PATCH_OPERATIONS - 1, MAX_PATCH_OPERATIONS, MAX_PATCH_OPERATIONS + 3)


@pytest.fixture
def provider_under_test() -> Generator[ProviderUnderTest]:
    yield from install(cosmos_entry())


@pytest.fixture
def sent_patches(mocker: MockerFixture) -> list[list[dict[str, Any]]]:
    sent: list[list[dict[str, Any]]] = []
    patch_item = ContainerProxy.patch_item
    execute_item_batch = ContainerProxy.execute_item_batch

    async def recording_patch_item(self: ContainerProxy, *args: Any, **kwargs: Any) -> Any:
        sent.append(list(kwargs["patch_operations"]))
        return await patch_item(self, *args, **kwargs)

    async def recording_batch(self: ContainerProxy, *args: Any, **kwargs: Any) -> Any:
        sent.extend(list(operation[1][1]) for operation in kwargs["batch_operations"] if operation[0] == "patch")
        return await execute_item_batch(self, *args, **kwargs)

    mocker.patch.object(ContainerProxy, "patch_item", recording_patch_item)
    mocker.patch.object(ContainerProxy, "execute_item_batch", recording_batch)
    return sent


def _expires_at() -> datetime:
    return (datetime.now(UTC) + timedelta(days=1)).replace(microsecond=0)


def _fields(count: int, /) -> dict[str, FieldUpdate]:
    return {f"field_{position}": position for position in range(count)}


async def _seed(store: ExpiringStore, /, *, expires_at: datetime) -> DocumentID:
    entity = ExpiringEntity(id=MainId(), ttl=expires_at)
    document_id = store.to_document_id(entity.id)
    await store.set(document_id=document_id, document_data=entity)
    return document_id


async def _stored(store: ExpiringStore, document_id: DocumentID, /, *, fields: list[str]) -> dict[str, Any]:
    records = await store.query_fields(fields=["id", EXPIRY_FIELD, *fields])
    return next(record for record in records if record["id"] == str(document_id))


class TestMutateFields:
    @pytest.mark.parametrize("count", FIELD_COUNTS)
    async def test_every_field_lands_and_the_expiry_holds_whatever_the_field_count(
        self, expiring_store: ExpiringStore, sent_patches: list[list[dict[str, Any]]], count: int
    ) -> None:
        expires_at = _expires_at()
        document_id = await _seed(expiring_store, expires_at=expires_at)

        await expiring_store.mutate_fields(document_id=document_id, field_updates=_fields(count))

        stored = await _stored(expiring_store, document_id, fields=list(_fields(count)))
        assert {field: stored[field] for field in _fields(count)} == _fields(count)
        assert stored[EXPIRY_FIELD] == expires_at
        assert all(len(patch) <= MAX_PATCH_OPERATIONS for patch in sent_patches)

    async def test_a_patch_that_leaves_the_expiry_alone_spends_one_operation_on_it(
        self, expiring_store: ExpiringStore, sent_patches: list[list[dict[str, Any]]]
    ) -> None:
        document_id = await _seed(expiring_store, expires_at=_expires_at())

        await expiring_store.field_set(document_id=document_id, field="name", value="renamed")

        assert [operation["path"] for operation in sent_patches[0]] == ["/name", f"/{EXPIRY_FIELD}"]

    async def test_a_document_deleted_after_it_was_read_is_not_found(
        self, expiring_store: ExpiringStore, mocker: MockerFixture
    ) -> None:
        document_id = await _seed(expiring_store, expires_at=_expires_at())
        patch_item = ContainerProxy.patch_item

        async def deleting_first(self: ContainerProxy, *args: Any, **kwargs: Any) -> Any:
            await self.delete_item(item=kwargs["item"], partition_key=kwargs["partition_key"])
            return await patch_item(self, *args, **kwargs)

        mocker.patch.object(ContainerProxy, "patch_item", deleting_first)

        with pytest.raises(ApplicationError) as exc_info:
            await expiring_store.field_set(document_id=document_id, field="name", value="renamed")

        assert exc_info.value.error_type == ApplicationErrorType.RESOURCE_NOT_FOUND

    async def test_a_patch_cosmos_rejects_is_an_infrastructure_error(self, expiring_store: ExpiringStore) -> None:
        document_id = await _seed(expiring_store, expires_at=_expires_at())

        with pytest.raises(InfrastructureError) as exc_info:
            await expiring_store.field_set(document_id=document_id, field="absent/child", value="x")

        assert exc_info.value.error_type == InfrastructureErrorType.CLOUD_ERROR


class TestUpdateFields:
    @pytest.mark.parametrize("count", FIELD_COUNTS)
    async def test_every_field_lands_with_the_block_whatever_the_field_count(
        self,
        provider: ICloudProvider,
        expiring_store: ExpiringStore,
        sent_patches: list[list[dict[str, Any]]],
        count: int,
    ) -> None:
        expires_at = _expires_at()
        document_id = await _seed(expiring_store, expires_at=expires_at)

        async with provider.unit_of_work():
            await expiring_store.update_fields(
                document_id=document_id, field_updates=_fields(count), uow=provider.current_transaction()
            )

        stored = await _stored(expiring_store, document_id, fields=list(_fields(count)))
        assert {field: stored[field] for field in _fields(count)} == _fields(count)
        assert stored[EXPIRY_FIELD] == expires_at
        assert all(len(patch) <= MAX_PATCH_OPERATIONS for patch in sent_patches)

    async def test_updating_the_expiry_itself_moves_it(
        self, provider: ICloudProvider, expiring_store: ExpiringStore
    ) -> None:
        document_id = await _seed(expiring_store, expires_at=_expires_at())
        moved = _expires_at() + timedelta(days=1)

        async with provider.unit_of_work():
            await expiring_store.update_fields(
                document_id=document_id,
                field_updates={EXPIRY_FIELD: moved, "counter": Increment(1)},
                uow=provider.current_transaction(),
            )

        assert (await expiring_store.get(document_id=document_id)).ttl == moved


async def _seed_simple(store: SimpleStore, /) -> DocumentID:
    entity = SimpleEntity(id=MainId(), name="seeded")
    document_id = store.to_document_id(entity.id)
    await store.set(document_id=document_id, document_data=entity)
    return document_id


async def _simple_fields(store: SimpleStore, document_id: DocumentID, /, *, fields: list[str]) -> dict[str, Any]:
    records = await store.query_fields(fields=["id", *fields])
    return next(record for record in records if record["id"] == str(document_id))


class TestUpdatesInOneBlockCompose:
    async def test_two_updates_of_different_fields_both_land(
        self, provider: ICloudProvider, simple_store: SimpleStore
    ) -> None:
        document_id = await _seed_simple(simple_store)

        async with provider.unit_of_work():
            uow = provider.current_transaction()
            await simple_store.update_fields(document_id=document_id, field_updates={"name": "renamed"}, uow=uow)
            await simple_store.update_fields(document_id=document_id, field_updates={"counter": 1}, uow=uow)

        assert await _simple_fields(simple_store, document_id, fields=["name", "counter"]) == {
            "id": str(document_id),
            "name": "renamed",
            "counter": 1,
        }

    async def test_the_later_update_of_a_field_wins(self, provider: ICloudProvider, simple_store: SimpleStore) -> None:
        document_id = await _seed_simple(simple_store)

        async with provider.unit_of_work():
            uow = provider.current_transaction()
            await simple_store.update_fields(document_id=document_id, field_updates={"name": "first"}, uow=uow)
            await simple_store.update_fields(document_id=document_id, field_updates={"name": "second"}, uow=uow)

        assert (await simple_store.get(document_id=document_id)).name == "second"

    async def test_increments_and_array_unions_accumulate(
        self, provider: ICloudProvider, simple_store: SimpleStore
    ) -> None:
        document_id = await _seed_simple(simple_store)

        async with provider.unit_of_work():
            uow = provider.current_transaction()
            for value in ("x", "y"):
                await simple_store.update_fields(
                    document_id=document_id,
                    field_updates={"counter": Increment(2), "tags": ArrayUnion([value])},
                    uow=uow,
                )

        stored = await _simple_fields(simple_store, document_id, fields=["counter", "tags"])
        assert (stored["counter"], stored["tags"]) == (4, ["x", "y"])

    async def test_an_update_after_a_set_in_the_same_block_keeps_the_set(
        self, provider: ICloudProvider, simple_store: SimpleStore
    ) -> None:
        entity = SimpleEntity(id=MainId(), name="written")
        document_id = simple_store.to_document_id(entity.id)

        async with provider.unit_of_work():
            uow = provider.current_transaction()
            await simple_store.set(document_id=document_id, document_data=entity, uow=uow)
            await simple_store.update_fields(document_id=document_id, field_updates={"counter": Increment(1)}, uow=uow)

        assert await _simple_fields(simple_store, document_id, fields=["name", "counter"]) == {
            "id": str(document_id),
            "name": "written",
            "counter": 1,
        }


class TestConcurrentIncrements:
    async def test_concurrent_mutations_lose_no_increment(self, simple_store: SimpleStore) -> None:
        document_id = await _seed_simple(simple_store)

        await asyncio.gather(
            *[
                simple_store.mutate_fields(document_id=document_id, field_updates={"counter": Increment(1)})
                for _ in range(CONCURRENT_WRITERS)
            ]
        )

        assert (await _simple_fields(simple_store, document_id, fields=["counter"]))["counter"] == CONCURRENT_WRITERS

    async def test_concurrent_blocks_lose_no_increment(
        self, provider: ICloudProvider, simple_store: SimpleStore
    ) -> None:
        document_id = await _seed_simple(simple_store)

        async def increment() -> None:
            async with provider.unit_of_work():
                await simple_store.update_fields(
                    document_id=document_id,
                    field_updates={"counter": Increment(1)},
                    uow=provider.current_transaction(),
                )

        await asyncio.gather(*[increment() for _ in range(CONCURRENT_WRITERS)])

        assert (await _simple_fields(simple_store, document_id, fields=["counter"]))["counter"] == CONCURRENT_WRITERS
