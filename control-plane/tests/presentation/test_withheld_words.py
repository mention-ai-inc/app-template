import asyncio
import json
import os
from typing import Any
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi import APIRouter, FastAPI
from logfire.testing import CaptureLogfire
from pydantic import BaseModel
from pytest_mock import MockerFixture

from control_plane._testutils.deployables import a_service
from control_plane._testutils.sentry import CapturingTransport
from control_plane.logs import WITHHELD_WORDS, add_log_context
from control_plane.presentation.api.app import (
    Entrypoint,
    create_server_app,
    executor,
    executor_pool,
    listener,
    listener_pool,
    trigger,
    trigger_pool,
    withholding_words,
)
from control_plane.presentation.withheld_words import (
    WITHHELD_WORDS_EXTENSION,
    declares_withheld_words,
    withheld_words,
)
from control_plane.providers.local.messaging import LocalEventBus

A_SERVICE = a_service()

SPOKEN = "the quarterly churn number is seventeen percent"


class Line(BaseModel):
    text: str
    spoken_at_seconds: int


@pytest.fixture(autouse=True)
def _component_environment(mocker: MockerFixture) -> None:  # pyright: ignore[reportUnusedFunction]
    mocker.patch.dict(
        os.environ, {"SERVICE": A_SERVICE, "COMPONENT_TYPE": "server", "COMPONENT_NAME": f"server-{A_SERVICE}"}
    )


@pytest.fixture(autouse=True)
def _command_results_go_to_the_in_memory_bus() -> None:  # pyright: ignore[reportUnusedFunction]
    LocalEventBus.clear()


def test_the_marker_composes_with_other_openapi_extensions() -> None:
    openapi_extra = {"x-other": {"name": "note_line"}, **withheld_words()}

    assert declares_withheld_words(openapi_extra)
    assert openapi_extra["x-other"] == {"name": "note_line"}
    assert not declares_withheld_words(None)


def test_a_marked_route_carries_the_extension_in_its_schema() -> None:
    schema = __app(withheld=True).openapi()

    assert schema["paths"]["/lines"]["post"][WITHHELD_WORDS_EXTENSION] is True


async def test_a_marked_route_logs_a_placeholder_instead_of_its_body(mocker: MockerFixture) -> None:
    request_logger = __patch_request_logger(mocker)

    response = await __post(app=__app(withheld=True), body={"text": SPOKEN, "spoken_at_seconds": 3})

    assert response.status_code == 200
    [logged] = __logged(request_logger.info)
    assert SPOKEN not in json.dumps(logged)
    assert logged["request_body"] == WITHHELD_WORDS
    assert logged["httpRequest"]["status"] == 200
    assert logged["context"] == {"spoken_at_seconds": 3}


async def test_an_unmarked_route_still_logs_its_body(mocker: MockerFixture) -> None:
    request_logger = __patch_request_logger(mocker)

    await __post(app=__app(withheld=False), body={"text": SPOKEN, "spoken_at_seconds": 3})

    [logged] = __logged(request_logger.info)
    assert json.loads(logged["request_body"]) == {"text": SPOKEN, "spoken_at_seconds": 3}


async def test_a_marked_route_logs_which_fields_failed_validation_but_not_their_values(mocker: MockerFixture) -> None:
    request_logger = __patch_request_logger(mocker)

    response = await __post(app=__app(withheld=True), body={"text": SPOKEN, "spoken_at_seconds": SPOKEN})

    assert response.status_code == 422
    [logged] = __logged(request_logger.error)
    assert SPOKEN not in json.dumps(logged)
    assert json.loads(logged["message"]) == [{"loc": ["body", "spoken_at_seconds"], "type": "int_parsing"}]


async def test_a_marked_route_logs_the_type_and_frames_of_an_unexpected_error_but_not_its_message(
    mocker: MockerFixture,
) -> None:
    request_logger = __patch_request_logger(mocker)

    response = await __post(app=__app(withheld=True, fails=True), body={"text": SPOKEN, "spoken_at_seconds": 3})

    assert response.status_code == 500
    [logged] = __logged(request_logger.error)
    assert SPOKEN not in json.dumps(logged)
    assert logged["message"].startswith("RuntimeError\n")
    assert "receive_line" in logged["message"]
    assert logged["status_code"] == 500


async def test_an_unmarked_route_still_logs_the_message_of_an_unexpected_error(mocker: MockerFixture) -> None:
    request_logger = __patch_request_logger(mocker)

    await __post(app=__app(withheld=False, fails=True), body={"text": SPOKEN, "spoken_at_seconds": 3})

    [logged] = __logged(request_logger.error)
    assert SPOKEN in logged["message"]


async def test_a_marked_route_sends_sentry_its_error_without_words_or_frame_locals(
    sentry_transport: CapturingTransport,
) -> None:
    response = await __post(app=__app(withheld=True, fails=True), body={"text": SPOKEN, "spoken_at_seconds": 3})

    assert response.status_code == 500
    sent = sentry_transport.sent()
    assert b"RuntimeError" in sent
    assert b"receive_line" in sent
    assert SPOKEN.encode() not in sent
    assert b'"vars"' not in sent


async def test_an_unmarked_route_still_sends_sentry_its_error_message(sentry_transport: CapturingTransport) -> None:
    await __post(app=__app(withheld=False, fails=True), body={"text": SPOKEN, "spoken_at_seconds": 3})

    assert SPOKEN.encode() in sentry_transport.sent()


@pytest.mark.parametrize(
    ("body", "fails"),
    [
        ({"text": SPOKEN, "spoken_at_seconds": 3}, False),
        ({"text": SPOKEN, "spoken_at_seconds": SPOKEN}, False),
        ({"text": SPOKEN, "spoken_at_seconds": 3}, True),
    ],
)
async def test_a_marked_route_records_no_words_on_its_spans(
    capfire: CaptureLogfire, body: dict[str, Any], fails: bool
) -> None:
    await __post(app=__app(withheld=True, fails=fails), body=body)

    spans = capfire.exporter.exported_spans_as_dict()
    assert __request_span(spans)
    assert SPOKEN not in json.dumps(spans, default=str)


async def test_a_marked_route_records_the_type_of_an_unexpected_error_on_its_request_span(
    capfire: CaptureLogfire,
) -> None:
    await __post(app=__app(withheld=True, fails=True), body={"text": SPOKEN, "spoken_at_seconds": 3})

    spans = capfire.exporter.exported_spans_as_dict()
    assert any(span["attributes"].get("withheld_exception_type") == "RuntimeError" for span in spans)


async def test_an_unmarked_route_still_records_its_arguments_on_its_spans(capfire: CaptureLogfire) -> None:
    await __post(app=__app(withheld=False), body={"text": SPOKEN, "spoken_at_seconds": 3})

    assert SPOKEN in json.dumps(capfire.exporter.exported_spans_as_dict(), default=str)


async def test_the_log_context_of_a_request_is_recorded_on_its_request_span(capfire: CaptureLogfire) -> None:
    await __post(app=__app(withheld=True), body={"text": SPOKEN, "spoken_at_seconds": 3})

    request_span = __request_span(capfire.exporter.exported_spans_as_dict())
    assert request_span["attributes"]["context.spoken_at_seconds"] == 3


@pytest.mark.parametrize("fails", [False, True])
async def test_a_marked_routes_body_appears_in_no_log_line_span_or_error_report(
    mocker: MockerFixture, capfire: CaptureLogfire, sentry_transport: CapturingTransport, fails: bool
) -> None:
    request_logger = __patch_request_logger(mocker)

    await __post(app=__app(withheld=True, fails=fails), body={"text": SPOKEN, "spoken_at_seconds": 3})

    assert request_logger.mock_calls
    assert SPOKEN not in json.dumps([call.args for call in request_logger.mock_calls], default=str)
    assert SPOKEN not in json.dumps(capfire.exporter.exported_spans_as_dict(), default=str)
    assert bool(sentry_transport.envelopes) is fails
    assert SPOKEN.encode() not in sentry_transport.sent()


async def test_concurrent_marked_and_unmarked_requests_do_not_share_withheld_words(mocker: MockerFixture) -> None:
    request_logger = __patch_request_logger(mocker)
    both_arrived = asyncio.Barrier(2)

    async def receive_line(line: Line) -> dict[str, Any]:
        add_log_context(spoken_at_seconds=line.spoken_at_seconds)
        await both_arrived.wait()
        return {"spoken_at_seconds": line.spoken_at_seconds}

    router = APIRouter()
    router.add_api_route("/marked", receive_line, methods=["POST"], openapi_extra=withheld_words())
    router.add_api_route("/unmarked", receive_line, methods=["POST"])
    app = create_server_app(description="", routers=[router], prefix="")

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        await asyncio.gather(
            client.post("/marked", json={"text": SPOKEN, "spoken_at_seconds": 1}),
            client.post("/unmarked", json={"text": SPOKEN, "spoken_at_seconds": 2}),
        )

    logged = {entry["context"]["spoken_at_seconds"]: entry for entry in __logged(request_logger.info)}
    assert logged[1]["request_body"] == WITHHELD_WORDS
    assert json.loads(logged[2]["request_body"]) == {"text": SPOKEN, "spoken_at_seconds": 2}


@pytest.mark.parametrize("withheld", [True, False])
async def test_a_marked_pool_entrypoint_keeps_the_words_it_loaded_out_of_logs_and_error_reports(
    mocker: MockerFixture, sentry_transport: CapturingTransport, withheld: bool
) -> None:
    request_logger = __patch_request_logger(mocker)

    async def handle() -> None:
        raise RuntimeError(f"could not read the note: {SPOKEN}")

    def marked(entrypoint: Entrypoint, /) -> Entrypoint:
        return withholding_words(entrypoint) if withheld else entrypoint

    pools = {
        ("executor", "/commands/summarize_note?command_id=c1"): executor_pool(
            {"summarize_note": marked(executor(handle))}
        ),
        ("listener", "/events/on_note_created"): listener_pool({"on_note_created": marked(listener(handle))}),
        ("trigger", "/triggers/purge_widgets"): trigger_pool({"purge_widgets": marked(trigger(handle))}),
    }
    for (component_type, path), pool in pools.items():
        mocker.patch.dict(os.environ, {"COMPONENT_TYPE": component_type})
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=pool), base_url="http://test") as client:
            response = await client.post(path, headers={"x-invoking-service": A_SERVICE}, json={"message": {}})
        assert response.status_code == 500

    logged = json.dumps([call.args for call in request_logger.mock_calls], default=str)
    assert sentry_transport.envelopes
    assert (SPOKEN in logged) is not withheld
    assert (SPOKEN.encode() in sentry_transport.sent()) is not withheld


def __router(*, withheld: bool, fails: bool) -> APIRouter:
    async def receive_line(line: Line) -> dict[str, Any]:
        add_log_context(spoken_at_seconds=line.spoken_at_seconds)
        if fails:
            raise RuntimeError(f"could not parse {line.text}")
        return {"spoken_at_seconds": line.spoken_at_seconds}

    router = APIRouter()
    router.add_api_route("/lines", receive_line, methods=["POST"], openapi_extra=withheld_words() if withheld else None)
    return router


def __app(*, withheld: bool, fails: bool = False) -> FastAPI:
    return create_server_app(description="", routers=[__router(withheld=withheld, fails=fails)], prefix="")


async def __post(*, app: FastAPI, body: dict[str, Any]) -> httpx.Response:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        return await client.post("/lines", json=body)


def __request_span(spans: list[dict[str, Any]], /) -> dict[str, Any]:
    return next(span for span in spans if span["name"] == "POST /lines")


def __patch_request_logger(mocker: MockerFixture) -> MagicMock:
    return mocker.patch("control_plane.presentation.api.error_handling.logger")


def __logged(method: MagicMock) -> list[dict[str, Any]]:
    return [json.loads(call.args[-1]) for call in method.call_args_list]
