import json
from collections.abc import Generator
from datetime import UTC, datetime
from typing import Any

import pytest
from starlette.requests import Request

from control_plane._testutils.deployables import a_service
from control_plane.application.ports.documents import DocumentID
from control_plane.domain.entities import Entity
from control_plane.domain.value_objects.core import IDValueObject
from control_plane.domain.value_objects.users import OrganizationID
from control_plane.providers.local.database import LocalDatabase
from control_plane.providers.local.deliveries import (
    Delivery,
    DeliverySource,
    DeliveryState,
    LocalDeliveries,
    consumer_name,
)
from control_plane.providers.local.documents import LocalDocumentStore
from control_plane.providers.local.provider import LocalDocumentChangeFeed
from control_plane.providers.local.unit_of_work import get_current_local_transaction, local_unit_of_work

A_SERVICE = a_service()
ENVIRONMENT = "local"
TRIGGERS = {"events": "publish_event", "commands": "submit_command", "audit": "publish_audit_event"}


class HappeningID(IDValueObject):
    PREFIX = "hap_"


class Happening(Entity[HappeningID]):
    happened_at: datetime
    published: bool


@pytest.fixture(autouse=True)
def _deployed_locally(monkeypatch: pytest.MonkeyPatch) -> Generator[None]:
    monkeypatch.setenv("FEATURE_ENVIRONMENT", ENVIRONMENT)
    monkeypatch.setenv("SERVICE", A_SERVICE)
    LocalDatabase.clear()
    yield
    LocalDatabase.clear()


def _store(collection: str = "events", /) -> LocalDocumentStore[Happening, OrganizationID]:
    return LocalDocumentStore(collection=collection, model=Happening, partition_key_type=OrganizationID)


def _happening() -> Happening:
    return Happening(id=HappeningID(), happened_at=datetime(2026, 1, 1, tzinfo=UTC), published=False)


def _deliveries(trigger: str = "publish_event", /) -> list[Delivery]:
    return LocalDeliveries().of(consumer=consumer_name(deployable=A_SERVICE, route=trigger))


def _body(delivery: Delivery, /) -> dict[str, Any]:
    assert delivery.body is not None
    return json.loads(delivery.body)


async def _save(store: LocalDocumentStore[Happening, OrganizationID], happening: Happening, /) -> DocumentID:
    document_id = store.to_document_id(happening.id)
    await store.set(document_id=document_id, document_data=happening)
    return document_id


@pytest.mark.parametrize(("collection", "trigger"), TRIGGERS.items())
async def test_each_outbox_collection_queues_its_own_trigger(collection: str, trigger: str) -> None:
    before = datetime.now(UTC)

    await _save(_store(collection), _happening())

    (delivery,) = _deliveries(trigger)
    assert delivery.source_kind == DeliverySource.DOCUMENT
    assert delivery.state == DeliveryState.PENDING
    assert delivery.attempts == 0
    assert before <= delivery.available_at <= datetime.now(UTC)
    assert [_deliveries(other) for other in TRIGGERS.values() if other != trigger] == [[], []]


async def test_the_body_is_what_the_change_feed_parses() -> None:
    happening = _happening()
    await _save(_store(), happening)
    (delivery,) = _deliveries()

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": (delivery.body or "").encode(), "more_body": False}

    request = Request({"type": "http", "method": "POST", "headers": []}, receive)

    assert await LocalDocumentChangeFeed(Happening)(request) == happening


async def test_every_write_is_delivered_as_it_was_written_and_a_removal_is_not() -> None:
    store = _store()
    document_id = await _save(store, _happening())
    await store.field_set(document_id=document_id, field="published", value=True)
    await store.delete(document_id=document_id)

    assert [_body(delivery)["published"] for delivery in _deliveries()] == [False, True]


async def test_a_delivery_is_queued_only_if_the_write_commits() -> None:
    store = _store()
    happening = _happening()

    with pytest.raises(RuntimeError):
        async with local_unit_of_work():
            await store.set(
                document_id=store.to_document_id(happening.id),
                document_data=happening,
                uow=get_current_local_transaction(),
            )
            raise RuntimeError("the use case failed")
    with pytest.raises(RuntimeError), LocalDatabase.atomic():
        LocalDatabase.write(collection_id=store.collection_id, document_id="a", data={})
        raise RuntimeError("the commit failed")
    assert _deliveries() == []

    async with local_unit_of_work():
        await store.set(
            document_id=store.to_document_id(happening.id),
            document_data=happening,
            uow=get_current_local_transaction(),
        )
    assert len(_deliveries()) == 1


@pytest.mark.parametrize(
    "collection_id",
    [
        f"{A_SERVICE}_events",
        f"{ENVIRONMENT}_events",
        f"{ENVIRONMENT}{A_SERVICE}_org_1_events",
        f"{ENVIRONMENT}{A_SERVICE}_events/evt_1/parts",
        f"{ENVIRONMENT}{A_SERVICE}_note",
        f"{ENVIRONMENT}unknown_events",
    ],
)
def test_no_other_collection_queues_a_trigger(collection_id: str) -> None:
    LocalDatabase.write(collection_id=collection_id, document_id="a", data={"a": 1})

    assert [_deliveries(trigger) for trigger in TRIGGERS.values()] == [[], [], []]


def test_a_source_is_queued_once_per_consumer() -> None:
    now = datetime.now(UTC)
    for consumer in ("a:one", "a:one", "a:two"):
        LocalDeliveries().queue(
            consumer=consumer, source_kind=DeliverySource.DOCUMENT, source_id="same", available_at=now
        )

    assert [len(LocalDeliveries().of(consumer=consumer)) for consumer in ("a:one", "a:two")] == [1, 1]
