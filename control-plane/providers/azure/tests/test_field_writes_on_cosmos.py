import asyncio
import functools
import math
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import pytest
from azure.cosmos.aio import ContainerProxy
from azure_conformance import cosmos_entry, install
from pytest_mock import MockerFixture

from control_plane._testutils.concurrency import race, transaction_conflicts
from control_plane.application.errors import ApplicationError, ApplicationErrorType
from control_plane.application.ports.documents import (
    EXPIRY_FIELD,
    ArrayRemove,
    ArrayUnion,
    DocumentID,
    FieldUpdate,
    Increment,
)
from control_plane.application.ports.provider import ICloudProvider
from control_plane.infrastructure.errors import InfrastructureError, InfrastructureErrorType
from control_plane_provider_azure.clients import AzureClients
from control_plane_provider_azure.documents import ARRAY_UPDATE_ATTEMPTS, CosmosDocumentStore
from control_plane_provider_azure.transactions import MAX_PATCH_OPERATIONS
from tests.application.ports.conformance.providers import ProviderUnderTest
from tests.application.ports.conformance.stores import ExpiringStore, SimpleStore
from tests.infrastructure.persistence.mocks import ExpiringEntity, MainId, MockPartitionKey, SimpleEntity

CONCURRENT_WRITERS = 20
CONCURRENT_ARRAY_WRITERS = 10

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


async def _stored_seconds_to_live(store: ExpiringStore, document_id: DocumentID, /) -> int:
    container = AzureClients.container(cast(CosmosDocumentStore[Any, Any], store).container_name)
    items = [
        item
        async for item in container.query_items(
            query="SELECT c.ttl FROM c WHERE c.documentType = @type AND c.documentId = @id",
            parameters=[{"name": "@type", "value": store.collection_id}, {"name": "@id", "value": document_id}],
        )
    ]
    return items[0][EXPIRY_FIELD]


def _seconds_until(instant: datetime, /) -> int:
    return math.ceil((instant - datetime.now(UTC)).total_seconds())


class TestAPatchKeepsAnExpiryMovedUnderIt:
    async def test_a_mutation_that_read_the_old_expiry_does_not_restore_its_seconds_to_live(
        self, expiring_store: ExpiringStore, mocker: MockerFixture
    ) -> None:
        document_id = await _seed(expiring_store, expires_at=_expires_at())
        extended = _expires_at() + timedelta(days=30)
        patch_item = ContainerProxy.patch_item
        moved: list[bool] = []

        async def moved_first(self: ContainerProxy, *args: Any, **kwargs: Any) -> Any:
            if not moved:
                moved.append(True)
                await expiring_store.mutate_fields(document_id=document_id, field_updates={EXPIRY_FIELD: extended})
            return await patch_item(self, *args, **kwargs)

        mocker.patch.object(ContainerProxy, "patch_item", moved_first)

        await expiring_store.field_set(document_id=document_id, field="name", value="renamed")

        assert (await expiring_store.get(document_id=document_id)).ttl == extended
        assert abs(await _stored_seconds_to_live(expiring_store, document_id) - _seconds_until(extended)) <= 5

    async def test_a_block_that_read_the_old_expiry_conflicts_rather_than_restore_its_seconds_to_live(
        self, provider: ICloudProvider, expiring_store: ExpiringStore
    ) -> None:
        document_id = await _seed(expiring_store, expires_at=_expires_at())
        extended = _expires_at() + timedelta(days=30)

        with pytest.raises(ApplicationError) as exc_info:
            async with provider.unit_of_work():
                await expiring_store.update_fields(
                    document_id=document_id, field_updates={"name": "renamed"}, uow=provider.current_transaction()
                )
                await expiring_store.mutate_fields(document_id=document_id, field_updates={EXPIRY_FIELD: extended})

        assert exc_info.value.error_type == ApplicationErrorType.TRANSACTION_CONFLICT
        assert abs(await _stored_seconds_to_live(expiring_store, document_id) - _seconds_until(extended)) <= 5

    async def test_an_increment_of_a_document_without_an_expiry_stays_unconditional(
        self, simple_store: SimpleStore, mocker: MockerFixture
    ) -> None:
        document_id = await _seed_simple(simple_store)
        patch_item = mocker.spy(ContainerProxy, "patch_item")

        await simple_store.mutate_fields(document_id=document_id, field_updates={"counter": Increment(1)})

        assert patch_item.call_args.kwargs["etag"] is None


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


class TestUpdateAfterDeleteInOneBlock:
    @pytest.mark.parametrize("partitioned", [False, True])
    async def test_updating_a_document_the_block_deleted_is_not_found_and_the_block_writes_nothing(
        self, provider: ICloudProvider, simple_store: SimpleStore, partitioned: bool
    ) -> None:
        with simple_store.connect_to_partition(MockPartitionKey()) as partitioned_store:
            store = partitioned_store if partitioned else simple_store
            document_id = await _seed_simple(store)

            with pytest.raises(ApplicationError) as exc_info:
                async with provider.unit_of_work():
                    uow = provider.current_transaction()
                    await store.delete(document_id=document_id, uow=uow)
                    await store.update_fields(document_id=document_id, field_updates={"name": "renamed"}, uow=uow)

            assert exc_info.value.error_type == ApplicationErrorType.RESOURCE_NOT_FOUND
            assert (await store.get(document_id=document_id)).name == "seeded"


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


def _tags(count: int, /) -> list[str]:
    return [f"tag_{position}" for position in range(count)]


class TestConcurrentArrayUpdates:
    async def test_concurrent_mutations_lose_no_array_union(self, simple_store: SimpleStore) -> None:
        document_id = await _seed_simple(simple_store)

        async def union(tag: str, barrier: asyncio.Barrier) -> None:
            await barrier.wait()
            await simple_store.mutate_fields(document_id=document_id, field_updates={"tags": ArrayUnion([tag])})

        outcomes = await race(*[functools.partial(union, tag) for tag in _tags(CONCURRENT_ARRAY_WRITERS)])

        assert outcomes == [None] * CONCURRENT_ARRAY_WRITERS
        stored = await _simple_fields(simple_store, document_id, fields=["tags"])
        assert sorted(stored["tags"]) == sorted(_tags(CONCURRENT_ARRAY_WRITERS))

    async def test_concurrent_mutations_lose_no_array_remove(self, simple_store: SimpleStore) -> None:
        document_id = await _seed_simple(simple_store)
        await simple_store.mutate_fields(
            document_id=document_id, field_updates={"tags": ArrayUnion([*_tags(CONCURRENT_ARRAY_WRITERS), "kept"])}
        )

        async def remove(tag: str, barrier: asyncio.Barrier) -> None:
            await barrier.wait()
            await simple_store.mutate_fields(document_id=document_id, field_updates={"tags": ArrayRemove([tag])})

        outcomes = await race(*[functools.partial(remove, tag) for tag in _tags(CONCURRENT_ARRAY_WRITERS)])

        assert outcomes == [None] * CONCURRENT_ARRAY_WRITERS
        assert (await _simple_fields(simple_store, document_id, fields=["tags"]))["tags"] == ["kept"]

    async def test_an_array_update_that_loses_every_attempt_is_a_transaction_conflict(
        self, simple_store: SimpleStore, mocker: MockerFixture
    ) -> None:
        document_id = await _seed_simple(simple_store)
        patch_item = ContainerProxy.patch_item
        attempts: list[str] = []

        async def overtaken(self: ContainerProxy, *args: Any, **kwargs: Any) -> Any:
            attempts.append(kwargs["etag"])
            await patch_item(
                self,
                item=kwargs["item"],
                partition_key=kwargs["partition_key"],
                patch_operations=[{"op": "set", "path": "/name", "value": f"overtaken {len(attempts)}"}],
            )
            return await patch_item(self, *args, **kwargs)

        mocker.patch.object(ContainerProxy, "patch_item", overtaken)

        with pytest.raises(ApplicationError) as exc_info:
            await simple_store.mutate_fields(document_id=document_id, field_updates={"tags": ArrayUnion(["x"])})

        assert exc_info.value.error_type == ApplicationErrorType.TRANSACTION_CONFLICT
        assert len(attempts) == ARRAY_UPDATE_ATTEMPTS
        assert "tags" not in await _simple_fields(simple_store, document_id, fields=["tags"])

    async def test_a_split_array_update_that_loses_every_attempt_is_a_transaction_conflict(
        self, simple_store: SimpleStore, mocker: MockerFixture
    ) -> None:
        document_id = await _seed_simple(simple_store)
        execute_item_batch = ContainerProxy.execute_item_batch
        attempts: list[object] = []

        async def overtaken(self: ContainerProxy, *args: Any, **kwargs: Any) -> Any:
            attempts.append(kwargs["batch_operations"][0][2]["if_match_etag"])
            cosmos_id = kwargs["batch_operations"][0][1][0]
            await self.patch_item(
                item=cosmos_id,
                partition_key=kwargs["partition_key"],
                patch_operations=[{"op": "set", "path": "/name", "value": f"overtaken {len(attempts)}"}],
            )
            return await execute_item_batch(self, *args, **kwargs)

        mocker.patch.object(ContainerProxy, "execute_item_batch", overtaken)

        with pytest.raises(ApplicationError) as exc_info:
            await simple_store.mutate_fields(
                document_id=document_id,
                field_updates={**_fields(MAX_PATCH_OPERATIONS), "tags": ArrayUnion(["x"])},
            )

        assert exc_info.value.error_type == ApplicationErrorType.TRANSACTION_CONFLICT
        assert len(attempts) == ARRAY_UPDATE_ATTEMPTS
        assert "tags" not in await _simple_fields(simple_store, document_id, fields=["tags"])

    async def test_concurrent_blocks_commit_no_array_union_over_another(
        self, provider: ICloudProvider, simple_store: SimpleStore
    ) -> None:
        document_id = await _seed_simple(simple_store)

        async def union(tag: str, barrier: asyncio.Barrier) -> None:
            async with provider.unit_of_work():
                await simple_store.update_fields(
                    document_id=document_id,
                    field_updates={"tags": ArrayUnion([tag])},
                    uow=provider.current_transaction(),
                )
                await barrier.wait()

        tags = _tags(2)
        outcomes = await race(*[functools.partial(union, tag) for tag in tags])

        assert len(transaction_conflicts(outcomes)) == 1
        lost = next(tag for tag, outcome in zip(tags, outcomes, strict=True) if outcome is not None)
        await union(lost, asyncio.Barrier(1))
        assert sorted((await _simple_fields(simple_store, document_id, fields=["tags"]))["tags"]) == tags

    async def test_concurrent_blocks_commit_no_array_remove_over_another(
        self, provider: ICloudProvider, simple_store: SimpleStore
    ) -> None:
        document_id = await _seed_simple(simple_store)
        tags = _tags(2)
        await simple_store.mutate_fields(document_id=document_id, field_updates={"tags": ArrayUnion(tags)})

        async def remove(tag: str, barrier: asyncio.Barrier) -> None:
            async with provider.unit_of_work():
                await simple_store.update_fields(
                    document_id=document_id,
                    field_updates={"tags": ArrayRemove([tag])},
                    uow=provider.current_transaction(),
                )
                await barrier.wait()

        outcomes = await race(*[functools.partial(remove, tag) for tag in tags])

        assert len(transaction_conflicts(outcomes)) == 1
        lost = next(tag for tag, outcome in zip(tags, outcomes, strict=True) if outcome is not None)
        await remove(lost, asyncio.Barrier(1))
        assert (await _simple_fields(simple_store, document_id, fields=["tags"]))["tags"] == []

    async def test_an_array_union_after_an_unconditional_patch_in_one_block_still_conflicts(
        self, provider: ICloudProvider, simple_store: SimpleStore
    ) -> None:
        document_id = await _seed_simple(simple_store)

        with pytest.raises(ApplicationError) as exc_info:
            async with provider.unit_of_work():
                uow = provider.current_transaction()
                await simple_store.update_fields(
                    document_id=document_id, field_updates={"counter": Increment(1)}, uow=uow
                )
                await simple_store.update_fields(
                    document_id=document_id, field_updates={"tags": ArrayUnion(["x"])}, uow=uow
                )
                await simple_store.mutate_fields(document_id=document_id, field_updates={"tags": ArrayUnion(["y"])})

        assert exc_info.value.error_type == ApplicationErrorType.TRANSACTION_CONFLICT
        assert (await _simple_fields(simple_store, document_id, fields=["tags"]))["tags"] == ["y"]
