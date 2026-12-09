import pytest
from fastapi.security import HTTPAuthorizationCredentials

from control_plane.domain.value_objects.common import Service
from control_plane.presentation.auth.client import audience_of, client_of, client_token
from control_plane.presentation.errors import PresentationError, PresentationErrorType
from control_plane.providers.registry import get_cloud_provider


def _bearer(token: str, /) -> HTTPAuthorizationCredentials:
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)


async def test_an_admitted_deployable_is_answered_as_the_caller() -> None:
    client = client_of(Service.NOTES, callers=[Service.NOTES])

    token = await client_token(caller=Service.NOTES, called=Service.NOTES)

    assert await client(token=_bearer(token)) is Service.NOTES


async def test_a_token_minted_for_another_audience_is_not_authenticated() -> None:
    identity = get_cloud_provider().identity()
    token = await identity.id_token(
        identity=identity.service_identity(service=Service.NOTES), audience="https://elsewhere.invalid"
    )

    with pytest.raises(PresentationError) as exc_info:
        await client_of(Service.NOTES, callers=[Service.NOTES])(token=_bearer(token))

    assert exc_info.value.error_type == PresentationErrorType.AUTHENTICATION_ERROR


async def test_a_deployable_that_is_not_admitted_is_refused() -> None:
    identity = get_cloud_provider().identity()
    token = await identity.id_token(
        identity=identity.service_identity(service="intruder"), audience=audience_of(Service.NOTES)
    )

    with pytest.raises(PresentationError) as exc_info:
        await client_of(Service.NOTES, callers=[Service.NOTES])(token=_bearer(token))

    assert exc_info.value.error_type == PresentationErrorType.AUTHORIZATION_ERROR


async def test_a_person_token_is_not_authenticated_as_a_deployable() -> None:
    with pytest.raises(PresentationError) as exc_info:
        await client_of(Service.NOTES, callers=[Service.NOTES])(token=_bearer("not.an.identity-token"))

    assert exc_info.value.error_type == PresentationErrorType.AUTHENTICATION_ERROR
