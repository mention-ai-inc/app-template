import asyncio
import os
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta

import pytest
from azure.cosmos import PartitionKey
from azure.cosmos.aio import ContainerProxy
from azure.cosmos.exceptions import CosmosResourceNotFoundError
from azure_conformance import COSMOS_VARIABLES, skip_reason_for
from mocks import LeaseContainer

from control_plane_provider_azure.clients import AzureClients
from control_plane_provider_azure.leases import (
    LEASE_EXPIRY,
    PARKED_CHANGES_QUERY,
    ChangeFeedLease,
    LeaseLostError,
    ParkedChanges,
)
from control_plane_provider_azure.settings import COSMOS_DATABASE, COSMOS_KEY

LEASE_ID = "submit_command"
START = datetime(2026, 12, 10, 1, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.time = START

    def __call__(self) -> datetime:
        return self.time


def a_lease(container: LeaseContainer, clock: Clock, owner: str) -> ChangeFeedLease:
    return ChangeFeedLease(container=container, lease_id=LEASE_ID, owner=owner, now=clock)  # pyright: ignore[reportArgumentType]


@pytest.fixture
def container() -> LeaseContainer:
    return LeaseContainer()


@pytest.fixture
def clock() -> Clock:
    return Clock()


class TestOneReaderPerTrigger:
    async def test_the_first_replica_takes_the_lease_and_starts_from_the_beginning(
        self, container: LeaseContainer, clock: Clock
    ) -> None:
        lease = a_lease(container, clock, "old")

        assert await lease.acquire()
        assert lease.held
        assert lease.continuation is None
        assert container.items[LEASE_ID]["owner"] == "old"

    async def test_a_second_replica_waits_while_the_holder_renews(
        self, container: LeaseContainer, clock: Clock
    ) -> None:
        holder = a_lease(container, clock, "old")
        await holder.acquire()
        clock.time += LEASE_EXPIRY / 2
        await holder.record("after-batch")
        clock.time += LEASE_EXPIRY / 2

        assert not await a_lease(container, clock, "new").acquire()

    async def test_a_lease_its_holder_stopped_renewing_is_taken_over_with_its_continuation(
        self, container: LeaseContainer, clock: Clock
    ) -> None:
        holder = a_lease(container, clock, "old")
        await holder.acquire()
        await holder.record("after-batch")
        clock.time += LEASE_EXPIRY + timedelta(seconds=1)
        successor = a_lease(container, clock, "new")

        assert await successor.acquire()
        assert successor.continuation == "after-batch"
        assert container.items[LEASE_ID]["owner"] == "new"

    async def test_a_holder_that_was_taken_over_cannot_move_the_continuation(
        self, container: LeaseContainer, clock: Clock
    ) -> None:
        holder = a_lease(container, clock, "old")
        await holder.acquire()
        clock.time += LEASE_EXPIRY + timedelta(seconds=1)
        await a_lease(container, clock, "new").acquire()

        with pytest.raises(LeaseLostError):
            await holder.record("skips-ahead")

        assert not holder.held
        assert container.items[LEASE_ID]["continuation"] is None

    async def test_a_stopping_replica_hands_the_lease_over_at_once(
        self, container: LeaseContainer, clock: Clock
    ) -> None:
        holder = a_lease(container, clock, "old")
        await holder.acquire()
        await holder.record("after-batch")
        await holder.release()
        successor = a_lease(container, clock, "new")

        assert await successor.acquire()
        assert successor.continuation == "after-batch"

    async def test_a_renewal_racing_a_recorded_continuation_keeps_the_lease_and_the_continuation(
        self, container: LeaseContainer, clock: Clock
    ) -> None:
        holder = a_lease(container, clock, "old")
        await holder.acquire()

        await asyncio.gather(holder.renew(), holder.record("after-page"))

        assert holder.held
        assert container.items[LEASE_ID]["continuation"] == "after-page"

    async def test_a_lease_written_before_ownership_is_taken_with_its_continuation(
        self, container: LeaseContainer, clock: Clock
    ) -> None:
        container.items[LEASE_ID] = {"id": LEASE_ID, "continuation": "earlier", "_etag": "etag-0"}
        lease = a_lease(container, clock, "new")

        assert await lease.acquire()
        assert lease.continuation == "earlier"


def a_change(lsn: int, /, *, item_id: str = "notes_commands:cmd_1") -> dict[str, object]:
    return {"id": item_id, "documentType": "notes_commands", "_lsn": lsn}


def parked_changes(container: LeaseContainer, clock: Clock) -> ParkedChanges:
    return ParkedChanges(container=container, trigger_name=LEASE_ID, now=clock)  # pyright: ignore[reportArgumentType]


class TestParkedChanges:
    async def test_a_change_parked_twice_is_one_document_beside_the_lease(
        self, container: LeaseContainer, clock: Clock
    ) -> None:
        lease = a_lease(container, clock, "old")
        await lease.acquire()
        await lease.record("before-the-change")
        parked = parked_changes(container, clock)

        first = await parked.park(a_change(7), failures=5, reason="the trigger returned 500")
        clock.time += timedelta(minutes=1)
        second = await parked.park(a_change(7), failures=5, reason="the trigger returned 503")

        assert first == second
        assert set(container.items) == {LEASE_ID, first}
        assert container.items[LEASE_ID]["continuation"] == "before-the-change"
        assert container.items[first]["trigger"] == LEASE_ID
        assert container.items[first]["itemId"] == "notes_commands:cmd_1"
        assert container.items[first]["item"] == a_change(7)
        assert container.items[first]["failures"] == 5
        assert container.items[first]["reason"] == "the trigger returned 503"
        assert container.items[first]["parkedAt"] == (START + timedelta(minutes=1)).isoformat()

    async def test_each_version_of_an_item_is_parked_on_its_own(self, container: LeaseContainer, clock: Clock) -> None:
        parked = parked_changes(container, clock)

        assert await parked.park(a_change(7), failures=5, reason="") != await parked.park(
            a_change(8), failures=5, reason=""
        )

    async def test_the_parked_id_is_one_cosmos_can_hold_whatever_the_item_id(
        self, container: LeaseContainer, clock: Clock
    ) -> None:
        parked_id = await parked_changes(container, clock).park(
            a_change(1, item_id="notes_commands:" + "x" * 240), failures=1, reason=""
        )

        assert len(parked_id) <= 255
        assert not any(character in parked_id for character in "/\\?#")


@pytest.fixture
async def cosmos_leases() -> AsyncGenerator[ContainerProxy]:
    reason = skip_reason_for(*COSMOS_VARIABLES)
    if reason is not None or not os.getenv(COSMOS_KEY):
        pytest.skip(reason or "the lease is checked against the Cosmos DB emulator only")
    AzureClients.reset()
    database = await AzureClients.cosmos().create_database_if_not_exists(id=os.environ[COSMOS_DATABASE])
    container = await database.create_container_if_not_exists(
        id="change-feed-leases", partition_key=PartitionKey(path="/id", kind="Hash")
    )
    try:
        await container.delete_item(item=LEASE_ID, partition_key=LEASE_ID)
    except CosmosResourceNotFoundError:
        pass
    yield container
    await AzureClients.cosmos().close()
    AzureClients.reset()


class TestOnCosmos:
    async def test_only_one_replica_holds_a_lease_and_a_taken_over_holder_is_refused(
        self, cosmos_leases: ContainerProxy
    ) -> None:
        clock = Clock()
        holder = ChangeFeedLease(container=cosmos_leases, lease_id=LEASE_ID, owner="old", now=clock)
        successor = ChangeFeedLease(container=cosmos_leases, lease_id=LEASE_ID, owner="new", now=clock)

        assert await holder.acquire()
        await holder.record("after-batch")
        assert not await successor.acquire()

        clock.time += LEASE_EXPIRY + timedelta(seconds=1)
        assert await successor.acquire()
        assert successor.continuation == "after-batch"
        with pytest.raises(LeaseLostError):
            await holder.record("skips-ahead")

    async def test_a_parked_change_is_found_by_the_operator_query_and_parked_once(
        self, cosmos_leases: ContainerProxy
    ) -> None:
        clock = Clock()
        lease = ChangeFeedLease(container=cosmos_leases, lease_id=LEASE_ID, owner="old", now=clock)
        await lease.acquire()
        parked = ParkedChanges(container=cosmos_leases, trigger_name=LEASE_ID, now=clock)

        parked_id = await parked.park(a_change(7), failures=5, reason="the trigger returned 500")
        await parked.park(a_change(7), failures=5, reason="the trigger returned 500")

        found = [item async for item in cosmos_leases.query_items(query=PARKED_CHANGES_QUERY)]
        await cosmos_leases.delete_item(item=parked_id, partition_key=parked_id)
        assert [(item["id"], item["item"]["id"], item["failures"]) for item in found] == [
            (parked_id, "notes_commands:cmd_1", 5)
        ]
