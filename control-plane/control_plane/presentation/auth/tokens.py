from collections.abc import Collection
from typing import Any

import jwt
from cryptography import x509
from cryptography.hazmat.backends import default_backend
from cryptography.hazmat.primitives import serialization

from control_plane.presentation.errors import PresentationError, PresentationErrorType
from control_plane.providers.registry import get_cloud_provider

SIGNING_ALGORITHMS = ("RS256",)
REQUIRED_CLAIMS = ("iss", "aud", "iat", "exp")


async def verified_identity_claims(token: str, /, *, issuers: Collection[str], audience: str) -> dict[str, Any]:
    """Verify a JWT one of our deployables signed with `IIdentity.sign_jwt`, and answer its claims.

    A token from an issuer outside `issuers`, or signed with an algorithm outside `SIGNING_ALGORITHMS`, is refused
    before any key is fetched. The signature is checked against the issuer's `verifying_keys`, refreshed once on an
    unknown key id. The token must name `audience` and carry `iat` and an `exp` still ahead.
    """
    try:
        headers = jwt.get_unverified_header(token)
        issuer = jwt.decode(token, options={"verify_signature": False})["iss"]
    except Exception as error:
        raise __invalid(str(error)) from error

    if issuer not in issuers:
        raise PresentationError(
            error_type=PresentationErrorType.AUTHORIZATION_ERROR, message=f"{issuer} is not an accepted issuer."
        )
    if headers.get("alg") not in SIGNING_ALGORITHMS:
        raise __invalid(f"{headers.get('alg')} is not an accepted signing algorithm.")

    try:
        public_keys = await __verifying_keys_for(identity=issuer, key_id=headers["kid"])
        public_key = __load_public_key(public_keys[headers["kid"]])
        return jwt.decode(
            token,
            public_key,
            algorithms=list(SIGNING_ALGORITHMS),
            audience=audience,
            issuer=issuer,
            options={"require": list(REQUIRED_CLAIMS)},
        )
    except Exception as error:
        raise __invalid(str(error)) from error


async def __verifying_keys_for(*, identity: str, key_id: str) -> dict[str, str]:
    identity_provider = get_cloud_provider().identity()
    public_keys = await identity_provider.verifying_keys(identity=identity)
    if key_id in public_keys:
        return public_keys
    return await identity_provider.verifying_keys(identity=identity, refresh=True)


def __load_public_key(verifying_key: str) -> bytes:
    encoded = verifying_key.encode()
    try:
        public_key = x509.load_pem_x509_certificate(encoded, default_backend()).public_key()
    except ValueError:
        public_key = serialization.load_pem_public_key(encoded, default_backend())
    return public_key.public_bytes(
        encoding=serialization.Encoding.PEM, format=serialization.PublicFormat.SubjectPublicKeyInfo
    )


def __invalid(message: str, /) -> PresentationError:
    return PresentationError(
        error_type=PresentationErrorType.AUTHENTICATION_ERROR, message=message, public_message="Invalid token"
    )
