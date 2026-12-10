from sentry_sdk.types import Event

from control_plane.infrastructure.sentry import (
    WITHHELD_TOKEN,
    before_send,
    normalize_error_message,
    withhold_tokens_from_event,
)
from control_plane.logs import WITHHELD_WORDS, init_withheld_words, reset_withheld_words

SPOKEN = "the quarterly churn number is seventeen percent"


def test_normalize_error_message_collapses_uuids_indices_and_quoted_text() -> None:
    first = normalize_error_message(
        "Failed to send 1 objects in a batch of 35, index=11, "
        "uuid='019ef82b-1234-4abc-89de-0123456789ab', text='Moving a candidate forward'"
    )
    second = normalize_error_message(
        "Failed to send 3 objects in a batch of 50, index=4, "
        "uuid='abcd0000-9999-4def-81ab-fedcba987654', text='An entirely different fact'"
    )

    assert first == second


def test_normalize_error_message_keeps_distinct_errors_distinct() -> None:
    expired = normalize_error_message(
        "Firestore rejected the transaction as invalid: 400 The referenced transaction has expired "
        "or is no longer valid."
    )
    not_found = normalize_error_message("Firestore rejected the transaction as invalid: 404 Document not found.")

    assert expired != not_found


def test_normalize_error_message_strips_hex_and_bare_numbers() -> None:
    assert normalize_error_message("connection refused at 0xDEADBEEF after 12 attempts") == normalize_error_message(
        "connection refused at 0x00000000 after 3 attempts"
    )


def test_a_bearer_token_anywhere_in_an_event_is_withheld() -> None:
    token = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJ1c2VyXzEifQ.c2lnbmVk-LWJ5X3Rlc3Q"
    event: Event = {
        "exception": {
            "values": [
                {
                    "value": f"refused {token}",
                    "stacktrace": {
                        "frames": [
                            {"vars": {"request": {"headers": [["b'authorization'", f"b'Bearer {token}'"]]}}},
                            {"vars": {"user": {"token": token, "uid": "user_1"}}},
                        ]
                    },
                }
            ]
        },
        "contexts": {"log": {"request_body": f'{{"id_token": "{token}"}}'}},
    }

    scrubbed = withhold_tokens_from_event(event, {})

    assert token not in str(scrubbed)
    assert "Bearer" not in str(scrubbed)
    assert f"'token': '{WITHHELD_TOKEN}', 'uid': 'user_1'" in str(scrubbed)


def test_an_event_raised_while_words_are_withheld_keeps_its_type_and_frames_but_not_its_words() -> None:
    event: Event = {
        "exception": {
            "values": [
                {
                    "type": "RuntimeError",
                    "value": f"could not parse {SPOKEN}",
                    "stacktrace": {"frames": [{"function": "receive_line", "vars": {"spoken": SPOKEN}}]},
                }
            ]
        },
        "logentry": {"message": SPOKEN},
        "breadcrumbs": {"values": [{"message": SPOKEN}]},
        "extra": {"spoken": SPOKEN},
    }

    token = init_withheld_words()
    try:
        scrubbed = before_send(event, {})
    finally:
        reset_withheld_words(token=token)

    assert SPOKEN not in str(scrubbed)
    [exception] = scrubbed.get("exception", {}).get("values", [])
    assert exception["type"] == "RuntimeError"
    assert exception["value"] == WITHHELD_WORDS
    assert exception["stacktrace"]["frames"] == [{"function": "receive_line"}]


def test_an_event_raised_while_words_are_not_withheld_keeps_its_words() -> None:
    event: Event = {"exception": {"values": [{"type": "RuntimeError", "value": f"could not parse {SPOKEN}"}]}}

    assert SPOKEN in str(before_send(event, {}))
