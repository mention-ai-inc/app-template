from typing import Literal

import pytest

from control_plane.application.errors import ApplicationError
from control_plane.domain.value_objects.users import OrganizationID, UserID
from library.presentation.auth.webhooks import (
    compute_hmac_signature,
    mint_client_state,
    verify_client_state,
    verify_hmac_signature,
)

SECRET = "subscription-state-secret"


def test_verify_client_state_returns_the_pair_that_was_minted() -> None:
    minted = mint_client_state(secret=SECRET, organization_id=__org(), user_id=__user())

    identity = verify_client_state(secret=SECRET, client_state=minted)

    assert identity.organization_id == __org()
    assert identity.user_id == __user()


def test_a_minted_client_state_fits_the_graph_limit_of_128_characters() -> None:
    assert len(mint_client_state(secret=SECRET, organization_id=__org(), user_id=__user())) <= 128


def test_verify_client_state_rejects_a_tampered_organization() -> None:
    minted = mint_client_state(secret=SECRET, organization_id=__org(), user_id=__user())
    _, user_id, signature = minted.split(":")

    with pytest.raises(ApplicationError):
        verify_client_state(secret=SECRET, client_state=f"org_someone_else:{user_id}:{signature}")


def test_verify_client_state_rejects_a_state_minted_with_another_secret() -> None:
    minted = mint_client_state(secret="a-different-secret", organization_id=__org(), user_id=__user())

    with pytest.raises(ApplicationError):
        verify_client_state(secret=SECRET, client_state=minted)


def test_verify_client_state_rejects_a_value_that_carries_no_signature() -> None:
    with pytest.raises(ApplicationError):
        verify_client_state(secret=SECRET, client_state=f"{__org()}:{__user()}")


def test_verify_client_state_refuses_a_non_ascii_signature_as_invalid() -> None:
    with pytest.raises(ApplicationError):
        verify_client_state(secret=SECRET, client_state=f"{__org()}:{__user()}:é")


@pytest.mark.parametrize("encoding", ["hex", "base64"])
def test_a_payload_verifies_against_the_signature_computed_for_it(encoding: Literal["hex", "base64"]) -> None:
    signature = compute_hmac_signature(secret=SECRET, payload=b"delivery", encoding=encoding)

    verify_hmac_signature(secret=SECRET, payload=b"delivery", signature=signature, encoding=encoding)


def test_a_payload_changed_after_signing_is_refused() -> None:
    signature = compute_hmac_signature(secret=SECRET, payload=b"delivery")

    with pytest.raises(ApplicationError):
        verify_hmac_signature(secret=SECRET, payload=b"tampered", signature=signature)


def test_a_non_ascii_signature_is_refused_as_invalid() -> None:
    with pytest.raises(ApplicationError):
        verify_hmac_signature(secret=SECRET, payload=b"delivery", signature="é")


def __org() -> OrganizationID:
    return OrganizationID("org_31HFsN2kTBxVMpLqZaYcRdWeGu5")


def __user() -> UserID:
    return UserID("user_31HFsN2kTBxVMpLqZaYcRdWeGu5")
