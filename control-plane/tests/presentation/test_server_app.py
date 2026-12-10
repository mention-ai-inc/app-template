import json
import os
from typing import Annotated, Any

import httpx
import pytest
from fastapi import APIRouter, Depends, FastAPI
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from logfire.testing import CaptureLogfire
from pydantic import BaseModel
from pytest_mock import MockerFixture

from control_plane._testutils.sentry import CapturingTransport
from control_plane.presentation.api.app import create_server_app
from control_plane.presentation.auth.types import AuthenticatedUser

TOKEN = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ1c2VyXzEifQ.c2lnbmVkLWJ5LXRoZS10ZXN0"


class WidgetRequest(BaseModel):
    name: str


class WidgetResponse(BaseModel):
    name: str


def test_operation_ids_are_the_route_names() -> None:
    schema = __schema()

    assert schema["paths"]["/rest/widgets/widgets"]["get"]["operationId"] == "list_widgets"
    assert schema["paths"]["/rest/widgets/widgets"]["post"]["operationId"] == "create_widget"


def test_the_health_route_is_served_but_is_not_part_of_the_api_contract() -> None:
    schema = __schema()

    assert "/rest/widgets/health" not in schema["paths"]
    assert "HealthResponse" not in schema["components"]["schemas"]
    assert any(getattr(route, "path", None) == "/rest/widgets/health" for route in __app().routes)


def test_operations_carry_their_explicit_summaries_and_tags() -> None:
    schema = __schema()

    assert schema["paths"]["/rest/widgets/widgets"]["get"]["summary"] == "List widgets"
    assert schema["paths"]["/rest/widgets/widgets"]["get"]["tags"] == ["Widgets"]


def test_a_post_answers_200_and_no_validation_error_response() -> None:
    schema = __schema()

    assert list(schema["paths"]["/rest/widgets/widgets"]["post"]["responses"]) == ["200"]
    assert "HTTPValidationError" not in schema["components"]["schemas"]
    assert "ValidationError" not in schema["components"]["schemas"]


def test_bearer_authentication_is_the_security_scheme() -> None:
    schema = __schema()

    assert schema["components"]["securitySchemes"] == {"HTTPBearer": {"type": "http", "scheme": "bearer"}}
    assert schema["paths"]["/rest/widgets/widgets"]["get"]["security"] == [{"HTTPBearer": []}]


def test_the_served_schema_is_the_pinned_one() -> None:
    app = __app()

    assert app.openapi() is app.openapi()
    assert "422" not in app.openapi()["paths"]["/rest/widgets/widgets"]["post"]["responses"]


async def test_a_request_span_records_a_routes_arguments_but_not_the_callers_credentials(
    capfire: CaptureLogfire,
) -> None:
    await __post_authenticated(fails=False)

    spans = capfire.exporter.exported_spans_as_dict()
    request_span = next(span for span in spans if span["name"] == "POST /rest/widgets/noted")
    values = json.loads(request_span["attributes"]["fastapi.arguments.values"])
    assert values["body"] == {"name": "keep this"}
    assert values["user"]["uid"] == "user_1"
    assert "token" not in values["user"]
    assert set(values) == {"body", "user"}
    assert TOKEN not in json.dumps(spans, default=str)


@pytest.mark.parametrize("fails", [False, True])
async def test_an_authenticated_routes_request_log_span_and_error_report_never_carry_the_callers_token(
    mocker: MockerFixture, capfire: CaptureLogfire, sentry_transport: CapturingTransport, fails: bool
) -> None:
    request_logger = mocker.patch("control_plane.presentation.api.error_handling.logger")

    response = await __post_authenticated(fails=fails)

    assert response.status_code == (500 if fails else 200)
    logged = json.dumps([call.args for call in request_logger.mock_calls], default=str)
    assert "keep this" in logged
    assert TOKEN not in logged
    assert TOKEN not in json.dumps(capfire.exporter.exported_spans_as_dict(), default=str)
    assert bool(sentry_transport.envelopes) is fails
    assert TOKEN.encode() not in sentry_transport.sent()


@pytest.fixture(autouse=True)
def _component_environment(mocker: MockerFixture) -> None:  # pyright: ignore[reportUnusedFunction]
    mocker.patch.dict(os.environ, {"SERVICE": "widgets", "COMPONENT_TYPE": "server"})


def __schema() -> dict[str, Any]:
    return __app().openapi()


def __app() -> FastAPI:
    router = APIRouter(prefix="/widgets", tags=["Widgets"])

    @router.get("", summary="List widgets")
    async def list_widgets(
        token: Annotated[HTTPAuthorizationCredentials, Depends(HTTPBearer())],  # noqa: ARG001
    ) -> list[WidgetResponse]:
        return []

    @router.post("", summary="Create a widget")
    async def create_widget(
        body: WidgetRequest,
        token: Annotated[HTTPAuthorizationCredentials, Depends(HTTPBearer())],  # noqa: ARG001
    ) -> WidgetResponse:
        return WidgetResponse(name=body.name)

    return create_server_app(description="Widgets", routers=[router])


def __caller() -> AuthenticatedUser:
    return AuthenticatedUser.model_validate(
        {
            "token": TOKEN,
            "uid": "user_1",
            "organization_id": "org_1",
            "clerk_role": "org:member",
            "organization_public_metadata": {},
        }
    )


async def __post_authenticated(*, fails: bool) -> httpx.Response:
    router = APIRouter(prefix="/noted")

    @router.post("")
    async def note_widget(
        body: WidgetRequest,
        user: Annotated[AuthenticatedUser, Depends(__caller)],
        token: Annotated[HTTPAuthorizationCredentials, Depends(HTTPBearer())],  # noqa: ARG001
    ) -> WidgetResponse:
        if fails:
            raise RuntimeError(f"could not note {body.name} for {user.uid}")
        return WidgetResponse(name=body.name)

    app = create_server_app(description="Widgets", routers=[router])
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        return await client.post(
            "/rest/widgets/noted", json={"name": "keep this"}, headers={"Authorization": f"Bearer {TOKEN}"}
        )
