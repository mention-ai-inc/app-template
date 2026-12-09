from datetime import datetime, timedelta
from enum import StrEnum
from typing import ClassVar, Protocol

from pydantic import BaseModel, ConfigDict


class KeptResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    status_code: int
    body: bytes
    media_type: str | None


class ClaimStatus(StrEnum):
    CLAIMED = "claimed"
    DONE = "done"
    OUTCOME_UNKNOWN = "outcome_unknown"


class KeyClaim(BaseModel):
    model_config = ConfigDict(frozen=True)

    KEPT_FOR: ClassVar[timedelta] = timedelta(days=7)

    status: ClaimStatus
    claimed_at: datetime
    response: KeptResponse | None

    def is_stale(self, *, now: datetime, lease: timedelta) -> bool:
        return self.status == ClaimStatus.CLAIMED and now - self.claimed_at > lease


class IIdempotencyKeys(Protocol):
    async def claim(self, key_id: str, /, *, now: datetime, takes_over_after: timedelta | None) -> KeyClaim | None: ...

    async def keep(self, key_id: str, /, *, response: KeptResponse) -> None: ...

    async def leave_unknown(self, key_id: str, /) -> None: ...

    async def release(self, key_id: str, /) -> None: ...
