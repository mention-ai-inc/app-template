import asyncio
import sys

from control_plane.application.errors import ApplicationError
from control_plane.application.ports.documents import DocumentID, Increment
from control_plane.domain.entities import Entity
from control_plane.domain.value_objects.core import IDValueObject
from control_plane.domain.value_objects.users import OrganizationID
from control_plane.providers.local.documents import LocalDocumentStore
from control_plane.providers.local.unit_of_work import get_current_local_transaction, local_unit_of_work

COUNTER_ID = DocumentID("counter")
INCREMENTS = 50


class CounterID(IDValueObject):
    PREFIX = "cnt_"


class Counter(Entity[CounterID]):
    count: int


def counter_store() -> LocalDocumentStore[Counter, OrganizationID]:
    return LocalDocumentStore(collection="counters", model=Counter, partition_key_type=OrganizationID)


def _report_and_wait(outcome: object, /) -> None:
    print(outcome, flush=True)
    sys.stdin.readline()


async def _work() -> None:
    store = counter_store()
    _report_and_wait("ready")
    _report_and_wait(await store.create(document_id=COUNTER_ID, document_data=Counter(id=CounterID(), count=0)))

    for _ in range(INCREMENTS):
        await store.mutate_fields(document_id=COUNTER_ID, field_updates={"count": Increment(1)})
    _report_and_wait("incremented")

    try:
        async with local_unit_of_work():
            uow = get_current_local_transaction()
            counter = await store.get(document_id=COUNTER_ID, uow=uow)
            _report_and_wait(counter.count)
            counter.count += 1
            await store.set(document_id=COUNTER_ID, document_data=counter, uow=uow)
    except ApplicationError as error:
        print(error.error_type, flush=True)
    else:
        print("committed", flush=True)


if __name__ == "__main__":
    asyncio.run(_work())
