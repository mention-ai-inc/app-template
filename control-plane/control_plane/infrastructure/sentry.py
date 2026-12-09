import os
import re
from typing import Any

import sentry_sdk
from sentry_sdk.integrations.logging import ignore_logger
from sentry_sdk.types import Event, Hint

from control_plane.logs import SIMPLE_LOGGER_NAME, WITHHELD_WORDS, words_withheld

SENTRY_IGNORED_LOGGERS = [SIMPLE_LOGGER_NAME, "gunicorn.error", "weaviate-client"]

# High-cardinality tokens that vary per event and would otherwise split one logical error into many issues
HIGH_CARDINALITY_TOKEN = re.compile(
    r"""
      [0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}  # uuids
    | '[^']*' | "[^"]*"                                              # quoted literals
    | \b0x[0-9a-f]+\b                                                # hex
    | \b\d+\b                                                        # bare numbers
    """,
    re.IGNORECASE | re.VERBOSE,
)


BEARER_TOKEN = re.compile(r"(?i:bearer\s+)?eyJ[\w-]*\.[\w-]+\.[\w-]*")
WITHHELD_TOKEN = "[token]"


def normalize_error_message(message: str) -> str:
    """Replace high-cardinality tokens with a placeholder so equivalent errors share a fingerprint."""
    return HIGH_CARDINALITY_TOKEN.sub("·", message).strip()


def withhold_words_from_event(
    event: Event,
    hint: Hint,  # noqa: ARG001
) -> Event:
    if not words_withheld():
        return event
    for exception in event.get("exception", {}).get("values", []):
        exception["value"] = WITHHELD_WORDS
        for frame in exception.get("stacktrace", {}).get("frames", []):
            frame.pop("vars", None)
    if "logentry" in event:
        event["logentry"] = {"message": WITHHELD_WORDS}
    event.pop("breadcrumbs", None)
    event.pop("extra", None)
    return event


def withhold_tokens_from_event(
    event: Event,
    hint: Hint,  # noqa: ARG001
) -> Event:
    return __without_tokens(event)


def before_send(event: Event, hint: Hint) -> Event:
    return withhold_tokens_from_event(withhold_words_from_event(event, hint), hint)


def init_sentry() -> None:
    sentry_sdk.init(
        dsn=os.getenv("SENTRY_DSN", ""),
        send_default_pii=True,
        auto_enabling_integrations=False,
        environment=os.getenv("FEATURE_ENVIRONMENT") or "production",
        before_send=before_send,
    )
    for logger_name in SENTRY_IGNORED_LOGGERS:
        ignore_logger(logger_name)


def __without_tokens(value: Any, /) -> Any:
    if isinstance(value, str):
        return BEARER_TOKEN.sub(WITHHELD_TOKEN, value)
    if isinstance(value, dict):
        return {key: __without_tokens(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [__without_tokens(item) for item in value]
    return value
