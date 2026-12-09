import asyncio
import inspect

import pytest

from control_plane.application.errors import ApplicationError, ApplicationErrorType
from control_plane.application.ports.documents import DocumentID, Increment, QueryFilter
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


async def _create_after_both_have_looked(
    provider: ICloudProvider, store: SimpleStore, *, entity: SimpleEntity, barrier: asyncio.Barrier
) -> bool:
    async with provider.unit_of_work():
        uow = provider.current_transaction()
        created = await store.create(document_id=store.to_document_id(entity.id), document_data=entity, uow=uow)
        await barrier.wait()
    return created


async def _set_if_absent_after_both_have_looked(
    provider: ICloudProvider, store: SimpleStore, *, entity: SimpleEntity, barrier: asyncio.Barrier
) -> None:
    document_id = store.to_document_id(entity.id)
    async with provider.unit_of_work():
        uow = provider.current_transaction()
        absent = not await store.exists(document_id=document_id, uow=uow)
        await barrier.wait()
        if absent:
            await store.set(document_id=document_id, document_data=entity, uow=uow)


def _conflicts(outcomes: list[object], /) -> list[ApplicationError]:
    return [
        outcome
        for outcome in outcomes
        if isinstance(outcome, ApplicationError) and outcome.error_type == ApplicationErrorType.TRANSACTION_CONFLICT
    ]


class TestCreateInsideAUnitOfWork:
    async def test_a_created_document_lands_when_the_block_commits(
        self, provider: ICloudProvider, simple_store: SimpleStore
    ) -> None:
        entity = SimpleEntity(id=MainId(), name="created")
        document_id = simple_store.to_document_id(entity.id)

        async with provider.unit_of_work():
            created = await simple_store.create(
                document_id=document_id, document_data=entity, uow=provider.current_transaction()
            )
            assert await simple_store.exists(document_id=document_id) is False

        assert created is True
        assert (await simple_store.get(document_id=document_id)).name == "created"

    async def test_creating_a_present_document_answers_false_and_writes_nothing(
        self, provider: ICloudProvider, simple_store: SimpleStore
    ) -> None:
        document_id = await _store_document(simple_store, name="original")

        async with provider.unit_of_work():
            created = await simple_store.create(
                document_id=document_id,
                document_data=SimpleEntity(id=MainId(document_id), name="replacement"),
                uow=provider.current_transaction(),
            )

        assert created is False
        assert (await simple_store.get(document_id=document_id)).name == "original"

    async def test_a_failed_block_discards_the_create(
        self, provider: ICloudProvider, simple_store: SimpleStore
    ) -> None:
        entity = SimpleEntity(id=MainId(), name="doomed")

        with pytest.raises(RuntimeError):
            async with provider.unit_of_work():
                await simple_store.create(
                    document_id=simple_store.to_document_id(entity.id),
                    document_data=entity,
                    uow=provider.current_transaction(),
                )
                raise RuntimeError("use case failed")

        assert await simple_store.count() == 0

    async def test_a_document_created_elsewhere_during_the_block_aborts_the_commit(
        self, provider: ICloudProvider, simple_store: SimpleStore
    ) -> None:
        entity = SimpleEntity(id=MainId(), name="mine")
        document_id = simple_store.to_document_id(entity.id)

        with pytest.raises(ApplicationError) as exc_info:
            async with provider.unit_of_work():
                await simple_store.create(
                    document_id=document_id, document_data=entity, uow=provider.current_transaction()
                )
                await simple_store.create(
                    document_id=document_id, document_data=SimpleEntity(id=entity.id, name="theirs")
                )

        assert exc_info.value.error_type == ApplicationErrorType.TRANSACTION_CONFLICT
        assert (await simple_store.get(document_id=document_id)).name == "theirs"

    async def test_of_two_blocks_creating_the_same_document_one_commits_and_one_conflicts(
        self, provider: ICloudProvider, simple_store: SimpleStore
    ) -> None:
        entity_id = MainId()
        barrier = asyncio.Barrier(2)

        outcomes = await asyncio.gather(
            _create_after_both_have_looked(
                provider, simple_store, entity=SimpleEntity(id=entity_id, name="a"), barrier=barrier
            ),
            _create_after_both_have_looked(
                provider, simple_store, entity=SimpleEntity(id=entity_id, name="b"), barrier=barrier
            ),
            return_exceptions=True,
        )

        assert outcomes.count(True) == 1
        assert len(_conflicts(list(outcomes))) == 1
        assert await simple_store.count() == 1


class TestAbsentReads:
    async def test_a_document_created_since_it_was_seen_absent_aborts_the_commit(
        self, provider: ICloudProvider, simple_store: SimpleStore
    ) -> None:
        entity = SimpleEntity(id=MainId(), name="mine")
        document_id = simple_store.to_document_id(entity.id)

        with pytest.raises(ApplicationError) as exc_info:
            async with provider.unit_of_work():
                uow = provider.current_transaction()
                assert await simple_store.exists(document_id=document_id, uow=uow) is False
                await simple_store.set(document_id=document_id, document_data=SimpleEntity(id=entity.id, name="theirs"))
                await simple_store.set(document_id=document_id, document_data=entity, uow=uow)

        assert exc_info.value.error_type == ApplicationErrorType.TRANSACTION_CONFLICT
        assert (await simple_store.get(document_id=document_id)).name == "theirs"

    async def test_of_two_blocks_that_both_saw_it_absent_one_commits_and_one_conflicts(
        self, provider: ICloudProvider, simple_store: SimpleStore
    ) -> None:
        entity_id = MainId()
        barrier = asyncio.Barrier(2)

        outcomes = await asyncio.gather(
            _set_if_absent_after_both_have_looked(
                provider, simple_store, entity=SimpleEntity(id=entity_id, name="a"), barrier=barrier
            ),
            _set_if_absent_after_both_have_looked(
                provider, simple_store, entity=SimpleEntity(id=entity_id, name="b"), barrier=barrier
            ),
            return_exceptions=True,
        )

        assert outcomes.count(None) == 1
        assert len(_conflicts(list(outcomes))) == 1
        assert await simple_store.count() == 1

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
