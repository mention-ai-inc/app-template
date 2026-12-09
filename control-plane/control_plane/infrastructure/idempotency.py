import base64
import os
from datetime import UTC, datetime, timedelta
from typing import Self

from pydantic import BaseModel

from control_plane.application.idempotency import ClaimStatus, IIdempotencyKeys, KeptResponse, KeyClaim
from control_plane.application.ports.documents import DocumentID, IDocumentStore
from control_plane.application.ports.transactions import ITransaction
from control_plane.domain.entities import Entity
from control_plane.domain.value_objects.common import Service
from control_plane.domain.value_objects.core import StringValueObject
from control_plane.domain.value_objects.users import OrganizationID
from control_plane.infrastructure.unit_of_work import get_current_uow, unit_of_work
from control_plane.providers.registry import get_cloud_provider


class IdempotencyKeyID(StringValueObject):
    pass


class StoredResponse(BaseModel):
    status_code: int
    body_base64: str
    media_type: str | None

    @classmethod
    def of(cls, response: KeptResponse, /) -> Self:
        return cls(
            status_code=response.status_code,
            body_base64=base64.b64encode(response.body).decode(),
            media_type=response.media_type,
        )

    def as_kept(self) -> KeptResponse:
        return KeptResponse(
            status_code=self.status_code, body=base64.b64decode(self.body_base64), media_type=self.media_type
        )


class IdempotencyKeyRecord(Entity[IdempotencyKeyID]):
    status: ClaimStatus
    claimed_at: datetime
    response: StoredResponse | None
    ttl: datetime

    @classmethod
    def written(
        cls, key_id: str, /, *, status: ClaimStatus, claimed_at: datetime, response: KeptResponse | None
    ) -> Self:
        return cls(
            id=IdempotencyKeyID(key_id),
            status=status,
            claimed_at=claimed_at,
            response=None if response is None else StoredResponse.of(response),
            ttl=datetime.now(UTC) + KeyClaim.KEPT_FOR,
        )

    def as_claim(self) -> KeyClaim:
        return KeyClaim(
            status=self.status,
            claimed_at=self.claimed_at,
            response=None if self.response is None else self.response.as_kept(),
        )

    def may_be_claimed(self, *, now: datetime, takes_over_after: timedelta | None) -> bool:
        if self.ttl <= now:
            return True
        return takes_over_after is not None and self.as_claim().is_stale(now=now, lease=takes_over_after)


class DocumentIdempotencyKeys(IIdempotencyKeys):
    """Idempotency keys kept in the service's `idempotency_keys` collection through the document store port.

    A first claim is one create-if-absent write. Taking over a claim that has expired or outlived its lease is a
    unit of work that reads it and replaces it, so two takers end with one commit and one conflict. Every record
    carries `ttl`, so the backend purges it a week after its last write; one read before the purge counts as absent.
    """

    COLLECTION = "idempotency_keys"

    def __init__(self, *, service: Service | str | None = None, feature_environment: str | None = None) -> None:
        self._store: IDocumentStore[IdempotencyKeyRecord, OrganizationID, ITransaction] = (
            get_cloud_provider().document_store(
                collection=self.COLLECTION,
                model=IdempotencyKeyRecord,
                partition_key_type=OrganizationID,
                service=service if service is not None else os.getenv("SERVICE", ""),
                feature_environment=(
                    feature_environment if feature_environment is not None else os.getenv("FEATURE_ENVIRONMENT", "")
                ),
            )
        )

    @property
    def collection_id(self) -> str:
        return self._store.collection_id

    async def claim(self, key_id: str, /, *, now: datetime, takes_over_after: timedelta | None) -> KeyClaim | None:
        document_id = DocumentID(key_id)
        claimed = IdempotencyKeyRecord.written(key_id, status=ClaimStatus.CLAIMED, claimed_at=now, response=None)
        if await self._store.create(document_id=document_id, document_data=claimed):
            return None
        async with unit_of_work():
            uow = get_current_uow()
            if await self._store.exists(document_id=document_id, uow=uow):
                held = await self._store.get(document_id=document_id, uow=uow)
                if not held.may_be_claimed(now=now, takes_over_after=takes_over_after):
                    return held.as_claim()
            await self._store.set(document_id=document_id, document_data=claimed, uow=uow)
        return None

    async def keep(self, key_id: str, /, *, response: KeptResponse) -> None:
        await self.__finish(key_id, status=ClaimStatus.DONE, response=response)

    async def leave_unknown(self, key_id: str, /) -> None:
        await self.__finish(key_id, status=ClaimStatus.OUTCOME_UNKNOWN, response=None)

    async def release(self, key_id: str, /) -> None:
        await self._store.delete(document_id=DocumentID(key_id))

    async def __finish(self, key_id: str, /, *, status: ClaimStatus, response: KeptResponse | None) -> None:
        await self._store.set(
            document_id=DocumentID(key_id),
            document_data=IdempotencyKeyRecord.written(
                key_id, status=status, claimed_at=datetime.now(UTC), response=response
            ),
        )
