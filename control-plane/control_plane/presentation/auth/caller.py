from dataclasses import dataclass

from fastapi import Request

from control_plane.domain.value_objects.users import OrganizationID, UserID

CALLER_ATTRIBUTE = "authenticated_caller"


@dataclass(frozen=True)
class AuthenticatedCaller:
    user_id: UserID
    organization_id: OrganizationID


def remember_caller(request: Request, /, *, user_id: UserID, organization_id: OrganizationID) -> None:
    setattr(request.state, CALLER_ATTRIBUTE, AuthenticatedCaller(user_id=user_id, organization_id=organization_id))


def caller_of(request: Request, /) -> AuthenticatedCaller | None:
    return getattr(request.state, CALLER_ATTRIBUTE, None)
