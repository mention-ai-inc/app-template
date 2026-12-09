from collections.abc import Awaitable, Callable, Collection

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from control_plane.conventions import DOMAIN
from control_plane.domain.value_objects.common import App, Service
from control_plane.presentation.errors import PresentationError, PresentationErrorType
from control_plane.providers.registry import get_cloud_provider


def audience_of(deployable: Service | App, /) -> str:
    return f"{DOMAIN}/{deployable}"


async def client_token(*, caller: Service | App, called: Service | App) -> str:
    identity = get_cloud_provider().identity()
    return await identity.id_token(identity=identity.service_identity(service=caller), audience=audience_of(called))


def client_of(
    called: Service | App, /, *, callers: Collection[Service | App]
) -> Callable[..., Awaitable[Service | App]]:
    """Authenticate a request as one of our own deployables rather than a person.

    The caller presents an identity token minted for `audience_of(called)` (`client_token`), and the request is admitted
    only if that token was issued to one of `callers`. The dependency answers which one.
    """

    async def client(token: HTTPAuthorizationCredentials = Depends(HTTPBearer())) -> Service | App:
        identity = get_cloud_provider().identity()
        verified = await identity.verify_id_token(token=token.credentials, audience=audience_of(called))
        if verified is None:
            raise PresentationError(
                error_type=PresentationErrorType.AUTHENTICATION_ERROR,
                message=f"The identity token is not valid for {called}.",
                public_message="Invalid token",
            )
        for caller in callers:
            if identity.service_identity(service=caller) == verified:
                return caller
        raise PresentationError(
            error_type=PresentationErrorType.AUTHORIZATION_ERROR,
            message=f"{verified} is not one of the callers {called} admits.",
        )

    return client
