import logging
import os

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from control_plane.infrastructure.users import ClerkRole
from control_plane.logs import SIMPLE_LOGGER_NAME
from control_plane.presentation.auth.tokens import verified_identity_claims
from control_plane.presentation.auth.types import AuthenticatedUser
from control_plane.presentation.errors import PresentationError, PresentationErrorType
from control_plane.providers.registry import get_cloud_provider

logger = logging.getLogger(SIMPLE_LOGGER_NAME)


async def generate_impersonation_token(*, calling_service: str, user_id: str, organization_id: str) -> str:
    identity = get_cloud_provider().identity()
    service_identity = identity.service_identity(service=calling_service)
    return await identity.sign_jwt(
        identity=service_identity,
        payload={
            "iss": service_identity,
            "uid": user_id,
            "organization_id": organization_id,
            "clerk_role": ClerkRole.ADMIN,
            "impersonating_service": calling_service,
            "organization_public_metadata": {os.getenv("FEATURE_ENVIRONMENT", ""): {}},
        },
    )


async def get_impersonated_user(*, token: HTTPAuthorizationCredentials = Depends(HTTPBearer())) -> AuthenticatedUser:
    decoded_token = await verified_identity_claims(token.credentials, issuers=None, audience=None)
    try:
        return AuthenticatedUser.model_validate({**decoded_token, "token": token.credentials})
    except Exception as error:
        raise PresentationError(
            error_type=PresentationErrorType.AUTHENTICATION_ERROR, message=str(error), public_message="Invalid token"
        )
