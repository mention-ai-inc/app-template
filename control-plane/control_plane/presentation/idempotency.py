from collections.abc import Iterable
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict

from control_plane.presentation.tools import TOOL_EXTENSION

IDEMPOTENCY_EXTENSION = "x-idempotency"
IDEMPOTENCY_KEY_HEADER = "Idempotency-Key"
IDEMPOTENCY_STATUS_HEADER = "Idempotency-Key-Status"
READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


class IdempotencyStatus(StrEnum):
    IN_PROGRESS = "in_progress"
    OUTCOME_UNKNOWN = "outcome_unknown"


class OutcomeUnknownError(Exception):
    """Raised when a request may have taken effect at a provider that did not say so.

    It answers 410 with `Idempotency-Key-Status: outcome_unknown` straight away, and an `at_most_once` route keeps
    its claim, so every repeat is refused the same way rather than run twice.
    """


class Idempotency(BaseModel):
    model_config = ConfigDict(frozen=True)

    at_most_once: bool


def idempotent(*, at_most_once: bool) -> dict[str, Any]:
    """Mark a route that honours an `Idempotency-Key` header.

    A repeat of a request that finished returns the response the first one gave, and a repeat that arrives while
    the first is running waits for it, then is told to retry (409, `Idempotency-Key-Status: in_progress`). When
    the first fails with an error we raise, its claim is released so a retry runs again. An `at_most_once` route
    keeps the claim when the first fails in a way that may have taken effect (a timeout after a provider received
    the request, a crash): its repeats are refused with 410 (`Idempotency-Key-Status: outcome_unknown`) rather
    than run twice. Every non-GET tool route honours the header without saying so.
    Pass as `openapi_extra=idempotent(...)`, or merge it into another `openapi_extra` mapping.
    """
    return {IDEMPOTENCY_EXTENSION: Idempotency(at_most_once=at_most_once).model_dump()}


def declared_idempotency(openapi_extra: dict[str, Any] | None, methods: Iterable[str] | None, /) -> Idempotency | None:
    if not openapi_extra:
        return None
    declared = openapi_extra.get(IDEMPOTENCY_EXTENSION)
    if declared is not None:
        return Idempotency.model_validate(declared)
    if TOOL_EXTENSION in openapi_extra and {method.upper() for method in methods or ()} - READ_METHODS:
        return Idempotency(at_most_once=False)
    return None
