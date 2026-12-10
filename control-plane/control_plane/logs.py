import json
import logging.config
import os
import traceback
import warnings
from contextvars import ContextVar, Token
from types import TracebackType
from typing import Any

import logfire
from logfire.types import ExceptionCallbackHelper
from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode

warnings.filterwarnings("ignore", category=DeprecationWarning)

SIMPLE_LOGGER_NAME = "simple"
DETAILED_LOGGER_NAME = "detailed"
LOG_CONTEXT_ATTRIBUTE_PREFIX = "context."
WITHHELD_WORDS = "[withheld]"
WITHHELD_EXCEPTION_TYPE_ATTRIBUTE = "withheld_exception_type"

_log_context: ContextVar[dict[str, Any] | None] = ContextVar("log_context", default=None)
_words_withheld: ContextVar[bool] = ContextVar("words_withheld", default=False)


def init_log_context() -> Token[dict[str, Any] | None]:
    """Start a fresh request-scoped context. Call once at the beginning of each HTTP request or job."""
    return _log_context.set({})


def add_log_context(**kwargs: Any) -> None:
    """Merge keyword fields into the current request-scoped log context.

    Duplicate keys overwrite earlier values. Do not call with the same key inside loops.
    See `.agents/rules/logging.md` for conventions on what to log.
    """
    context = _log_context.get()
    if context is not None:
        context.update(kwargs)


def flush_log_context(*, token: Token[dict[str, Any] | None]) -> dict[str, Any]:
    """Return accumulated context, record it on the current span, and reset to the state before ``init_log_context``."""
    data = dict(_log_context.get() or {})
    _log_context.reset(token)
    record_on_current_span({f"{LOG_CONTEXT_ATTRIBUTE_PREFIX}{key}": value for key, value in data.items()})
    return data


def record_on_current_span(attributes: dict[str, Any], /) -> None:
    trace.get_current_span().set_attributes(
        {key: _span_attribute(value) for key, value in attributes.items() if value is not None}
    )


def init_withheld_words() -> Token[bool]:
    """Withhold the words handled from here on in this context from every log, trace and error report."""
    return _words_withheld.set(True)


def reset_withheld_words(*, token: Token[bool]) -> None:
    _words_withheld.reset(token)


def words_withheld() -> bool:
    return _words_withheld.get()


def withhold_words_from_exception(helper: ExceptionCallbackHelper, /) -> None:
    if not words_withheld():
        return
    exception_type = type(helper.exception).__qualname__
    if helper.span.status.status_code is StatusCode.ERROR:
        helper.span.set_status(Status(StatusCode.ERROR, exception_type))
    helper.span.set_attribute(WITHHELD_EXCEPTION_TYPE_ATTRIBUTE, exception_type)
    helper.no_record_exception()


def _span_attribute(value: Any, /) -> str | bool | int | float:
    if isinstance(value, str | bool | int | float):
        return value
    if isinstance(value, dict | list | tuple | set):
        return json.dumps(value, default=str)
    return str(value)


class WithheldWordsFormatter(logging.Formatter):
    def formatException(
        self, ei: tuple[type[BaseException], BaseException, TracebackType | None] | tuple[None, None, None]
    ) -> str:
        exception_type, _, trace_back = ei
        if not words_withheld() or exception_type is None:
            return super().formatException(ei)
        frames = "".join(traceback.format_list(traceback.extract_tb(trace_back)))
        return f"Traceback (most recent call last):\n{frames}{exception_type.__qualname__}: {WITHHELD_WORDS}"


logging.config.dictConfig(
    {
        "version": 1,
        "disable_existing_loggers": True,
        "loggers": {
            "": {
                "handlers": ["stderr"],
                "level": "WARNING",
                "propagate": False,
            },
            "uvicorn.error": {
                "handlers": ["null"],
                "level": "CRITICAL",
                "propagate": False,
            },
            "uvicorn": {
                "handlers": ["null"],
                "level": "CRITICAL",
                "propagate": False,
            },
            "uvicorn.access": {
                "handlers": ["null"],
                "level": "CRITICAL",
                "propagate": False,
            },
            "gunicorn.error": {
                "handlers": ["null"],
                "level": "CRITICAL",
                "propagate": False,
            },
            "gunicorn": {
                "handlers": ["null"],
                "level": "CRITICAL",
                "propagate": False,
            },
            "gunicorn.access": {
                "handlers": ["null"],
                "level": "CRITICAL",
                "propagate": False,
            },
            "py.warnings": {
                "handlers": ["null"],
                "level": "CRITICAL",
                "propagate": False,
            },
            SIMPLE_LOGGER_NAME: {
                "handlers": ["stderr_json"],
                "level": "DEBUG",
                "propagate": False,
            },
            DETAILED_LOGGER_NAME: {
                "handlers": ["stderr_detailed"],
                "level": "DEBUG",
                "propagate": False,
            },
        },
        "handlers": {
            "null": {
                "class": "logging.NullHandler",
            },
            "stderr_detailed": {
                "class": "logging.StreamHandler",
                "formatter": "detailed",
                "level": "DEBUG",
                "stream": "ext://sys.stderr",
            },
            "stderr_debug": {
                "class": "logging.StreamHandler",
                "formatter": "detailed",
                "level": "DEBUG",
                "stream": "ext://sys.stderr",
            },
            "stderr_json": {
                "class": "logging.StreamHandler",
                "formatter": "json",
                "level": "DEBUG",
                "stream": "ext://sys.stderr",
            },
            "stderr": {
                "class": "logging.StreamHandler",
                "formatter": "json",
                "level": "DEBUG",
                "stream": "ext://sys.stderr",
            },
        },
        "formatters": {
            "detailed": {
                "format": "[%(name)s] %(levelname)s --- %(asctime)s --- %(message)s",
                "datefmt": "%Y-%m-%d %H:%M:%S",
            },
            "json": {"()": WithheldWordsFormatter, "fmt": "%(message)s", "datefmt": "%Y-%m-%d %H:%M:%S"},
        },
    }
)


def configure_logfire() -> None:
    logfire.configure(
        send_to_logfire="if-token-present",
        token=os.getenv("LOGFIRE_WRITE_TOKEN"),
        service_name=os.getenv("SERVICE") or None,
        environment=os.getenv("FEATURE_ENVIRONMENT") or None,
        console=False,
        distributed_tracing=False,
        advanced=logfire.AdvancedOptions(exception_callback=withhold_words_from_exception),
    )


configure_logfire()
