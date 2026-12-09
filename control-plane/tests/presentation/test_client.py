from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import MagicMock

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.security import HTTPAuthorizationCredentials
from pytest_mock import MockerFixture

from control_plane.domain.value_objects.common import Service
from control_plane.presentation.auth.client import audience_of, client_of, client_token
from control_plane.presentation.errors import PresentationError, PresentationErrorType

KEY_ID = "the-only-key"


@pytest.fixture(scope="module")
def signing_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def identity(mocker: MockerFixture, signing_key: rsa.RSAPrivateKey) -> MagicMock:
    identity = mocker.MagicMock()
    identity.service_identity.side_effect = _service_identity
    identity.verifying_keys = mocker.AsyncMock(return_value={KEY_ID: _public_key_pem(signing_key)})

    async def sign_jwt(*, identity: str, payload: dict[str, Any]) -> str:  # noqa: ARG001
        return _signed(signing_key, payload)

    identity.sign_jwt.side_effect = sign_jwt
    for module in ("client", "tokens"):
        provider = mocker.patch(f"control_plane.presentation.auth.{module}.get_cloud_provider")
        provider.return_value.identity.return_value = identity
    return identity


def _service_identity(*, service: str) -> str:
    return f"{service}-s@deployables.invalid"


def _public_key_pem(signing_key: rsa.RSAPrivateKey) -> str:
    return (
        signing_key.public_key()
        .public_bytes(encoding=serialization.Encoding.PEM, format=serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode()
    )


def _signed(signing_key: rsa.RSAPrivateKey, payload: dict[str, Any], /) -> str:
    private_pem = signing_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode()
    return jwt.encode(payload, private_pem, algorithm="RS256", headers={"kid": KEY_ID})


def _bearer(token: str, /) -> HTTPAuthorizationCredentials:
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)


def _claims(*, issuer: str, audience: str, expires_in: timedelta = timedelta(minutes=5)) -> dict[str, Any]:
    now = datetime.now(UTC)
    return {"iss": issuer, "aud": audience, "iat": int(now.timestamp()), "exp": int((now + expires_in).timestamp())}


@pytest.mark.usefixtures("identity")
async def test_an_admitted_deployable_is_answered_as_the_caller() -> None:
    token = await client_token(caller=Service.NOTES, called=Service.NOTES)

    assert await client_of(Service.NOTES, callers=[Service.NOTES])(token=_bearer(token)) is Service.NOTES


async def test_a_token_for_another_audience_is_not_authenticated(
    identity: MagicMock, signing_key: rsa.RSAPrivateKey
) -> None:
    token = _signed(
        signing_key,
        _claims(issuer=identity.service_identity(service=Service.NOTES), audience="https://elsewhere.invalid"),
    )

    with pytest.raises(PresentationError) as exc_info:
        await client_of(Service.NOTES, callers=[Service.NOTES])(token=_bearer(token))

    assert exc_info.value.error_type == PresentationErrorType.AUTHENTICATION_ERROR


async def test_an_expired_token_is_not_authenticated(identity: MagicMock, signing_key: rsa.RSAPrivateKey) -> None:
    token = _signed(
        signing_key,
        _claims(
            issuer=identity.service_identity(service=Service.NOTES),
            audience=audience_of(Service.NOTES),
            expires_in=timedelta(minutes=-1),
        ),
    )

    with pytest.raises(PresentationError) as exc_info:
        await client_of(Service.NOTES, callers=[Service.NOTES])(token=_bearer(token))

    assert exc_info.value.error_type == PresentationErrorType.AUTHENTICATION_ERROR


async def test_a_token_signed_by_another_key_is_not_authenticated(identity: MagicMock) -> None:
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    token = _signed(
        other_key,
        _claims(issuer=identity.service_identity(service=Service.NOTES), audience=audience_of(Service.NOTES)),
    )

    with pytest.raises(PresentationError) as exc_info:
        await client_of(Service.NOTES, callers=[Service.NOTES])(token=_bearer(token))

    assert exc_info.value.error_type == PresentationErrorType.AUTHENTICATION_ERROR


async def test_an_issuer_that_is_not_an_admitted_caller_is_refused_before_any_key_is_fetched(
    identity: MagicMock, signing_key: rsa.RSAPrivateKey
) -> None:
    token = _signed(signing_key, _claims(issuer="intruder@elsewhere.invalid", audience=audience_of(Service.NOTES)))

    with pytest.raises(PresentationError) as exc_info:
        await client_of(Service.NOTES, callers=[Service.NOTES])(token=_bearer(token))

    assert exc_info.value.error_type == PresentationErrorType.AUTHORIZATION_ERROR
    identity.verifying_keys.assert_not_called()


@pytest.mark.usefixtures("identity")
async def test_something_that_is_not_a_token_is_not_authenticated() -> None:
    with pytest.raises(PresentationError) as exc_info:
        await client_of(Service.NOTES, callers=[Service.NOTES])(token=_bearer("not-a-token"))

    assert exc_info.value.error_type == PresentationErrorType.AUTHENTICATION_ERROR
