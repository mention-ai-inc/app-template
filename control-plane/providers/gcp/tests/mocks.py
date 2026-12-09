from typing import Any
from unittest.mock import AsyncMock, MagicMock

from pytest_mock import MockerFixture

from control_plane.domain.entities import Entity
from control_plane.domain.value_objects.core import (
    IDValueObject,
    IntegerValueObject,
    ModelValueObject,
)


class MainId(IDValueObject):
    PREFIX = "main_"


class StringSubId(IDValueObject):
    PREFIX = "ssub_"


class StringSub(Entity[StringSubId]):
    pass


class IntSubId(IntegerValueObject):
    pass


class IntSub(Entity[IntSubId]):
    pass


class CompositeSubId(ModelValueObject):
    org: str
    user: str


class CompositeSub(Entity[CompositeSubId]):
    pass


class MainEntity(Entity[MainId]):
    string_subs: list[StringSub] = []
    int_subs: list[IntSub] = []
    composite_subs: list[CompositeSub] = []


class SimpleEntity(Entity[MainId]):
    name: str = ""


class MockPartitionKey(IDValueObject):
    PREFIX = "tp_"


def make_doc_snapshot(*, data: dict[str, Any], doc_id: str) -> MagicMock:
    """A fake `DocumentSnapshot` with `.to_dict`, `.id`, `.reference`."""
    doc = MagicMock()
    doc.to_dict.return_value = data
    doc.id = doc_id
    return doc


def patch_firestore_client(mocker: MockerFixture) -> MagicMock:
    """Patch `Firestore.get_client()` and return the mock client.

    The mock is wired so the chainable query interface (`.where`, `.order_by`,
    `.start_after`, `.limit`) on `client.collection(...)` returns the same
    object, and `.get(...)` is an `AsyncMock` returning `[]` by default.
    Override `mock_client.collection.return_value.get` per test as needed.

    `document(...).get(...)` is an `AsyncMock` resolving to a non-existent
    snapshot, so `set()` sees no previously committed subcollection metadata and
    prunes nothing. Point it at `make_doc_snapshot(...)` to exercise pruning.
    """
    mock_client = MagicMock()
    chainable = mock_client.collection.return_value
    chainable.where.return_value = chainable
    chainable.order_by.return_value = chainable
    chainable.start_after.return_value = chainable
    chainable.limit.return_value = chainable
    chainable.get = AsyncMock(return_value=[])

    missing = make_doc_snapshot(data={}, doc_id="missing")
    missing.exists = False
    chainable.document.return_value.get = AsyncMock(return_value=missing)

    mocker.patch(
        "control_plane_provider_gcp.firestore.Firestore.get_client",
        return_value=mock_client,
    )
    return mock_client


def make_mock_transaction(*, writes: int = 1) -> AsyncMock:
    """A fake unit of work that has buffered `writes` writes; `_begin` puts it in progress."""
    transaction = AsyncMock()
    transaction._clean_up = MagicMock()
    transaction.in_progress = False

    async def begin() -> None:
        transaction.in_progress = True

    transaction._begin = AsyncMock(side_effect=begin)
    transaction._rollback = AsyncMock()
    transaction.changed_since_read = AsyncMock(return_value=[])
    transaction._id = b"txn-id"
    transaction._write_pbs = [MagicMock() for _ in range(writes)]
    transaction._client = MagicMock()
    transaction._client._database_string = "projects/test/databases/(default)"
    transaction._client._rpc_metadata = []
    transaction._client._firestore_api.commit = AsyncMock()
    return transaction


def patch_firestore_transaction(mocker: MockerFixture, *, writes: int = 1) -> AsyncMock:
    """Make each `gcp_unit_of_work` block open the same fake unit of work."""
    transaction = make_mock_transaction(writes=writes)
    mocker.patch("control_plane_provider_gcp.unit_of_work.Firestore.get_client", return_value=MagicMock())
    mocker.patch("control_plane_provider_gcp.unit_of_work.UOW", return_value=transaction)
    return transaction


def patch_firestore_transactions(mocker: MockerFixture, *, count: int) -> list[AsyncMock]:
    """Make successive `gcp_unit_of_work` blocks open distinct fake units of work."""
    transactions = [make_mock_transaction() for _ in range(count)]
    mocker.patch("control_plane_provider_gcp.unit_of_work.Firestore.get_client", return_value=MagicMock())
    mocker.patch("control_plane_provider_gcp.unit_of_work.UOW", side_effect=transactions)
    return transactions
