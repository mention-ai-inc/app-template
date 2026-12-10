from unittest.mock import AsyncMock

from fastapi.security import HTTPAuthorizationCredentials
from pytest_mock import MockerFixture
from starlette.requests import Request

from control_plane._testutils.cache import FakeAsyncCache
from control_plane._testutils.users_client import FakeUsersClient
from control_plane.domain.value_objects.users import OrganizationID, UserID
from control_plane.infrastructure.users import ClerkRole
from control_plane.presentation.auth.caller import AuthenticatedCaller, caller_of
from control_plane.presentation.auth.types import AuthenticatedUser
from library.presentation.auth.user import get_user


async def test_a_resolved_user_is_remembered_as_the_caller_of_the_request(mocker: MockerFixture) -> None:
    user = AuthenticatedUser.model_validate(
        {
            "token": "token",
            "uid": "user_ada",
            "organization_id": "org_example",
            "clerk_role": ClerkRole.MEMBER,
            "organization_public_metadata": {},
        }
    )
    mocker.patch("library.presentation.auth.user.get_direct_user", AsyncMock(return_value=user))
    request = Request({"type": "http", "method": "GET", "path_params": {}, "headers": []})

    await get_user(
        request=request,
        token=HTTPAuthorizationCredentials(scheme="Bearer", credentials="token"),
        users_client=FakeUsersClient(),
        cache=FakeAsyncCache(),
    )

    assert caller_of(request) == AuthenticatedCaller(
        user_id=UserID("user_ada"), organization_id=OrganizationID("org_example")
    )
