import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from control_plane.application.idempotency import ClaimStatus, KeptResponse, KeyClaim
from control_plane.application.ports.documents import DocumentID, IDocumentStore
from control_plane.application.ports.provider import ICloudProvider
from control_plane.domain.value_objects.users import OrganizationID
from control_plane.infrastructure.idempotency import DocumentIdempotencyKeys, IdempotencyKeyID, IdempotencyKeyRecord
from tests.application.ports.conformance.providers import CONFORMANCE_SERVICE, ExpiryProbe

type KeyRecords = IDocumentStore[IdempotencyKeyRecord, OrganizationID, Any]

LEASE = timedelta(minutes=10)
KEPT = KeptResponse(status_code=201, body=b'{"invited": 1}\xff\x00', media_type="application/json")


@pytest.fixture
def keys(provider: ICloudProvider) -> DocumentIdempotencyKeys:  # noqa: ARG001
    return DocumentIdempotencyKeys(service=CONFORMANCE_SERVICE, feature_environment="")


@pytest.fixture
def records(provider: ICloudProvider) -> KeyRecords:
    return provider.document_store(
        collection=DocumentIdempotencyKeys.COLLECTION,
        model=IdempotencyKeyRecord,
        partition_key_type=OrganizationID,
        service=CONFORMANCE_SERVICE,
        feature_environment="",
    )


class TestIdempotencyKeys:
    def test_keys_live_in_the_service_s_unpartitioned_collection(self, keys: DocumentIdempotencyKeys) -> None:
        assert keys.collection_id == f"{CONFORMANCE_SERVICE}_idempotency_keys"

    async def test_the_first_claim_holds_the_key_and_a_second_sees_it_held(self, keys: DocumentIdempotencyKeys) -> None:
        now = datetime.now(UTC)

        first = await keys.claim("key", now=now, takes_over_after=LEASE)
        second = await keys.claim("key", now=now, takes_over_after=LEASE)

        assert first is None
        assert second == KeyClaim(status=ClaimStatus.CLAIMED, claimed_at=now, response=None)

    async def test_a_kept_response_is_given_back_byte_for_byte(self, keys: DocumentIdempotencyKeys) -> None:
        await keys.claim("key", now=datetime.now(UTC), takes_over_after=LEASE)

        await keys.keep("key", response=KEPT)
        held = await keys.claim("key", now=datetime.now(UTC), takes_over_after=LEASE)

        assert held is not None
        assert (held.status, held.response) == (ClaimStatus.DONE, KEPT)

    async def test_a_released_key_is_claimed_afresh(self, keys: DocumentIdempotencyKeys) -> None:
        await keys.claim("key", now=datetime.now(UTC), takes_over_after=LEASE)

        await keys.release("key")

        assert await keys.claim("key", now=datetime.now(UTC), takes_over_after=LEASE) is None

    async def test_a_key_left_unknown_stays_held_whatever_the_lease(self, keys: DocumentIdempotencyKeys) -> None:
        await keys.claim("key", now=datetime.now(UTC), takes_over_after=None)

        await keys.leave_unknown("key")
        held = await keys.claim("key", now=datetime.now(UTC) + timedelta(days=1), takes_over_after=LEASE)

        assert held is not None
        assert held.status == ClaimStatus.OUTCOME_UNKNOWN

    async def test_a_claim_past_its_lease_is_taken_over_only_when_allowed(self, keys: DocumentIdempotencyKeys) -> None:
        claimed_at = datetime.now(UTC)
        await keys.claim("key", now=claimed_at, takes_over_after=LEASE)
        later = claimed_at + timedelta(hours=1)

        kept = await keys.claim("key", now=later, takes_over_after=None)
        taken = await keys.claim("key", now=later, takes_over_after=LEASE)
        held = await keys.claim("key", now=later, takes_over_after=LEASE)

        assert kept is not None and kept.claimed_at == claimed_at
        assert taken is None
        assert held is not None and held.claimed_at == later

    async def test_a_record_past_its_expiry_counts_as_absent(
        self,
        keys: DocumentIdempotencyKeys,
        records: KeyRecords,
    ) -> None:
        now = datetime.now(UTC)
        expired = IdempotencyKeyRecord.written(
            "key", status=ClaimStatus.DONE, claimed_at=now - timedelta(days=8), response=KEPT
        ).model_copy(update={"ttl": now - timedelta(seconds=1)})
        await records.set(document_id=DocumentID("key"), document_data=expired)

        assert await keys.claim("key", now=now, takes_over_after=None) is None

    async def test_every_record_expires_a_week_after_it_was_written_in_the_backend_s_native_form(
        self,
        keys: DocumentIdempotencyKeys,
        records: KeyRecords,
        expiry_probe: ExpiryProbe,
    ) -> None:
        await keys.claim("claimed", now=datetime.now(UTC), takes_over_after=LEASE)
        await keys.claim("kept", now=datetime.now(UTC), takes_over_after=LEASE)
        await keys.keep("kept", response=KEPT)

        for key_id in ("claimed", "kept"):
            record = await records.get(document_id=DocumentID(key_id))
            assert record.id == IdempotencyKeyID(key_id)
            assert timedelta(days=6) < record.ttl - datetime.now(UTC) <= KeyClaim.KEPT_FOR + timedelta(seconds=1)
            stored = await expiry_probe.read_stored_expiry(keys.collection_id, DocumentID(key_id))
            assert expiry_probe.is_native_expiry(stored, record.ttl), f"{stored!r} is not a native expiry"

    async def test_exactly_one_of_several_concurrent_claimers_holds_the_key(
        self, keys: DocumentIdempotencyKeys
    ) -> None:
        now = datetime.now(UTC)

        outcomes = await asyncio.gather(*(keys.claim("key", now=now, takes_over_after=LEASE) for _ in range(5)))

        assert [outcome is None for outcome in outcomes].count(True) == 1

    async def test_keys_are_independent(self, keys: DocumentIdempotencyKeys) -> None:
        now = datetime.now(UTC)

        await keys.claim("one", now=now, takes_over_after=LEASE)

        assert await keys.claim("two", now=now, takes_over_after=LEASE) is None
