from collections.abc import Awaitable, Callable, Collection, Iterable
from datetime import UTC, datetime, timedelta

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from control_plane.conventions import DOMAIN
from control_plane.domain.value_objects.common import App, Service
from control_plane.presentation.auth.caller import remember_deployable_caller
from control_plane.presentation.auth.tokens import verified_identity_claims
from control_plane.providers.registry import get_cloud_provider

CLIENT_TOKEN_LIFETIME = timedelta(hours=1)


def audience_of(deployable: Service | App, /) -> str:
    return f"{DOMAIN}/{deployable}"


def deployables_by_identity(deployables: Iterable[Service | App], /) -> dict[str, Service | App]:
    identity = get_cloud_provider().identity()
    return {identity.service_identity(service=deployable): deployable for deployable in deployables}


async def client_token(*, caller: Service | App, called: Service | App) -> str:
    identity = get_cloud_provider().identity()
    caller_identity = identity.service_identity(service=caller)
    issued_at = datetime.now(UTC)
    return await identity.sign_jwt(
        identity=caller_identity,
        payload={
            "iss": caller_identity,
            "aud": audience_of(called),
            "iat": int(issued_at.timestamp()),
            "exp": int((issued_at + CLIENT_TOKEN_LIFETIME).timestamp()),
        },
    )


def client_of(
    called: Service | App, /, *, callers: Collection[Service | App]
) -> Callable[..., Awaitable[Service | App]]:
    """Authenticate a request as one of our own deployables rather than a person.

    The caller presents a token it signed with its own identity for `audience_of(called)` (`client_token`). It is
    admitted only if its issuer is the identity of one of `callers`; the dependency remembers which one on the
    request for the caller-scoped mechanisms (idempotency keys) and answers it.
    """

    async def client(request: Request, token: HTTPAuthorizationCredentials = Depends(HTTPBearer())) -> Service | App:
        callers_by_identity = deployables_by_identity(callers)
        claims = await verified_identity_claims(
            token.credentials, issuers=callers_by_identity, audience=audience_of(called)
        )
        caller = callers_by_identity[claims["iss"]]
        remember_deployable_caller(request, caller)
        return caller

    return client
