import pytest

from control_plane._testutils.concurrency import rerun_on_conflict
from control_plane.application.errors import ApplicationError, ApplicationErrorType
from control_plane.domain.events.base import EventPayload
from control_plane.domain.value_objects.common import Service
from control_plane.domain.value_objects.core import IDValueObject
from control_plane.domain.value_objects.users import OrganizationID
from library._testutils.concurrency import conflict_once
from library._testutils.repository import InMemoryRepository
from library._testutils.unit_of_work import in_uow
from library.domain.aggregates import Aggregate
from library.domain.commands.base import CommandPayload


class _SampleId(IDValueObject):
    PREFIX = "sample_"


class _SampleCommand(CommandPayload):
    HANDLED_BY = Service.NOTES


class _SampleAggregate(Aggregate[_SampleId, EventPayload, _SampleCommand]):
    name: str


type _Repository = InMemoryRepository[_SampleAggregate, _SampleId, EventPayload, _SampleCommand]


async def test_the_first_matching_save_conflicts_and_the_rerun_lands() -> None:
    repo: _Repository = InMemoryRepository()
    conflict_once(repo, when=lambda aggregate: aggregate.name == "contended")
    aggregate = _SampleAggregate(id=_SampleId(), organization_id=__org(), name="contended")

    async def save() -> None:
        async with in_uow():
            await repo.save(aggregate)

    await rerun_on_conflict(save)

    assert (await repo.quick_get(aggregate.id, organization_id=__org())).name == "contended"


async def test_a_save_the_predicate_does_not_match_is_not_conflicted() -> None:
    repo: _Repository = InMemoryRepository()
    conflict_once(repo, when=lambda aggregate: aggregate.name == "contended")
    aggregate = _SampleAggregate(id=_SampleId(), organization_id=__org(), name="calm")

    async with in_uow():
        await repo.save(aggregate)

    assert await repo.exists(aggregate.id, organization_id=__org())


async def test_only_one_save_conflicts() -> None:
    repo: _Repository = InMemoryRepository()
    conflict_once(repo, when=lambda _: True)

    with pytest.raises(ApplicationError) as error:
        async with in_uow():
            await repo.save(_SampleAggregate(id=_SampleId(), organization_id=__org(), name="first"))
    async with in_uow():
        await repo.save(_SampleAggregate(id=_SampleId(), organization_id=__org(), name="second"))

    assert error.value.error_type == ApplicationErrorType.TRANSACTION_CONFLICT


def __org() -> OrganizationID:
    return OrganizationID("org_test")
