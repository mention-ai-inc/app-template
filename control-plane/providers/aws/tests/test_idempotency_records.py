from datetime import UTC, datetime, timedelta

from control_plane.application.idempotency import ClaimStatus, KeptResponse
from control_plane.infrastructure.idempotency import DocumentIdempotencyKeys
from control_plane.presentation.api.idempotency import IdempotencyKeyPolicy
from tests.application.ports.conformance.providers import CONFORMANCE_SERVICE, ProviderUnderTest

KEY_ID = "f" * 64
LARGEST_KEPT = KeptResponse(
    status_code=200, body=b"\xff" * IdempotencyKeyPolicy.MAX_KEPT_BYTES, media_type="application/json"
)


class TestTheLargestKeptResponse:
    async def test_fits_one_item_and_reads_back_whole(self, provider_under_test: ProviderUnderTest) -> None:  # noqa: ARG002
        keys = DocumentIdempotencyKeys(service=CONFORMANCE_SERVICE, feature_environment="")
        await keys.claim(KEY_ID, now=datetime.now(UTC), takes_over_after=timedelta(minutes=10))

        await keys.keep(KEY_ID, response=LARGEST_KEPT)
        held = await keys.claim(KEY_ID, now=datetime.now(UTC), takes_over_after=timedelta(minutes=10))

        assert held is not None
        assert (held.status, held.response) == (ClaimStatus.DONE, LARGEST_KEPT)
