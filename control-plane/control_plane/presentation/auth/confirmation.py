import base64
import hashlib
import hmac
import os
import secrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import ClassVar

from pydantic import BaseModel, ValidationError

from control_plane.application.ports.cache import IAsyncCache, get_global_cache_key
from control_plane.domain.value_objects.users import UserID
from control_plane.presentation.errors import PresentationError, PresentationErrorType

SEPARATOR = "."


class ConfirmationRequired[PreviewT: BaseModel](BaseModel):
    preview: PreviewT
    confirmation: str


@dataclass(frozen=True)
class Limit[LimitT: BaseModel]:
    model: type[LimitT]
    admits: Callable[[LimitT], Awaitable[bool]]


class ConfirmationTokens:
    LIFETIME: ClassVar[timedelta] = timedelta(hours=24)
    COMPONENT: ClassVar[str] = "confirmation"

    def __init__(self, *, cache: IAsyncCache, secret: str | None = None) -> None:
        self._cache = cache
        self._secret = secret or os.environ["CONFIRMATION_TOKEN_SECRET"]

    def issue(self, *, user_id: UserID, tool: str, tool_input: BaseModel, now: datetime) -> str:
        nonce = secrets.token_urlsafe(16)
        issued_at = str(int(now.timestamp()))
        signature = self.__sign(nonce=nonce, issued_at=issued_at, user_id=user_id, tool=tool, tool_input=tool_input)
        return SEPARATOR.join((nonce, issued_at, signature))

    def issue_limit(self, *, user_id: UserID, tool: str, limit: BaseModel, now: datetime) -> str:
        nonce = secrets.token_urlsafe(16)
        issued_at = str(int(now.timestamp()))
        encoded = base64.urlsafe_b64encode(limit.model_dump_json().encode()).decode().rstrip("=")
        signature = self.__sign_limit(nonce=nonce, issued_at=issued_at, user_id=user_id, tool=tool, encoded=encoded)
        return SEPARATOR.join((nonce, issued_at, encoded, signature))

    async def ask_first[PreviewT: BaseModel, ResultT, LimitT: BaseModel](
        self,
        *,
        user_id: UserID,
        tool: str,
        tool_input: BaseModel,
        confirmation: str | None,
        now: datetime,
        preview: Callable[[], Awaitable[PreviewT]],
        act: Callable[[], Awaitable[ResultT]],
        within: Limit[LimitT] | None = None,
    ) -> ConfirmationRequired[PreviewT] | ResultT:
        if confirmation is None:
            return await self.__ask(user_id=user_id, tool=tool, tool_input=tool_input, now=now, preview=preview)
        if within is not None and confirmation.count(SEPARATOR) == 3:
            limit = self.__limit_of(token=confirmation, user_id=user_id, tool=tool, model=within.model, now=now)
            if not await within.admits(limit):
                return await self.__ask(user_id=user_id, tool=tool, tool_input=tool_input, now=now, preview=preview)
            await self.__spend(confirmation.partition(SEPARATOR)[0])
            return await act()
        await self.redeem(token=confirmation, user_id=user_id, tool=tool, tool_input=tool_input, now=now)
        return await act()

    async def redeem(self, *, token: str, user_id: UserID, tool: str, tool_input: BaseModel, now: datetime) -> None:
        nonce, _, remainder = token.partition(SEPARATOR)
        issued_at, _, signature = remainder.partition(SEPARATOR)
        expected = self.__sign(nonce=nonce, issued_at=issued_at, user_id=user_id, tool=tool, tool_input=tool_input)
        if not issued_at.isdigit() or not hmac.compare_digest(expected, signature):
            raise self.__refused("does not match this user, tool, and input")
        if now - datetime.fromtimestamp(int(issued_at), tz=now.tzinfo) > self.LIFETIME:
            raise self.__refused("has expired")
        await self.__spend(nonce)

    async def __ask[PreviewT: BaseModel](
        self,
        *,
        user_id: UserID,
        tool: str,
        tool_input: BaseModel,
        now: datetime,
        preview: Callable[[], Awaitable[PreviewT]],
    ) -> ConfirmationRequired[PreviewT]:
        return ConfirmationRequired[PreviewT](
            preview=await preview(),
            confirmation=self.issue(user_id=user_id, tool=tool, tool_input=tool_input, now=now),
        )

    def __limit_of[LimitT: BaseModel](
        self, *, token: str, user_id: UserID, tool: str, model: type[LimitT], now: datetime
    ) -> LimitT:
        nonce, issued_at, encoded, signature = token.split(SEPARATOR)
        expected = self.__sign_limit(nonce=nonce, issued_at=issued_at, user_id=user_id, tool=tool, encoded=encoded)
        if not issued_at.isdigit() or not hmac.compare_digest(expected, signature):
            raise self.__refused("does not match this user and tool")
        if now - datetime.fromtimestamp(int(issued_at), tz=now.tzinfo) > self.LIFETIME:
            raise self.__refused("has expired")
        try:
            return model.model_validate_json(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
        except (ValueError, ValidationError) as error:
            raise self.__refused("does not state a limit") from error

    async def __spend(self, nonce: str, /) -> None:
        key = get_global_cache_key(component=self.COMPONENT, name=nonce)
        if not await self._cache.set(key, b"1", nx=True, ex=int(self.LIFETIME.total_seconds())):
            raise self.__refused("was already used")

    def __sign(self, *, nonce: str, issued_at: str, user_id: UserID, tool: str, tool_input: BaseModel) -> str:
        digest = hashlib.sha256(tool_input.model_dump_json().encode()).hexdigest()
        payload = SEPARATOR.join((nonce, issued_at, user_id, tool, digest)).encode()
        return hmac.new(self._secret.encode(), payload, hashlib.sha256).hexdigest()

    def __sign_limit(self, *, nonce: str, issued_at: str, user_id: UserID, tool: str, encoded: str) -> str:
        payload = SEPARATOR.join((nonce, issued_at, user_id, tool, "limit", encoded)).encode()
        return hmac.new(self._secret.encode(), payload, hashlib.sha256).hexdigest()

    def __refused(self, reason: str) -> PresentationError:
        return PresentationError(
            error_type=PresentationErrorType.AUTHORIZATION_ERROR,
            message=f"Confirmation token {reason}.",
            public_message="That confirmation is no longer valid. Ask again to see what will happen.",
        )
