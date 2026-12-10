import asyncio
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from azure.core import MatchConditions
from azure.cosmos.aio import ContainerProxy
from azure.cosmos.exceptions import (
    CosmosAccessConditionFailedError,
    CosmosResourceExistsError,
    CosmosResourceNotFoundError,
)

LEASE_EXPIRY = timedelta(seconds=30)
CONTINUATION_FIELD = "continuation"
OWNER_FIELD = "owner"
RENEWED_AT_FIELD = "renewedAt"
ETAG_FIELD = "_etag"


class LeaseLostError(Exception):
    pass


def now_in_utc() -> datetime:
    return datetime.now(UTC)


class ChangeFeedLease:
    def __init__(
        self,
        *,
        container: ContainerProxy,
        lease_id: str,
        owner: str | None = None,
        now: Callable[[], datetime] = now_in_utc,
    ) -> None:
        self.__container = container
        self.__lease_id = lease_id
        self.__owner = owner or uuid.uuid4().hex
        self.__now = now
        self.__etag: str | None = None
        self.__writing = asyncio.Lock()
        self.continuation: str | None = None

    @property
    def held(self) -> bool:
        return self.__etag is not None

    async def acquire(self) -> bool:
        try:
            current = await self.__container.read_item(item=self.__lease_id, partition_key=self.__lease_id)
        except CosmosResourceNotFoundError:
            return await self.__create()
        if not self.__available(current):
            return False
        try:
            await self.__replace(
                continuation=cast(str | None, current.get(CONTINUATION_FIELD)),
                owner=self.__owner,
                etag=cast(str, current[ETAG_FIELD]),
            )
        except LeaseLostError:
            return False
        return True

    async def record(self, continuation: str | None, /) -> None:
        async with self.__writing:
            if self.__etag is None:
                raise LeaseLostError(self.__lease_id)
            await self.__replace(continuation=continuation, owner=self.__owner, etag=self.__etag)

    async def renew(self) -> None:
        await self.record(self.continuation)

    async def release(self) -> None:
        async with self.__writing:
            if self.__etag is None:
                return
            try:
                await self.__replace(continuation=self.continuation, owner=None, etag=self.__etag)
            except LeaseLostError:
                pass
            self.__etag = None

    def __available(self, current: dict[str, Any], /) -> bool:
        owner = current.get(OWNER_FIELD)
        if owner in (None, self.__owner):
            return True
        renewed_at = current.get(RENEWED_AT_FIELD)
        if not renewed_at:
            return True
        return datetime.fromisoformat(str(renewed_at)) + LEASE_EXPIRY <= self.__now()

    async def __create(self) -> bool:
        try:
            created = await self.__container.create_item(body=self.__body(continuation=None, owner=self.__owner))
        except CosmosResourceExistsError:
            return False
        self.__hold(created)
        return True

    async def __replace(self, *, continuation: str | None, owner: str | None, etag: str) -> None:
        try:
            replaced = await self.__container.replace_item(
                item=self.__lease_id,
                body=self.__body(continuation=continuation, owner=owner),
                etag=etag,
                match_condition=MatchConditions.IfNotModified,
            )
        except (CosmosAccessConditionFailedError, CosmosResourceNotFoundError) as error:
            self.__etag = None
            raise LeaseLostError(self.__lease_id) from error
        self.__hold(replaced)

    def __hold(self, lease: dict[str, Any], /) -> None:
        self.__etag = cast(str, lease[ETAG_FIELD])
        self.continuation = cast(str | None, lease.get(CONTINUATION_FIELD))

    def __body(self, *, continuation: str | None, owner: str | None) -> dict[str, Any]:
        return {
            "id": self.__lease_id,
            CONTINUATION_FIELD: continuation,
            OWNER_FIELD: owner,
            RENEWED_AT_FIELD: self.__now().isoformat(),
        }
