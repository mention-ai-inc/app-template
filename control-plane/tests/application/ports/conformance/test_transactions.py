import asyncio
import inspect
from collections.abc import Awaitable, Callable, Sequence
from functools import partial

import pytest

from control_plane._testutils.concurrency import race
from control_plane.application.errors import ApplicationError, ApplicationErrorType
from control_plane.application.ports.documents import ArrayUnion, DocumentID, Increment, QueryFilter
from control_plane.application.ports.provider import ICloudProvider
from control_plane.infrastructure.errors import InfrastructureError, InfrastructureErrorType
from control_plane.infrastructure.unit_of_work import active_uow, after_commit, unit_of_work
from tests.application.ports.conformance.stores import SimpleStore
from tests.infrastructure.persistence.mocks import MainId, SimpleEntity


async def _store_document(store: SimpleStore, *, name: str) -> DocumentID:
    entity = SimpleEntity(id=MainId(), name=name)
    document_id = store.to_document_id(entity.id)
    await store.set(document_id=document_id, document_data=entity)
    return document_id


class TestUnitOfWorkLifecycle:
    def test_asking_for_a_transaction_outside_a_block_raises(self, provider: ICloudProvider) -> None:
        with pytest.raises(InfrastructureError) as exc_info:
            provider.current_transaction()

        assert exc_info.value.error_type == InfrastructureErrorType.ENVIRONMENT_ERROR

    async def test_the_transaction_is_gone_once_the_block_closes(self, provider: ICloudProvider) -> None:
        async with provider.unit_of_work():
            provider.current_transaction()

        with pytest.raises(InfrastructureError):
            provider.current_transaction()


class TestAtomicity:
    async def test_writes_are_invisible_until_the_block_closes(
        self, provider: ICloudProvider, simple_store: SimpleStore
    ) -> None:
        entity = SimpleEntity(id=MainId(), name="pending")
        document_id = simple_store.to_document_id(entity.id)

        async with provider.unit_of_work():
            await simple_store.set(document_id=document_id, document_data=entity, uow=provider.current_transaction())
            assert await simple_store.exists(document_id=document_id) is False

        assert await simple_store.exists(document_id=document_id) is True

    async def test_every_write_in_a_block_lands_together(
        self, provider: ICloudProvider, simple_store: SimpleStore
    ) -> None:
        first = SimpleEntity(id=MainId(), name="first")
        second = SimpleEntity(id=MainId(), name="second")

        async with provider.unit_of_work():
            uow = provider.current_transaction()
            await simple_store.set(document_id=simple_store.to_document_id(first.id), document_data=first, uow=uow)
            await simple_store.set(document_id=simple_store.to_document_id(second.id), document_data=second, uow=uow)

        assert await simple_store.count() == 2

    async def test_a_failed_block_writes_nothing(self, provider: ICloudProvider, simple_store: SimpleStore) -> None:
        entity = SimpleEntity(id=MainId(), name="doomed")

        with pytest.raises(RuntimeError):
            async with provider.unit_of_work():
                await simple_store.set(
                    document_id=simple_store.to_document_id(entity.id),
                    document_data=entity,
                    uow=provider.current_transaction(),
                )
                raise RuntimeError("use case failed")

        assert await simple_store.count() == 0

    async def test_a_failed_block_discards_a_delete(self, provider: ICloudProvider, simple_store: SimpleStore) -> None:
        document_id = await _store_document(simple_store, name="survivor")

        with pytest.raises(RuntimeError):
            async with provider.unit_of_work():
                await simple_store.delete(document_id=document_id, uow=provider.current_transaction())
                raise RuntimeError("use case failed")

        assert await simple_store.exists(document_id=document_id) is True

    async def test_reading_after_writing_inside_a_block_is_refused(
        self, provider: ICloudProvider, simple_store: SimpleStore
    ) -> None:
        entity = SimpleEntity(id=MainId(), name="written")

        with pytest.raises(InfrastructureError):
            async with provider.unit_of_work():
                uow = provider.current_transaction()
                await simple_store.set(
                    document_id=simple_store.to_document_id(entity.id), document_data=entity, uow=uow
                )
                await simple_store.get(document_id=simple_store.to_document_id(entity.id), uow=uow)


async def _delete_and_create_again(store: SimpleStore, read: SimpleEntity) -> bool:
    document_id = store.to_document_id(read.id)
    await store.delete(document_id=document_id)
    await store.set(document_id=document_id, document_data=SimpleEntity(id=read.id, name="created again"))
    return True


async def _settle(entry: Callable[[], Awaitable[bool]], /) -> object:
    try:
        return await entry()
    except (ApplicationError, InfrastructureError) as error:
        return error


class TestOptimisticConcurrency:
    async def test_a_document_changed_since_it_was_read_aborts_the_commit(
        self, provider: ICloudProvider, simple_store: SimpleStore
    ) -> None:
        document_id = await _store_document(simple_store, name="original")

        with pytest.raises(ApplicationError) as exc_info:
            async with provider.unit_of_work():
                uow = provider.current_transaction()
                read = await simple_store.get(document_id=document_id, uow=uow)
                await simple_store.field_set(document_id=document_id, field="name", value="someone else")
                read.name = "mine"
                await simple_store.set(document_id=document_id, document_data=read, uow=uow)

        assert exc_info.value.error_type == ApplicationErrorType.TRANSACTION_CONFLICT

    async def test_a_document_deleted_and_created_again_since_it_was_read_never_loses_the_creation_to_the_stale_commit(
        self, provider: ICloudProvider, simple_store: SimpleStore
    ) -> None:
        document_id = await _store_document(simple_store, name="original")
        outside: list[object] = []

        async def write_what_was_read_after_the_document_is_created_again() -> bool:
            async with provider.unit_of_work():
                uow = provider.current_transaction()
                read = await simple_store.get(document_id=document_id, uow=uow)
                outside.append(await _settle(partial(_delete_and_create_again, simple_store, read)))
                read.name = "mine"
                await simple_store.set(document_id=document_id, document_data=read, uow=uow)
            return True

        inside = await _settle(write_what_was_read_after_the_document_is_created_again)

        assert len(outside) == 1, inside
        stored = (await simple_store.get(document_id=document_id)).name
        if outside == [True]:
            assert _is_conflict(inside), inside
            assert stored == "created again"
        else:
            assert isinstance(outside[0], (ApplicationError, InfrastructureError)), outside
            assert inside is True, inside
            assert stored == "mine"

    async def test_an_uncontended_read_then_write_commits(
        self, provider: ICloudProvider, simple_store: SimpleStore
    ) -> None:
        document_id = await _store_document(simple_store, name="original")

        async with provider.unit_of_work():
            uow = provider.current_transaction()
            read = await simple_store.get(document_id=document_id, uow=uow)
            read.name = "updated"
            await simple_store.set(document_id=document_id, document_data=read, uow=uow)

        assert (await simple_store.get(document_id=document_id)).name == "updated"


async def _add_a_member_in_a_block(
    provider: ICloudProvider, store: SimpleStore, barrier: asyncio.Barrier, *, document_id: DocumentID, member: str
) -> bool:
    async with provider.unit_of_work():
        await store.update_fields(
            document_id=document_id, field_updates={"tags": ArrayUnion([member])}, uow=provider.current_transaction()
        )
        await barrier.wait()
    return True


class TestUpdateFields:
    def test_update_fields_demands_a_unit_of_work(self, simple_store: SimpleStore) -> None:
        parameter = inspect.signature(simple_store.update_fields).parameters["uow"]

        assert parameter.default is inspect.Parameter.empty

    async def test_update_fields_lands_when_the_block_commits(
        self, provider: ICloudProvider, simple_store: SimpleStore
    ) -> None:
        document_id = await _store_document(simple_store, name="before")

        async with provider.unit_of_work():
            await simple_store.update_fields(
                document_id=document_id, field_updates={"name": "after"}, uow=provider.current_transaction()
            )

        assert (await simple_store.get(document_id=document_id)).name == "after"

    async def test_two_update_fields_on_one_document_in_one_block_compose(
        self, provider: ICloudProvider, simple_store: SimpleStore
    ) -> None:
        document_id = await _store_document(simple_store, name="before")

        async with provider.unit_of_work():
            uow = provider.current_transaction()
            await simple_store.update_fields(
                document_id=document_id, field_updates={"name": "first", "counter": 1}, uow=uow
            )
            await simple_store.update_fields(
                document_id=document_id, field_updates={"name": "second", "tags": ["x"]}, uow=uow
            )

        assert await simple_store.query_fields(fields=["name", "counter", "tags"]) == [
            {"name": "second", "counter": 1, "tags": ["x"]}
        ]

    async def test_update_fields_is_discarded_when_the_block_fails(
        self, provider: ICloudProvider, simple_store: SimpleStore
    ) -> None:
        document_id = await _store_document(simple_store, name="before")

        with pytest.raises(RuntimeError):
            async with provider.unit_of_work():
                await simple_store.update_fields(
                    document_id=document_id, field_updates={"name": "after"}, uow=provider.current_transaction()
                )
                raise RuntimeError("use case failed")

        assert (await simple_store.get(document_id=document_id)).name == "before"

    async def test_update_fields_of_an_absent_document_is_not_found_and_the_block_writes_nothing(
        self, provider: ICloudProvider, simple_store: SimpleStore
    ) -> None:
        bystander = SimpleEntity(id=MainId(), name="bystander")

        with pytest.raises(ApplicationError) as exc_info:
            async with provider.unit_of_work():
                uow = provider.current_transaction()
                await simple_store.set(
                    document_id=simple_store.to_document_id(bystander.id), document_data=bystander, uow=uow
                )
                await simple_store.update_fields(
                    document_id=DocumentID("absent"), field_updates={"name": "after"}, uow=uow
                )

        assert exc_info.value.error_type == ApplicationErrorType.RESOURCE_NOT_FOUND
        assert await simple_store.count() == 0

    async def test_update_fields_after_a_delete_in_the_same_block_is_not_found_and_the_block_writes_nothing(
        self, provider: ICloudProvider, simple_store: SimpleStore
    ) -> None:
        document_id = await _store_document(simple_store, name="before")
        bystander = SimpleEntity(id=MainId(), name="bystander")

        with pytest.raises(ApplicationError) as exc_info:
            async with provider.unit_of_work():
                uow = provider.current_transaction()
                await simple_store.set(
                    document_id=simple_store.to_document_id(bystander.id), document_data=bystander, uow=uow
                )
                await simple_store.delete(document_id=document_id, uow=uow)
                await simple_store.update_fields(document_id=document_id, field_updates={"name": "after"}, uow=uow)

        assert exc_info.value.error_type == ApplicationErrorType.RESOURCE_NOT_FOUND
        assert (await simple_store.get(document_id=document_id)).name == "before"
        assert await simple_store.count() == 1

    async def test_update_fields_after_a_set_in_the_same_block_lands(
        self, provider: ICloudProvider, simple_store: SimpleStore
    ) -> None:
        entity = SimpleEntity(id=MainId(), name="created")
        document_id = simple_store.to_document_id(entity.id)

        async with provider.unit_of_work():
            uow = provider.current_transaction()
            await simple_store.set(document_id=document_id, document_data=entity, uow=uow)
            await simple_store.update_fields(document_id=document_id, field_updates={"name": "updated"}, uow=uow)

        assert (await simple_store.get(document_id=document_id)).name == "updated"

    async def test_blocks_adding_array_members_to_one_document_keep_every_member_once_conflicts_rerun(
        self, provider: ICloudProvider, simple_store: SimpleStore
    ) -> None:
        document_id = await _store_document(simple_store, name="tagged")
        contenders = [
            partial(_add_a_member_in_a_block, provider, simple_store, document_id=document_id, member=member)
            for member in ("x", "y")
        ]

        outcomes = await race(*contenders)
        settled = await _rerun_the_conflicted(contenders, outcomes)

        assert all(outcome is True or _is_conflict(outcome) for outcome in outcomes), outcomes
        assert settled == [True, True]
        [stored] = await simple_store.query_fields(fields=["tags"])
        assert sorted(stored["tags"]) == ["x", "y"]


class TestWritesOutsideTheTransaction:
    async def test_field_set_lands_even_when_the_block_fails(
        self, provider: ICloudProvider, simple_store: SimpleStore
    ) -> None:
        document_id = await _store_document(simple_store, name="before")

        with pytest.raises(RuntimeError):
            async with provider.unit_of_work():
                await simple_store.field_set(document_id=document_id, field="name", value="after")
                raise RuntimeError("use case failed")

        assert (await simple_store.get(document_id=document_id)).name == "after"

    async def test_mutate_fields_lands_even_when_the_block_fails(
        self, provider: ICloudProvider, simple_store: SimpleStore
    ) -> None:
        document_id = await _store_document(simple_store, name="counted")

        with pytest.raises(RuntimeError):
            async with provider.unit_of_work():
                await simple_store.mutate_fields(document_id=document_id, field_updates={"counter": Increment(5)})
                raise RuntimeError("use case failed")

        assert await simple_store.count(filters=[QueryFilter(field="counter", operator="==", value=5)]) == 1

    async def test_set_merge_lands_even_when_the_block_fails(
        self, provider: ICloudProvider, simple_store: SimpleStore
    ) -> None:
        document_id = await _store_document(simple_store, name="before")

        with pytest.raises(RuntimeError):
            async with provider.unit_of_work():
                await simple_store.set_merge(document_id=document_id, document_data={"name": "after"})
                raise RuntimeError("use case failed")

        assert (await simple_store.get(document_id=document_id)).name == "after"


async def _write_after_seeing_it_absent(
    provider: ICloudProvider, store: SimpleStore, barrier: asyncio.Barrier, *, entity: SimpleEntity
) -> bool:
    document_id = store.to_document_id(entity.id)
    async with provider.unit_of_work():
        uow = provider.current_transaction()
        absent = not await store.exists(document_id=document_id, uow=uow)
        await barrier.wait()
        if absent:
            await store.set(document_id=document_id, document_data=entity, uow=uow)
    return absent


async def _create_outside_a_block(store: SimpleStore, barrier: asyncio.Barrier, *, entity: SimpleEntity) -> bool:
    await barrier.wait()
    return await store.create(document_id=store.to_document_id(entity.id), document_data=entity)


def _is_conflict(outcome: object, /) -> bool:
    return (
        isinstance(outcome, (ApplicationError, InfrastructureError))
        and outcome.error_type.value == ApplicationErrorType.TRANSACTION_CONFLICT.value
    )


async def _rerun_the_conflicted(
    contenders: Sequence[Callable[[asyncio.Barrier], Awaitable[bool]]], outcomes: Sequence[object]
) -> list[object]:
    return [
        await contender(asyncio.Barrier(1)) if _is_conflict(outcome) else outcome
        for contender, outcome in zip(contenders, outcomes, strict=True)
    ]


async def _assert_at_most_one_writer_and_it_is_stored_in_full(
    store: SimpleStore, *, entities: Sequence[SimpleEntity], outcomes: Sequence[object]
) -> list[SimpleEntity]:
    assert all(outcome is True or outcome is False or _is_conflict(outcome) for outcome in outcomes), outcomes
    writers = [entity for entity, outcome in zip(entities, outcomes, strict=True) if outcome is True]
    assert len(writers) <= 1, writers
    document_id = store.to_document_id(entities[0].id)
    if writers:
        assert await store.get(document_id=document_id) == writers[0]
    else:
        assert await store.exists(document_id=document_id) is False
    return writers


def _contenders_racing_an_outside_create(
    provider: ICloudProvider, store: SimpleStore, *, inside: SimpleEntity, outside: SimpleEntity
) -> list[Callable[[asyncio.Barrier], Awaitable[bool]]]:
    return [
        partial(_write_after_seeing_it_absent, provider, store, entity=inside),
        partial(_create_outside_a_block, store, entity=outside),
    ]


def _blocks_racing_each_other(
    provider: ICloudProvider, store: SimpleStore, *, entities: Sequence[SimpleEntity]
) -> list[Callable[[asyncio.Barrier], Awaitable[bool]]]:
    return [partial(_write_after_seeing_it_absent, provider, store, entity=entity) for entity in entities]


def _rivals(*names: str) -> list[SimpleEntity]:
    entity_id = MainId()
    return [SimpleEntity(id=entity_id, name=name) for name in names]


class TestAbsentReads:
    async def test_a_create_racing_a_block_that_saw_it_absent_never_overwrites_the_winner(
        self, provider: ICloudProvider, simple_store: SimpleStore
    ) -> None:
        entities = _rivals("inside", "outside")
        contenders = _contenders_racing_an_outside_create(
            provider, simple_store, inside=entities[0], outside=entities[1]
        )

        outcomes = await race(*contenders)

        await _assert_at_most_one_writer_and_it_is_stored_in_full(simple_store, entities=entities, outcomes=outcomes)

    async def test_a_create_racing_a_block_that_saw_it_absent_settles_on_one_writer_once_conflicts_retry(
        self, provider: ICloudProvider, simple_store: SimpleStore
    ) -> None:
        entities = _rivals("inside", "outside")
        contenders = _contenders_racing_an_outside_create(
            provider, simple_store, inside=entities[0], outside=entities[1]
        )

        settled = await _rerun_the_conflicted(contenders, await race(*contenders))

        writers = await _assert_at_most_one_writer_and_it_is_stored_in_full(
            simple_store, entities=entities, outcomes=settled
        )
        assert len(writers) == 1

    async def test_of_blocks_that_all_saw_it_absent_at_most_one_commits_and_the_rest_conflict(
        self, provider: ICloudProvider, simple_store: SimpleStore
    ) -> None:
        entities = _rivals("a", "b", "c")

        outcomes = await race(*_blocks_racing_each_other(provider, simple_store, entities=entities))

        await _assert_at_most_one_writer_and_it_is_stored_in_full(simple_store, entities=entities, outcomes=outcomes)
        assert all(outcome is True or _is_conflict(outcome) for outcome in outcomes), outcomes

    async def test_blocks_that_all_saw_it_absent_settle_on_one_writer_once_conflicts_retry(
        self, provider: ICloudProvider, simple_store: SimpleStore
    ) -> None:
        entities = _rivals("a", "b", "c")
        contenders = _blocks_racing_each_other(provider, simple_store, entities=entities)

        settled = await _rerun_the_conflicted(contenders, await race(*contenders))

        writers = await _assert_at_most_one_writer_and_it_is_stored_in_full(
            simple_store, entities=entities, outcomes=settled
        )
        assert len(writers) == 1

    async def test_an_uncontended_absent_read_then_write_commits(
        self, provider: ICloudProvider, simple_store: SimpleStore
    ) -> None:
        entity = SimpleEntity(id=MainId(), name="claimed")
        document_id = simple_store.to_document_id(entity.id)

        async with provider.unit_of_work():
            uow = provider.current_transaction()
            assert await simple_store.exists(document_id=document_id, uow=uow) is False
            await simple_store.set(document_id=document_id, document_data=entity, uow=uow)

        assert (await simple_store.get(document_id=document_id)).name == "claimed"

    async def test_checking_existence_after_writing_inside_a_block_is_refused(
        self, provider: ICloudProvider, simple_store: SimpleStore
    ) -> None:
        entity = SimpleEntity(id=MainId(), name="written")
        document_id = simple_store.to_document_id(entity.id)

        with pytest.raises(InfrastructureError):
            async with provider.unit_of_work():
                uow = provider.current_transaction()
                await simple_store.set(document_id=document_id, document_data=entity, uow=uow)
                await simple_store.exists(document_id=document_id, uow=uow)


class TestAfterCommit:
    async def test_callbacks_run_after_the_commit_in_the_order_they_were_registered(
        self, simple_store: SimpleStore
    ) -> None:
        entity = SimpleEntity(id=MainId(), name="committed")
        document_id = simple_store.to_document_id(entity.id)
        seen: list[tuple[str, bool]] = []

        async def record(label: str) -> None:
            seen.append((label, await simple_store.exists(document_id=document_id)))

        async with unit_of_work():
            after_commit(lambda: record("first"))
            await simple_store.set(document_id=document_id, document_data=entity, uow=active_uow())
            after_commit(lambda: record("second"))
            assert seen == []

        assert seen == [("first", True), ("second", True)]

    async def test_callbacks_are_dropped_when_the_block_fails(self) -> None:
        seen: list[str] = []

        async def record() -> None:
            seen.append("ran")

        with pytest.raises(RuntimeError):
            async with unit_of_work():
                after_commit(record)
                raise RuntimeError("use case failed")

        assert seen == []

    async def test_callbacks_are_dropped_when_the_commit_conflicts(self, simple_store: SimpleStore) -> None:
        document_id = await _store_document(simple_store, name="original")
        seen: list[str] = []

        async def record() -> None:
            seen.append("ran")

        with pytest.raises(ApplicationError):
            async with unit_of_work():
                uow = active_uow()
                read = await simple_store.get(document_id=document_id, uow=uow)
                after_commit(record)
                await simple_store.field_set(document_id=document_id, field="name", value="someone else")
                read.name = "mine"
                await simple_store.set(document_id=document_id, document_data=read, uow=uow)

        assert seen == []

    async def test_a_retried_block_runs_only_its_own_callbacks(self, simple_store: SimpleStore) -> None:
        document_id = await _store_document(simple_store, name="original")
        seen: list[int] = []

        async def attempt(number: int) -> None:
            async def record() -> None:
                seen.append(number)

            async with unit_of_work():
                uow = active_uow()
                read = await simple_store.get(document_id=document_id, uow=uow)
                after_commit(record)
                if number == 1:
                    await simple_store.field_set(document_id=document_id, field="name", value="someone else")
                read.name = f"attempt {number}"
                await simple_store.set(document_id=document_id, document_data=read, uow=uow)

        with pytest.raises(ApplicationError):
            await attempt(1)
        await attempt(2)

        assert seen == [2]

    async def test_an_inner_block_runs_its_callbacks_when_it_commits(self) -> None:
        seen: list[str] = []

        async def record(label: str) -> None:
            seen.append(label)

        async with unit_of_work():
            after_commit(lambda: record("outer"))
            async with unit_of_work():
                after_commit(lambda: record("inner"))
            assert seen == ["inner"]

        assert seen == ["inner", "outer"]

    def test_registering_a_callback_outside_a_block_raises(self) -> None:
        async def record() -> None:
            pass

        with pytest.raises(InfrastructureError) as exc_info:
            after_commit(record)

        assert exc_info.value.error_type == InfrastructureErrorType.ENVIRONMENT_ERROR

    async def test_the_active_transaction_is_the_providers_inside_a_block_and_none_outside(
        self, provider: ICloudProvider
    ) -> None:
        assert active_uow() is None

        async with unit_of_work():
            assert active_uow() is provider.current_transaction()

        assert active_uow() is None
