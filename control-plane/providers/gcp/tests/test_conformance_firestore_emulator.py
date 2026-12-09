import os
from datetime import datetime

import httpx
import pytest

from control_plane.application.ports.documents import EXPIRY_FIELD, DocumentID
from control_plane.application.ports.provider import ICloudProvider
from control_plane_provider_gcp.firestore import Firestore
from control_plane_provider_gcp.provider import GcpProvider
from tests.application.ports.conformance import test_transactions
from tests.application.ports.conformance.providers import ExpiryProbe, ProviderUnderTest
from tests.application.ports.conformance.stores import SimpleStore
from tests.application.ports.conformance.test_document_store import (
    TestCollectionNaming,
    TestCreateIfAbsent,
    TestDocumentIdentifiers,
    TestExpiry,
    TestFieldQuery,
    TestFieldWrites,
    TestPartitioning,
    TestQuerying,
    TestRoundTrip,
    TestSubcollections,
)
from tests.application.ports.conformance.test_transactions import (
    TestAfterCommit,
    TestAtomicity,
    TestOptimisticConcurrency,
    TestUnitOfWorkLifecycle,
    TestUpdateFields,
    TestWritesOutsideTheTransaction,
)

EMULATOR_HOST_VARIABLE = "FIRESTORE_EMULATOR_HOST"
EMULATOR_AUTHORIZATION = {"Authorization": "Bearer owner"}
EMULATOR_LOCKS = (
    "The emulator locks a document a transaction saw absent and, after a two second lock timeout, aborts "
    "the other writer instead of the transaction: the outside writer loses, not the transaction"
)
EMULATOR_DEADLOCK = (
    "Two transactions that both saw a document absent deadlock on the emulator's locks until its lock "
    "timeout, which sometimes aborts both"
)


def _emulator_database_url() -> str:
    project = Firestore.get_sync_client().project
    return f"http://{os.environ[EMULATOR_HOST_VARIABLE]}/v1/projects/{project}/databases/(default)/documents"


def reset_firestore_emulator() -> None:
    Firestore._client_pool = None  # pyright: ignore[reportPrivateUsage]
    Firestore._client_pool_cursor = 0  # pyright: ignore[reportPrivateUsage]
    emulator_url = _emulator_database_url().replace("/v1/", "/emulator/v1/", 1)
    httpx.delete(emulator_url, headers=EMULATOR_AUTHORIZATION).raise_for_status()


async def read_stored_expiry(collection_id: str, document_id: DocumentID, /) -> object:
    async with httpx.AsyncClient(headers=EMULATOR_AUTHORIZATION) as client:
        response = await client.get(f"{_emulator_database_url()}/{collection_id}/{document_id}")
    response.raise_for_status()
    return response.json()["fields"].get(EXPIRY_FIELD)


def is_firestore_timestamp(stored: object, expires_at: datetime, /) -> bool:
    if not isinstance(stored, dict) or set(stored) != {"timestampValue"}:  # pyright: ignore[reportUnknownArgumentType]
        return False
    timestamp = stored["timestampValue"]  # pyright: ignore[reportUnknownVariableType]
    return isinstance(timestamp, str) and datetime.fromisoformat(timestamp) == expires_at


FIRESTORE_EMULATOR = ProviderUnderTest(
    name="gcp-firestore-emulator",
    factory=GcpProvider,
    reset=reset_firestore_emulator,
    skip_reason=None if os.getenv(EMULATOR_HOST_VARIABLE) else f"{EMULATOR_HOST_VARIABLE} is not set",
    expiry_probe=ExpiryProbe(read_stored_expiry=read_stored_expiry, is_native_expiry=is_firestore_timestamp),
)


class TestAbsentReads(test_transactions.TestAbsentReads):
    @pytest.mark.xfail(strict=True, reason=EMULATOR_LOCKS)
    async def test_a_document_created_since_it_was_seen_absent_aborts_the_commit(
        self, provider: ICloudProvider, simple_store: SimpleStore
    ) -> None:
        await super().test_a_document_created_since_it_was_seen_absent_aborts_the_commit(provider, simple_store)

    @pytest.mark.xfail(strict=False, reason=EMULATOR_DEADLOCK)
    async def test_of_two_blocks_that_both_saw_it_absent_one_commits_and_one_conflicts(
        self, provider: ICloudProvider, simple_store: SimpleStore
    ) -> None:
        await super().test_of_two_blocks_that_both_saw_it_absent_one_commits_and_one_conflicts(provider, simple_store)


pytestmark = pytest.mark.parametrize(
    "provider_under_test", [FIRESTORE_EMULATOR], ids=[FIRESTORE_EMULATOR.name], indirect=True
)


@pytest.fixture(autouse=True)
def installed_provider(provider_under_test: ProviderUnderTest) -> ProviderUnderTest:
    return provider_under_test


__all__ = [
    "TestAbsentReads",
    "TestAfterCommit",
    "TestAtomicity",
    "TestCollectionNaming",
    "TestCreateIfAbsent",
    "TestDocumentIdentifiers",
    "TestExpiry",
    "TestFieldQuery",
    "TestFieldWrites",
    "TestOptimisticConcurrency",
    "TestPartitioning",
    "TestQuerying",
    "TestRoundTrip",
    "TestSubcollections",
    "TestUnitOfWorkLifecycle",
    "TestUpdateFields",
    "TestWritesOutsideTheTransaction",
]
