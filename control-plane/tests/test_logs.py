import asyncio
import logging
import sys

import logfire
from logfire.testing import CaptureLogfire
from opentelemetry import context, propagate

from control_plane.logs import (
    SIMPLE_LOGGER_NAME,
    WithheldWordsFormatter,
    add_log_context,
    flush_log_context,
    init_log_context,
    init_withheld_words,
    reset_withheld_words,
    words_withheld,
)

SPOKEN = "the quarterly churn number is seventeen percent"

UNSAMPLED_BY_THE_LOAD_BALANCER = "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-00"


def test_a_request_the_load_balancer_did_not_sample_is_still_traced() -> None:
    token = context.attach(propagate.extract({"traceparent": UNSAMPLED_BY_THE_LOAD_BALANCER}))
    try:
        with logfire.span("POST /widgets") as span:
            assert span.is_recording()
    finally:
        context.detach(token)


def test_the_log_context_of_a_request_is_recorded_on_its_span(capfire: CaptureLogfire) -> None:
    with logfire.span("POST /widgets"):
        token = init_log_context()
        add_log_context(outcome="created", duration_seconds=4.2, note_id=None, tags=["a", "b"])
        flushed = flush_log_context(token=token)

    [span] = [span for span in capfire.exporter.exported_spans_as_dict() if span["name"] == "POST /widgets"]
    assert span["attributes"]["context.outcome"] == "created"
    assert span["attributes"]["context.duration_seconds"] == 4.2
    assert span["attributes"]["context.tags"] == '["a", "b"]'
    assert "context.note_id" not in span["attributes"]
    assert flushed == {"outcome": "created", "duration_seconds": 4.2, "note_id": None, "tags": ["a", "b"]}


def test_log_context_added_outside_a_request_is_dropped() -> None:
    add_log_context(outcome="stray")

    token = init_log_context()
    assert flush_log_context(token=token) == {}


async def test_concurrent_requests_keep_their_own_log_context_and_withheld_words() -> None:
    both_started = asyncio.Barrier(2)

    async def handle(outcome: str, *, withheld: bool) -> tuple[dict[str, object], bool]:
        log_token = init_log_context()
        withheld_token = init_withheld_words() if withheld else None
        try:
            add_log_context(outcome=outcome)
            await both_started.wait()
            return flush_log_context(token=log_token), words_withheld()
        finally:
            if withheld_token is not None:
                reset_withheld_words(token=withheld_token)

    first, second = await asyncio.gather(
        asyncio.create_task(handle("first", withheld=True)), asyncio.create_task(handle("second", withheld=False))
    )

    assert first == ({"outcome": "first"}, True)
    assert second == ({"outcome": "second"}, False)
    assert not words_withheld()


def test_a_handled_failure_is_logged_with_its_traceback() -> None:
    message = _formatted_failure()

    assert "Traceback (most recent call last):" in message
    assert f"RuntimeError: {SPOKEN}" in message


def test_a_handled_failure_while_words_are_withheld_keeps_its_traceback_and_withholds_its_message() -> None:
    token = init_withheld_words()
    try:
        message = _formatted_failure()
    finally:
        reset_withheld_words(token=token)

    assert "Traceback (most recent call last):" in message
    assert "RuntimeError: [withheld]" in message
    assert SPOKEN not in message


def _formatted_failure() -> str:
    try:
        raise RuntimeError(SPOKEN)
    except RuntimeError:
        record = logging.LogRecord(
            SIMPLE_LOGGER_NAME, logging.ERROR, __file__, 1, "Request could not be answered", None, sys.exc_info()
        )
    return WithheldWordsFormatter(fmt="%(message)s").format(record)
