import os
from unittest.mock import MagicMock

import httpx
import jwt
import pytest
import sentry_sdk
from fastapi import APIRouter, Depends, FastAPI, Request
from pytest_mock import MockerFixture

from control_plane._testutils.deployables import a_service
from control_plane.application.errors import ApplicationError, ApplicationErrorType
from control_plane.domain.errors import DomainError, DomainErrorType
from control_plane.domain.value_objects.users import OrganizationID, UserID
from control_plane.presentation.api.error_handling import (
    ExceptionHandlingRoute,
    ExceptionTranslation,
    register_exception_translator,
)
from control_plane.presentation.auth.caller import remember_caller
from control_plane.presentation.errors import PresentationError, PresentationErrorType

A_SERVICE = a_service()


@pytest.fixture(autouse=True)
def _component_environment(mocker: MockerFixture) -> None:  # pyright: ignore[reportUnusedFunction]
    mocker.patch.dict(
        os.environ, {"SERVICE": A_SERVICE, "COMPONENT_TYPE": "server", "COMPONENT_NAME": f"server-{A_SERVICE}"}
    )


async def test_domain_quota_error_is_not_captured_by_sentry(mocker: MockerFixture) -> None:
    capture = __patch_capture(mocker)

    response = await __request(error=DomainError(error_type=DomainErrorType.QUOTA_ERROR, message="Quota exhausted."))

    assert response.status_code == 429
    assert capture.call_count == 0


async def test_presentation_quota_error_is_not_captured_by_sentry(mocker: MockerFixture) -> None:
    capture = __patch_capture(mocker)

    response = await __request(
        error=PresentationError(
            error_type=PresentationErrorType.QUOTA_ERROR,
            message="Organization org_1 has exhausted its quota.",
        )
    )

    assert response.status_code == 429
    assert capture.call_count == 0


async def test_a_duplicate_message_is_acknowledged_and_not_captured_by_sentry(mocker: MockerFixture) -> None:
    capture = __patch_capture(mocker)

    response = await __request(
        error=ApplicationError(
            error_type=ApplicationErrorType.DUPLICATE_MESSAGE,
            message="Duplicate message detected. Event ID: event_1",
            public_message="Message already processed",
        )
    )

    assert response.status_code == 200
    assert response.json() == {"detail": "Message already processed"}
    assert capture.call_count == 0


class UpstreamThrottled(Exception):
    pass


def __translate_upstream_throttling(exception: Exception, /) -> ExceptionTranslation | None:
    if isinstance(exception, UpstreamThrottled):
        return 429, "Upstream throttled.", str(exception)
    return None


async def test_a_registered_translator_decides_the_status_and_is_captured_by_sentry(mocker: MockerFixture) -> None:
    capture = __patch_capture(mocker)
    register_exception_translator(__translate_upstream_throttling)

    response = await __request(error=UpstreamThrottled("slow down"))

    assert response.status_code == 429
    assert response.json() == {"detail": "Upstream throttled."}
    assert capture.call_count == 1


async def test_unexpected_error_is_captured_by_sentry(mocker: MockerFixture) -> None:
    capture = __patch_capture(mocker)

    response = await __request(error=RuntimeError("boom"))

    assert response.status_code == 500
    assert capture.call_count == 1


async def test_a_refusal_after_authentication_is_audited_for_the_organization_the_caller_acts_for(
    mocker: MockerFixture,
) -> None:
    record = mocker.patch("control_plane.presentation.api.error_handling.record_audit_best_effort")

    response = await __acting_request(acts_for=__ACTING_ORGANIZATION)

    assert response.status_code == 403
    assert [call.kwargs["organization_id"] for call in record.call_args_list] == [__ACTING_ORGANIZATION]


async def test_a_refusal_before_authentication_is_audited_for_the_organization_the_token_names(
    mocker: MockerFixture,
) -> None:
    record = mocker.patch("control_plane.presentation.api.error_handling.record_audit_best_effort")

    response = await __acting_request(acts_for=None)

    assert response.status_code == 403
    assert [call.kwargs["organization_id"] for call in record.call_args_list] == [__TOKEN_ORGANIZATION]


@pytest.mark.parametrize("body", [b"eyJub3RlX2lkIjogIm5vdGVfMSJ9", b"[]", b'{"message": "text"}'])
async def test_a_listener_answers_a_body_that_carries_no_attributes(mocker: MockerFixture, body: bytes) -> None:
    mocker.patch.dict(os.environ, {"COMPONENT_TYPE": "listener", "COMPONENT_NAME": f"listener-{A_SERVICE}"})

    async def endpoint() -> dict[str, str]:
        return {}

    router = APIRouter(route_class=ExceptionHandlingRoute)
    router.add_api_route("/events/summarize_note", endpoint, methods=["POST"])
    app = FastAPI()
    app.include_router(router)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/events/summarize_note", content=body)

    assert response.status_code == 200


__TOKEN_ORGANIZATION = OrganizationID("org_token")
__ACTING_ORGANIZATION = OrganizationID("org_acting")


async def __acting_request(*, acts_for: OrganizationID | None) -> httpx.Response:
    async def authenticated(request: Request) -> None:
        if acts_for is not None:
            remember_caller(request, user_id=UserID("user_ada"), organization_id=acts_for)
        raise PresentationError(error_type=PresentationErrorType.AUTHORIZATION_ERROR, message="admin only")

    async def endpoint() -> dict[str, str]:
        return {}

    router = APIRouter(route_class=ExceptionHandlingRoute)
    router.add_api_route("/acting", endpoint, methods=["GET"], dependencies=[Depends(authenticated)])
    app = FastAPI()
    app.include_router(router)
    token = jwt.encode(
        {"sub": "user_ada", "org_id": __TOKEN_ORGANIZATION}, "a-test-signing-secret-of-32-bytes", algorithm="HS256"
    )

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        return await client.get("/acting", headers={"Authorization": f"Bearer {token}"})


def __patch_capture(mocker: MockerFixture) -> MagicMock:
    return mocker.patch.object(sentry_sdk, "capture_exception")


async def __request(*, error: Exception) -> httpx.Response:
    async def endpoint() -> None:
        raise error

    router = APIRouter(route_class=ExceptionHandlingRoute)
    router.add_api_route("/boom", endpoint, methods=["GET"])
    app = FastAPI()
    app.include_router(router)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        return await client.get("/boom")
