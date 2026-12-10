import base64
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.security import HTTPAuthorizationCredentials

from control_plane.application.audit.context import flush_audit_context, get_actor, init_audit_context
from control_plane.domain.audit.actor import AuditActor, AuditActorType
from control_plane.domain.value_objects.users import UserID
from control_plane.presentation.auth.types import SignedInPerson
from control_plane.presentation.errors import PresentationError, PresentationErrorType
from library.presentation.auth import direct
from library.presentation.auth.direct import get_person_from_token
from library.presentation.auth.user import get_signed_in_person

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
USER_ID = UserID("user_ada")


@pytest.fixture(autouse=True)
def _clerk_instance(monkeypatch: pytest.MonkeyPatch) -> Generator[None]:  # pyright: ignore[reportUnusedFunction]
    numbers = KEY.public_key().public_numbers()
    jwk = {"n": base64url(numbers.n), "e": base64url(numbers.e)}
    monkeypatch.setattr(direct, "__get_jwks", lambda: jwk)
    token = init_audit_context()
    yield
    flush_audit_context(token=token)


def base64url(number: int, /) -> str:
    return base64.urlsafe_b64encode(number.to_bytes((number.bit_length() + 7) // 8, "big")).decode().rstrip("=")


def signed(
    claims: dict[str, Any], /, *, expires_in: timedelta = timedelta(minutes=5), key: rsa.RSAPrivateKey = KEY
) -> str:
    now = datetime.now(UTC)
    return jwt.encode({**claims, "iat": now, "exp": now + expires_in}, key, algorithm="RS256")


def test_a_person_is_read_from_a_session_token_without_an_active_organization() -> None:
    token = signed({"uid": USER_ID, "organization_id": None, "organization_public_metadata": None})

    assert get_person_from_token(token) == SignedInPerson(person_id=USER_ID)


def test_a_person_is_read_from_a_session_token_with_an_active_organization() -> None:
    token = signed({"uid": USER_ID, "organization_id": "org_example", "organization_public_metadata": {}})

    assert get_person_from_token(token).person_id == USER_ID


def test_a_person_is_refused_for_an_oauth_token() -> None:
    with pytest.raises(PresentationError) as error:
        get_person_from_token(signed({"sub": USER_ID}))

    assert error.value.error_type == PresentationErrorType.AUTHENTICATION_ERROR


def test_a_person_is_refused_for_a_token_signed_by_another_key() -> None:
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    with pytest.raises(PresentationError):
        get_person_from_token(signed({"uid": USER_ID}, key=other))


def test_a_person_is_refused_for_an_expired_token() -> None:
    with pytest.raises(PresentationError):
        get_person_from_token(signed({"uid": USER_ID}, expires_in=timedelta(seconds=-1)))


async def test_the_signed_in_person_is_the_audit_actor() -> None:
    credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials=signed({"uid": USER_ID}))

    person = await get_signed_in_person(credentials)

    assert person == SignedInPerson(person_id=USER_ID)
    assert get_actor() == AuditActor(
        actor_type=AuditActorType.USER, actor_id=USER_ID, actor_email=None, actor_role=None, impersonated_by=None
    )
