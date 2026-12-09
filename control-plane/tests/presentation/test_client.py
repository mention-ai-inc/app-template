from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import Request
from fastapi.security import HTTPAuthorizationCredentials
from pytest_mock import MockerFixture

from control_plane.application.ports.identity import IIdentity
from control_plane.domain.value_objects.common import Service
from control_plane.presentation.auth.caller import deployable_caller_of
from control_plane.presentation.auth.client import audience_of, client_of, client_token
from control_plane.presentation.auth.impersonation import generate_impersonation_token
from control_plane.presentation.errors import PresentationError, PresentationErrorType
from control_plane.providers.local.provider import PROVIDER as LOCAL_PROVIDER
from control_plane.providers.registry import reset_cloud_provider, set_cloud_provider


@pytest.fixture
def identity() -> Iterator[IIdentity]:
    set_cloud_provider(LOCAL_PROVIDER)
    yield LOCAL_PROVIDER.identity()
    reset_cloud_provider()


def _request() -> Request:
    return Request({"type": "http", "headers": []})


def _bearer(token: str, /) -> HTTPAuthorizationCredentials:
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)


def _claims(*, issuer: str, audience: str, expires_in: timedelta = timedelta(minutes=5)) -> dict[str, Any]:
    now = datetime.now(UTC)
    return {"iss": issuer, "aud": audience, "iat": int(now.timestamp()), "exp": int((now + expires_in).timestamp())}


async def _signed_by_notes(identity: IIdentity, payload: dict[str, Any], /) -> str:
    return await identity.sign_jwt(identity=identity.service_identity(service=Service.NOTES), payload=payload)


@pytest.mark.usefixtures("identity")
async def test_an_admitted_deployable_is_answered_as_the_caller_and_remembered() -> None:
    request = _request()
    token = await client_token(caller=Service.NOTES, called=Service.NOTES)

    caller = await client_of(Service.NOTES, callers=[Service.NOTES])(request=request, token=_bearer(token))

    assert caller is Service.NOTES
    assert deployable_caller_of(request) is Service.NOTES


async def test_a_token_for_another_audience_is_not_authenticated(identity: IIdentity) -> None:
    token = await _signed_by_notes(
        identity,
        _claims(issuer=identity.service_identity(service=Service.NOTES), audience="https://elsewhere.invalid"),
    )

    with pytest.raises(PresentationError) as exc_info:
        await client_of(Service.NOTES, callers=[Service.NOTES])(request=_request(), token=_bearer(token))

    assert exc_info.value.error_type == PresentationErrorType.AUTHENTICATION_ERROR


@pytest.mark.usefixtures("identity")
async def test_an_impersonation_token_is_not_a_client_token() -> None:
    token = await generate_impersonation_token(calling_service=Service.NOTES, user_id="user_1", organization_id="org_1")

    with pytest.raises(PresentationError) as exc_info:
        await client_of(Service.NOTES, callers=[Service.NOTES])(request=_request(), token=_bearer(token))

    assert exc_info.value.error_type == PresentationErrorType.AUTHENTICATION_ERROR


async def test_an_expired_token_is_not_authenticated(identity: IIdentity) -> None:
    token = await _signed_by_notes(
        identity,
        _claims(
            issuer=identity.service_identity(service=Service.NOTES),
            audience=audience_of(Service.NOTES),
            expires_in=timedelta(minutes=-1),
        ),
    )

    with pytest.raises(PresentationError) as exc_info:
        await client_of(Service.NOTES, callers=[Service.NOTES])(request=_request(), token=_bearer(token))

    assert exc_info.value.error_type == PresentationErrorType.AUTHENTICATION_ERROR


async def test_a_token_signed_by_another_key_is_not_authenticated(identity: IIdentity) -> None:
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    [key_id] = await identity.verifying_keys(identity=identity.service_identity(service=Service.NOTES))
    token = jwt.encode(
        _claims(issuer=identity.service_identity(service=Service.NOTES), audience=audience_of(Service.NOTES)),
        other_key,
        algorithm="RS256",
        headers={"kid": key_id},
    )

    with pytest.raises(PresentationError) as exc_info:
        await client_of(Service.NOTES, callers=[Service.NOTES])(request=_request(), token=_bearer(token))

    assert exc_info.value.error_type == PresentationErrorType.AUTHENTICATION_ERROR


async def test_an_issuer_that_is_not_an_admitted_caller_is_refused_before_any_key_is_fetched(
    identity: IIdentity, mocker: MockerFixture
) -> None:
    intruder = "intruder@elsewhere.invalid"
    token = await identity.sign_jwt(
        identity=intruder, payload=_claims(issuer=intruder, audience=audience_of(Service.NOTES))
    )
    verifying_keys = mocker.spy(identity, "verifying_keys")

    with pytest.raises(PresentationError) as exc_info:
        await client_of(Service.NOTES, callers=[Service.NOTES])(request=_request(), token=_bearer(token))

    assert exc_info.value.error_type == PresentationErrorType.AUTHORIZATION_ERROR
    verifying_keys.assert_not_called()


@pytest.mark.usefixtures("identity")
async def test_something_that_is_not_a_token_is_not_authenticated() -> None:
    with pytest.raises(PresentationError) as exc_info:
        await client_of(Service.NOTES, callers=[Service.NOTES])(request=_request(), token=_bearer("not-a-token"))

    assert exc_info.value.error_type == PresentationErrorType.AUTHENTICATION_ERROR
