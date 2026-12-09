import base64
import hmac
import os
from typing import Literal, NamedTuple

from fastapi import Depends, Header, Request
from svix import WebhookVerificationError
from svix.webhooks import Webhook

from control_plane.application.errors import ApplicationError, ApplicationErrorType
from control_plane.domain.value_objects.users import OrganizationID, UserID

CLIENT_STATE_SEPARATOR = ":"
CLIENT_STATE_DIGEST_CHARACTERS = 32


async def validate_clerk_webhook_signature(
    *,
    svix_id: str = Header(alias="svix-id"),
    svix_timestamp: str = Header(alias="svix-timestamp"),
    svix_signature: str = Header(alias="svix-signature"),
    svix_signing_secret: str = Depends(lambda: os.getenv("CLERK_WEBHOOK_SECRET")),
    request: Request,
) -> None:
    headers = {"svix-id": svix_id, "svix-timestamp": svix_timestamp, "svix-signature": svix_signature}
    webhook = Webhook(svix_signing_secret)
    request_body = await request.body()

    try:
        webhook.verify(request_body, headers)
    except WebhookVerificationError:
        raise ApplicationError(error_type=ApplicationErrorType.VALIDATION_ERROR, message="Invalid webhook signature")


def compute_hmac_signature(
    *, secret: str, payload: bytes, algorithm: str = "sha256", encoding: Literal["hex", "base64"] = "hex"
) -> str:
    digest = hmac.new(secret.encode(), payload, algorithm)
    return digest.hexdigest() if encoding == "hex" else base64.b64encode(digest.digest()).decode()


def verify_hmac_signature(
    *,
    secret: str,
    payload: bytes,
    signature: str,
    algorithm: str = "sha256",
    encoding: Literal["hex", "base64"] = "hex",
) -> None:
    expected = compute_hmac_signature(secret=secret, payload=payload, algorithm=algorithm, encoding=encoding)
    if not hmac.compare_digest(expected.encode(), signature.encode()):
        raise ApplicationError(error_type=ApplicationErrorType.VALIDATION_ERROR, message="Invalid webhook signature")


class ClientStateIdentity(NamedTuple):
    organization_id: OrganizationID
    user_id: UserID


def mint_client_state(*, secret: str, organization_id: OrganizationID, user_id: UserID) -> str:
    """The value a provider echoes back on every delivery, for providers that sign nothing.

    Some providers (Google Drive channel tokens, Microsoft Graph `clientState`) carry no signature, so this value is
    the only authentication a delivery has: it says who the delivery belongs to and proves we minted it. It carries the
    pair so the receiving route can resolve the integration without a lookup, and the signature stops anyone who
    learns the notification URL from naming an organization.

    Graph rejects a `clientState` longer than 128 characters, so only the first `CLIENT_STATE_DIGEST_CHARACTERS` of the
    digest travel.
    """
    payload = f"{organization_id}{CLIENT_STATE_SEPARATOR}{user_id}"
    signature = __client_state_signature(secret=secret, payload=payload)
    return f"{payload}{CLIENT_STATE_SEPARATOR}{signature}"


def verify_client_state(*, secret: str, client_state: str) -> ClientStateIdentity:
    organization_id, _, remainder = client_state.partition(CLIENT_STATE_SEPARATOR)
    user_id, _, signature = remainder.partition(CLIENT_STATE_SEPARATOR)
    payload = f"{organization_id}{CLIENT_STATE_SEPARATOR}{user_id}"

    expected = __client_state_signature(secret=secret, payload=payload)
    if not hmac.compare_digest(expected.encode(), signature.encode()):
        raise ApplicationError(error_type=ApplicationErrorType.VALIDATION_ERROR, message="Invalid webhook signature")

    return ClientStateIdentity(organization_id=OrganizationID(organization_id), user_id=UserID(user_id))


def __client_state_signature(*, secret: str, payload: str) -> str:
    return compute_hmac_signature(secret=secret, payload=payload.encode())[:CLIENT_STATE_DIGEST_CHARACTERS]
