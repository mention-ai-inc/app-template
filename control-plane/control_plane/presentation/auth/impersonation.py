import logging
import os
from datetime import UTC, datetime, timedelta

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from control_plane.conventions import DOMAIN
from control_plane.domain.value_objects.common import App, Service
from control_plane.infrastructure.users import ClerkRole
from control_plane.logs import SIMPLE_LOGGER_NAME
from control_plane.presentation.auth.caller import remember_caller
from control_plane.presentation.auth.client import deployables_by_identity
from control_plane.presentation.auth.tokens import verified_identity_claims
from control_plane.presentation.auth.types import AuthenticatedUser
from control_plane.presentation.errors import PresentationError, PresentationErrorType
from control_plane.providers.registry import get_cloud_provider

logger = logging.getLogger(SIMPLE_LOGGER_NAME)

IMPERSONATION_AUDIENCE = f"{DOMAIN}/impersonation"
IMPERSONATION_TOKEN_LIFETIME = timedelta(minutes=15)


async def generate_impersonation_token(*, calling_service: str, user_id: str, organization_id: str) -> str:
    identity = get_cloud_provider().identity()
    service_identity = identity.service_identity(service=calling_service)
    issued_at = datetime.now(UTC)
    return await identity.sign_jwt(
        identity=service_identity,
        payload={
            "iss": service_identity,
            "aud": IMPERSONATION_AUDIENCE,
            "iat": int(issued_at.timestamp()),
            "exp": int((issued_at + IMPERSONATION_TOKEN_LIFETIME).timestamp()),
            "uid": user_id,
            "organization_id": organization_id,
            "clerk_role": ClerkRole.ADMIN,
            "impersonating_service": calling_service,
            "organization_public_metadata": {os.getenv("FEATURE_ENVIRONMENT", ""): {}},
        },
    )


async def get_impersonated_user(
    *, request: Request, token: HTTPAuthorizationCredentials = Depends(HTTPBearer())
) -> AuthenticatedUser:
    decoded_token = await verified_identity_claims(
        token.credentials, issuers=deployables_by_identity([*Service, *App]), audience=IMPERSONATION_AUDIENCE
    )
    try:
        user = AuthenticatedUser.model_validate({**decoded_token, "token": token.credentials})
    except Exception as error:
        raise PresentationError(
            error_type=PresentationErrorType.AUTHENTICATION_ERROR, message=str(error), public_message="Invalid token"
        )
    remember_caller(request, user_id=user.uid, organization_id=user.organization_id)
    return user
