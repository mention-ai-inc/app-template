import asyncio
import functools
import hashlib
import inspect
import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar

import jwt
from fastapi import Depends, HTTPException, Request, Response, status
from fastapi.exceptions import RequestValidationError
from starlette.concurrency import run_in_threadpool

from control_plane.application.errors import ApplicationError
from control_plane.application.idempotency import ClaimStatus, IIdempotencyKeys, KeptResponse
from control_plane.domain.errors import DomainError
from control_plane.infrastructure.errors import InfrastructureError
from control_plane.logs import SIMPLE_LOGGER_NAME, add_log_context
from control_plane.presentation.auth.caller import caller_of, deployable_caller_of
from control_plane.presentation.dependencies import get_idempotency_keys
from control_plane.presentation.errors import PresentationError
from control_plane.presentation.idempotency import (
    IDEMPOTENCY_KEY_HEADER,
    IDEMPOTENCY_STATUS_HEADER,
    Idempotency,
    IdempotencyStatus,
)

logger = logging.getLogger(SIMPLE_LOGGER_NAME)

REQUEST_PARAMETER = "idempotency_request"
KEYS_PARAMETER = "idempotency_keys"
REPLAYED_HEADER = "Idempotent-Replayed"
IN_PROGRESS = "A request with this Idempotency-Key is still being handled. Retry it shortly."
OUTCOME_UNKNOWN = "An earlier request with this Idempotency-Key may have taken effect, so it is not repeated."
KEY_TOO_LONG = "The Idempotency-Key header is longer than 255 characters."
REFUSALS = (
    ApplicationError,
    DomainError,
    InfrastructureError,
    PresentationError,
    HTTPException,
    RequestValidationError,
)


@dataclass(frozen=True)
class HeldClaim:
    key_id: str
    keys: IIdempotencyKeys
    idempotency: Idempotency


class IdempotencyKeyPolicy:
    WAIT_FOR_CLAIM: ClassVar[timedelta] = timedelta(seconds=10)
    POLL_SECONDS: ClassVar[float] = 0.5
    LEASE: ClassVar[timedelta] = timedelta(minutes=10)
    MAX_KEY_LENGTH: ClassVar[int] = 255
    MAX_KEPT_BYTES: ClassVar[int] = 280_000
    STATE_ATTRIBUTE: ClassVar[str] = "idempotency_claim"


def honouring_idempotency_key(endpoint: Callable[..., Any], /, *, idempotency: Idempotency) -> Callable[..., Any]:
    signature = inspect.signature(endpoint, eval_str=True)

    async def run(*args: Any, **kwargs: Any) -> Any:
        request: Request = kwargs.pop(REQUEST_PARAMETER)
        keys: IIdempotencyKeys = kwargs.pop(KEYS_PARAMETER)
        key = request.headers.get(IDEMPOTENCY_KEY_HEADER)
        if key is not None:
            kept = await _claimed(request, key=key, keys=keys, idempotency=idempotency)
            if kept is not None:
                return kept
        if inspect.iscoroutinefunction(endpoint):
            return await endpoint(*args, **kwargs)
        return await run_in_threadpool(endpoint, *args, **kwargs)

    functools.update_wrapper(run, endpoint)
    run.__signature__ = signature.replace(  # pyright: ignore[reportFunctionMemberAccess]
        parameters=[
            *signature.parameters.values(),
            inspect.Parameter(REQUEST_PARAMETER, inspect.Parameter.KEYWORD_ONLY, annotation=Request),
            inspect.Parameter(
                KEYS_PARAMETER,
                inspect.Parameter.KEYWORD_ONLY,
                annotation=IIdempotencyKeys,
                default=Depends(get_idempotency_keys),
            ),
        ]
    )
    return run


async def keep_claimed_response(request: Request, /, *, response: Response) -> None:
    held = _taken(request)
    if held is None:
        return
    body = getattr(response, "body", None)
    succeeded = 200 <= response.status_code < 300
    try:
        if succeeded and isinstance(body, bytes) and len(body) <= IdempotencyKeyPolicy.MAX_KEPT_BYTES:
            await held.keys.keep(
                held.key_id,
                response=KeptResponse(status_code=response.status_code, body=body, media_type=response.media_type),
            )
        elif succeeded and held.idempotency.at_most_once:
            add_log_context(idempotency_outcome="unknown")
            await held.keys.leave_unknown(held.key_id)
        else:
            await held.keys.release(held.key_id)
    except Exception as error:
        logger.exception("Could not settle the idempotency key claim")
        add_log_context(idempotency_settle_error=repr(error))


async def abandon_claim(request: Request, /, *, error: BaseException) -> None:
    held = _taken(request)
    if held is None:
        return
    may_have_taken_effect = held.idempotency.at_most_once and not isinstance(error, REFUSALS)
    add_log_context(idempotency_outcome="unknown" if may_have_taken_effect else "released")
    try:
        if may_have_taken_effect:
            await held.keys.leave_unknown(held.key_id)
        else:
            await held.keys.release(held.key_id)
    except Exception as settle_error:
        logger.exception("Could not settle the idempotency key claim")
        add_log_context(idempotency_settle_error=repr(settle_error))


async def _claimed(
    request: Request, /, *, key: str, keys: IIdempotencyKeys, idempotency: Idempotency
) -> Response | None:
    if len(key) > IdempotencyKeyPolicy.MAX_KEY_LENGTH:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=KEY_TOO_LONG)
    key_id = _key_id(request, key=key)
    takes_over_after = None if idempotency.at_most_once else IdempotencyKeyPolicy.LEASE
    deadline = time.monotonic() + IdempotencyKeyPolicy.WAIT_FOR_CLAIM.total_seconds()
    while True:
        now = datetime.now(UTC)
        held = await keys.claim(key_id, now=now, takes_over_after=takes_over_after)
        if held is None:
            setattr(request.state, IdempotencyKeyPolicy.STATE_ATTRIBUTE, HeldClaim(key_id, keys, idempotency))
            add_log_context(idempotency_outcome="claimed")
            return None
        if held.status == ClaimStatus.DONE and held.response is not None:
            add_log_context(idempotency_outcome="replayed")
            return Response(
                content=held.response.body,
                status_code=held.response.status_code,
                media_type=held.response.media_type,
                headers={REPLAYED_HEADER: "true"},
            )
        if held.status == ClaimStatus.OUTCOME_UNKNOWN or held.is_stale(now=now, lease=IdempotencyKeyPolicy.LEASE):
            add_log_context(idempotency_outcome="refused_unknown")
            raise HTTPException(
                status_code=status.HTTP_410_GONE,
                detail=OUTCOME_UNKNOWN,
                headers={IDEMPOTENCY_STATUS_HEADER: IdempotencyStatus.OUTCOME_UNKNOWN},
            )
        if time.monotonic() >= deadline:
            add_log_context(idempotency_outcome="still_in_progress")
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=IN_PROGRESS,
                headers={
                    "Retry-After": str(int(IdempotencyKeyPolicy.WAIT_FOR_CLAIM.total_seconds())),
                    IDEMPOTENCY_STATUS_HEADER: IdempotencyStatus.IN_PROGRESS,
                },
            )
        await asyncio.sleep(IdempotencyKeyPolicy.POLL_SECONDS)


def _taken(request: Request, /) -> HeldClaim | None:
    held: HeldClaim | None = getattr(request.state, IdempotencyKeyPolicy.STATE_ATTRIBUTE, None)
    if held is not None:
        delattr(request.state, IdempotencyKeyPolicy.STATE_ATTRIBUTE)
    return held


def _key_id(request: Request, /, *, key: str) -> str:
    organization_id, user_id = _caller_identity(request)
    return hashlib.sha256(json.dumps([request.url.path, organization_id, user_id, key]).encode()).hexdigest()


def _caller_identity(request: Request, /) -> tuple[str, str]:
    caller = caller_of(request)
    if caller is not None:
        return caller.organization_id, caller.user_id
    deployable = deployable_caller_of(request)
    if deployable is not None:
        return "", f"deployable:{deployable}"
    claims = _token_claims(request)
    organization_id = claims.get("organization_id") or claims.get("org_id") or ""
    return organization_id, claims.get("sub") or claims.get("uid") or claims.get("iss") or ""


def _token_claims(request: Request, /) -> dict[str, Any]:
    authorization = request.headers.get("Authorization", "")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        return {}
    try:
        return jwt.decode(token, options={"verify_signature": False})
    except jwt.PyJWTError:
        return {}
