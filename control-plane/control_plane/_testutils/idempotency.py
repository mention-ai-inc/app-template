import asyncio
from datetime import UTC, datetime, timedelta

from control_plane.application.idempotency import ClaimStatus, IIdempotencyKeys, KeptResponse, KeyClaim


class InMemoryIdempotencyKeys(IIdempotencyKeys):
    def __init__(self) -> None:
        self.claims: dict[str, KeyClaim] = {}

    async def claim(self, key_id: str, /, *, now: datetime, takes_over_after: timedelta | None) -> KeyClaim | None:
        await asyncio.sleep(0)
        held = self.claims.get(key_id)
        if held is not None and (takes_over_after is None or not held.is_stale(now=now, lease=takes_over_after)):
            return held
        self.claims[key_id] = KeyClaim(status=ClaimStatus.CLAIMED, claimed_at=now, response=None)
        return None

    async def keep(self, key_id: str, /, *, response: KeptResponse) -> None:
        self.claims[key_id] = KeyClaim(status=ClaimStatus.DONE, claimed_at=datetime.now(UTC), response=response)

    async def leave_unknown(self, key_id: str, /) -> None:
        self.claims[key_id] = KeyClaim(status=ClaimStatus.OUTCOME_UNKNOWN, claimed_at=datetime.now(UTC), response=None)

    async def release(self, key_id: str, /) -> None:
        self.claims.pop(key_id, None)
