import base64
import datetime
import hashlib
import hmac
import json
from collections.abc import Iterator
from typing import Any

import jwt
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from fastapi import Request
from fastapi.security import HTTPAuthorizationCredentials
from pytest_mock import MockerFixture

from control_plane._testutils.deployables import a_service
from control_plane.application.ports.identity import IIdentity
from control_plane.presentation.auth.caller import caller_of
from control_plane.presentation.auth.client import audience_of, client_token
from control_plane.presentation.auth.impersonation import (
    IMPERSONATION_AUDIENCE,
    generate_impersonation_token,
    get_impersonated_user,
)
from control_plane.presentation.errors import PresentationError, PresentationErrorType
from control_plane.providers.local.provider import PROVIDER as LOCAL_PROVIDER
from control_plane.providers.registry import reset_cloud_provider, set_cloud_provider

A_SERVICE = a_service()


@pytest.fixture
def identity() -> Iterator[IIdentity]:
    set_cloud_provider(LOCAL_PROVIDER)
    yield LOCAL_PROVIDER.identity()
    reset_cloud_provider()


def _request() -> Request:
    return Request({"type": "http", "headers": []})


def _bearer(token: str, /) -> HTTPAuthorizationCredentials:
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)


def _claims(issuer: str, /, *, expires_in: datetime.timedelta | None = datetime.timedelta(minutes=5)) -> dict[str, Any]:
    now = datetime.datetime.now(datetime.UTC)
    return {
        "iss": issuer,
        "aud": IMPERSONATION_AUDIENCE,
        "iat": int(now.timestamp()),
        **({} if expires_in is None else {"exp": int((now + expires_in).timestamp())}),
        "uid": "user_1",
        "organization_id": "org_1",
        "clerk_role": "org:admin",
        "impersonating_service": A_SERVICE,
        "organization_public_metadata": {"": {}},
    }


def _the_service_identity(identity: IIdentity, /) -> str:
    return identity.service_identity(service=A_SERVICE)


async def _refusal(token: str, /) -> PresentationErrorType:
    with pytest.raises(PresentationError) as exc_info:
        await get_impersonated_user(request=_request(), token=_bearer(token))
    return exc_info.value.error_type


def _segment(value: dict[str, Any], /) -> str:
    return base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip("=")


@pytest.mark.usefixtures("identity")
async def test_a_minted_token_is_answered_as_the_user_and_remembered_as_the_caller() -> None:
    request = _request()
    token = await generate_impersonation_token(calling_service=A_SERVICE, user_id="user_1", organization_id="org_1")

    user = await get_impersonated_user(request=request, token=_bearer(token))

    assert (user.uid, user.organization_id) == ("user_1", "org_1")
    caller = caller_of(request)
    assert caller is not None and (caller.user_id, caller.organization_id) == ("user_1", "org_1")


async def test_a_minted_token_expires(identity: IIdentity) -> None:
    token = await generate_impersonation_token(calling_service=A_SERVICE, user_id="user_1", organization_id="org_1")

    claims = jwt.decode(token, options={"verify_signature": False})

    assert 0 < claims["exp"] - claims["iat"] <= 3600
    assert claims["iss"] == _the_service_identity(identity)


async def test_a_token_signed_by_an_identity_that_is_not_a_deployable_is_refused(identity: IIdentity) -> None:
    intruder = "intruder@local.invalid"
    token = await identity.sign_jwt(identity=intruder, payload=_claims(intruder))

    assert await _refusal(token) == PresentationErrorType.AUTHORIZATION_ERROR


async def test_a_token_without_an_expiry_is_refused(identity: IIdentity) -> None:
    token = await identity.sign_jwt(
        identity=_the_service_identity(identity), payload=_claims(_the_service_identity(identity), expires_in=None)
    )

    assert await _refusal(token) == PresentationErrorType.AUTHENTICATION_ERROR


async def test_an_expired_token_is_refused(identity: IIdentity) -> None:
    token = await identity.sign_jwt(
        identity=_the_service_identity(identity),
        payload=_claims(_the_service_identity(identity), expires_in=datetime.timedelta(minutes=-1)),
    )

    assert await _refusal(token) == PresentationErrorType.AUTHENTICATION_ERROR


async def test_a_client_token_is_not_an_impersonation_token(identity: IIdentity) -> None:  # noqa: ARG001
    token = await client_token(caller=A_SERVICE, called=A_SERVICE)

    assert await _refusal(token) == PresentationErrorType.AUTHENTICATION_ERROR


async def test_a_token_for_a_deployable_s_audience_is_refused(identity: IIdentity) -> None:
    token = await identity.sign_jwt(
        identity=_the_service_identity(identity),
        payload={**_claims(_the_service_identity(identity)), "aud": audience_of(A_SERVICE)},
    )

    assert await _refusal(token) == PresentationErrorType.AUTHENTICATION_ERROR


async def test_an_unsigned_token_is_refused(identity: IIdentity) -> None:
    [key_id] = await identity.verifying_keys(identity=_the_service_identity(identity))
    token = f"{_segment({'alg': 'none', 'kid': key_id, 'typ': 'JWT'})}.{_segment(_claims(_the_service_identity(identity)))}."

    assert await _refusal(token) == PresentationErrorType.AUTHENTICATION_ERROR


async def test_a_token_signed_with_the_public_key_as_a_shared_secret_is_refused(identity: IIdentity) -> None:
    [(key_id, public_key)] = (await identity.verifying_keys(identity=_the_service_identity(identity))).items()
    signing_input = f"{_segment({'alg': 'HS256', 'kid': key_id, 'typ': 'JWT'})}.{_segment(_claims(_the_service_identity(identity)))}"
    signature = hmac.new(public_key.encode(), signing_input.encode(), hashlib.sha256).digest()
    token = f"{signing_input}.{base64.urlsafe_b64encode(signature).decode().rstrip('=')}"

    assert await _refusal(token) == PresentationErrorType.AUTHENTICATION_ERROR


async def test_a_key_that_did_not_sign_the_token_is_refused(identity: IIdentity) -> None:
    [key_id] = await identity.verifying_keys(identity=_the_service_identity(identity))
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    token = jwt.encode(_claims(_the_service_identity(identity)), other_key, algorithm="RS256", headers={"kid": key_id})

    assert await _refusal(token) == PresentationErrorType.AUTHENTICATION_ERROR


async def test_a_certificate_verifies_the_token(identity: IIdentity, mocker: MockerFixture) -> None:
    signing_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    mocker.patch.object(identity, "verifying_keys", return_value={"cert-key": _certificate_pem(signing_key)})
    token = jwt.encode(
        _claims(_the_service_identity(identity)), signing_key, algorithm="RS256", headers={"kid": "cert-key"}
    )

    user = await get_impersonated_user(request=_request(), token=_bearer(token))

    assert user.uid == "user_1"


def _certificate_pem(signing_key: rsa.RSAPrivateKey, /) -> str:
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, A_SERVICE)])
    now = datetime.datetime.now(datetime.UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(signing_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .sign(signing_key, hashes.SHA256())
    )
    return certificate.public_bytes(serialization.Encoding.PEM).decode()
