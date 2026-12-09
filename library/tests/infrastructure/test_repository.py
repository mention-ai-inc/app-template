import asyncio
from collections.abc import Generator

import pytest
from pydantic import ConfigDict

from control_plane._testutils.concurrency import race, transaction_conflicts
from control_plane.domain.entities import Entity
from control_plane.domain.events.base import EventPayload
from control_plane.domain.value_objects.common import Service
from control_plane.domain.value_objects.core import IDValueObject
from control_plane.domain.value_objects.users import OrganizationID
from control_plane.infrastructure.errors import InfrastructureError, InfrastructureErrorType
from control_plane.infrastructure.unit_of_work import unit_of_work
from control_plane.providers.local.database import LocalDatabase
from control_plane.providers.local.provider import PROVIDER as LOCAL_PROVIDER
from control_plane.providers.registry import reset_cloud_provider, set_cloud_provider
from library.domain.aggregates import Aggregate
from library.domain.commands.base import CommandPayload
from library.infrastructure.repository import Repository


class _AggId(IDValueObject):
    PREFIX = "agg_"


class _SampleEvent(EventPayload):
    organization_id: OrganizationID


class _SampleCommand(CommandPayload):
    HANDLED_BY = Service.NOTES
    organization_id: OrganizationID

    model_config = ConfigDict(frozen=True)


class _PlainAggregate(Aggregate[_AggId, _SampleEvent, _SampleCommand]):
    name: str = ""


class _SubId(IDValueObject):
    PREFIX = "sub_"


class _SubItem(Entity[_SubId]):
    pass


class _AggregateWithSubcollection(Aggregate[_AggId, _SampleEvent, _SampleCommand]):
    items: list[_SubItem] = []


class _OverridingDeleteRepository(Repository[_PlainAggregate, _AggId, _SampleEvent, _SampleCommand]):
    def __init__(self) -> None:
        super().__init__(aggregate=_PlainAggregate, identity_type=_AggId)

    async def delete(self, aggregate_id: _AggId, /, *, organization_id: OrganizationID) -> None:
        await super().delete(aggregate_id, organization_id=organization_id)


@pytest.fixture(autouse=True)
def _local_provider(monkeypatch: pytest.MonkeyPatch) -> Generator[None]:  # pyright: ignore[reportUnusedFunction]
    monkeypatch.setenv("SERVICE", Service.NOTES.value)
    monkeypatch.delenv("FEATURE_ENVIRONMENT", raising=False)
    LocalDatabase.clear()
    set_cloud_provider(LOCAL_PROVIDER)
    yield
    reset_cloud_provider()
    LocalDatabase.clear()


async def test_quick_delete_refuses_when_subclass_overrides_delete() -> None:
    repo = _OverridingDeleteRepository()

    with pytest.raises(InfrastructureError) as exc_info:
        await repo.quick_delete(_AggId(), organization_id=__org())

    assert exc_info.value.error_type == InfrastructureErrorType.ENVIRONMENT_ERROR


async def test_quick_delete_refuses_when_aggregate_has_subcollections() -> None:
    repo = Repository[_AggregateWithSubcollection, _AggId, _SampleEvent, _SampleCommand](
        aggregate=_AggregateWithSubcollection, identity_type=_AggId
    )

    with pytest.raises(InfrastructureError) as exc_info:
        await repo.quick_delete(_AggId(), organization_id=__org())

    assert exc_info.value.error_type == InfrastructureErrorType.ENVIRONMENT_ERROR


async def test_of_two_creates_that_both_saw_the_aggregate_absent_one_commits_and_the_other_conflicts() -> None:
    aggregate_id = _AggId()

    async def create_if_absent(name: str, barrier: asyncio.Barrier) -> None:
        repo = __repository()
        async with unit_of_work():
            absent = not await repo.exists(aggregate_id, organization_id=__org())
            await barrier.wait()
            if absent:
                await repo.save(_PlainAggregate(id=aggregate_id, organization_id=__org(), name=name))

    outcomes = await race(
        lambda barrier: create_if_absent("first", barrier), lambda barrier: create_if_absent("second", barrier)
    )

    assert len(transaction_conflicts(outcomes)) == 1
    winner = "first" if outcomes[0] is None else "second"
    assert (await __repository().quick_get(aggregate_id, organization_id=__org())).name == winner


async def test_exists_outside_a_unit_of_work_reads_the_committed_document() -> None:
    aggregate = _PlainAggregate(id=_AggId(), organization_id=__org(), name="stored")
    async with unit_of_work():
        await __repository().save(aggregate)

    assert await __repository().exists(aggregate.id, organization_id=__org())
    assert not await __repository().exists(_AggId(), organization_id=__org())


async def test_quick_get_all_reads_every_aggregate_of_the_organization_without_a_unit_of_work() -> None:
    mine = [_PlainAggregate(id=_AggId(), organization_id=__org(), name=name) for name in ("a", "b")]
    theirs = _PlainAggregate(id=_AggId(), organization_id=OrganizationID("org_other"), name="c")
    async with unit_of_work():
        for aggregate in [*mine, theirs]:
            await __repository().save(aggregate)

    found = await __repository().quick_get_all(organization_id=__org())

    assert sorted(aggregate.name for aggregate in found) == ["a", "b"]


async def test_quick_get_many_existing_skips_the_missing_without_a_unit_of_work() -> None:
    stored = _PlainAggregate(id=_AggId(), organization_id=__org(), name="stored")
    async with unit_of_work():
        await __repository().save(stored)

    found = await __repository().quick_get_many_existing([stored.id, _AggId()], organization_id=__org())

    assert [aggregate.name for aggregate in found] == ["stored"]
    assert await __repository().quick_get_many_existing([], organization_id=__org()) == []


def __repository() -> Repository[_PlainAggregate, _AggId, _SampleEvent, _SampleCommand]:
    return Repository[_PlainAggregate, _AggId, _SampleEvent, _SampleCommand](
        aggregate=_PlainAggregate, identity_type=_AggId
    )


def __org() -> OrganizationID:
    return OrganizationID("org_test")
