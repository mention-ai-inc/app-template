import json
import uuid
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest

from control_plane.infrastructure.errors import InfrastructureError, InfrastructureErrorType
from control_plane.providers.local.serialization import as_plain_json, decode_document, encode_document

EVERY_KIND: dict[str, Any] = {
    "nothing": None,
    "flag": True,
    "count": 7,
    "ratio": 0.1,
    "text": "caf\u00e9",
    "at": datetime(2026, 1, 1, 12, 30, 0, 123456, tzinfo=UTC),
    "at_offset": datetime(2026, 1, 1, tzinfo=timezone(timedelta(hours=-5))),
    "at_naive": datetime(2026, 1, 1),
    "on": date(2026, 1, 1),
    "content": b"\x00\xff",
    "price": Decimal("1.10"),
    "tags": {"a", "b"},
    "days": {date(2026, 1, 1)},
    "nested": {"items": [{"at": datetime(2026, 1, 1, tzinfo=UTC)}, [Decimal("2")]]},
    "looks_tagged": {"$type": "datetime", "value": "not a date", "at": date(2026, 1, 1)},
}


def _kinds(value: Any, /) -> Any:
    if isinstance(value, dict):
        return {key: _kinds(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_kinds(item) for item in value]
    return type(value)


def test_every_kind_of_value_comes_back_equal_and_of_the_same_type() -> None:
    decoded = decode_document(encode_document(EVERY_KIND))

    assert decoded == EVERY_KIND
    assert _kinds(decoded) == _kinds(EVERY_KIND)


def test_a_tuple_comes_back_as_a_list() -> None:
    assert decode_document(encode_document({"pair": (1, 2)})) == {"pair": [1, 2]}


@pytest.mark.parametrize("value", [uuid.uuid4(), timedelta(seconds=1), object(), frozenset({"a"})])
def test_any_other_type_is_refused_by_the_name_of_its_field(value: object) -> None:
    with pytest.raises(InfrastructureError) as exc_info:
        encode_document({"parts": [{"label": "a"}, {"label": value}]})

    assert exc_info.value.error_type == InfrastructureErrorType.VALIDATION_ERROR
    assert "parts[1].label" in exc_info.value.message
    assert type(value).__name__ in exc_info.value.message


class HashableList(list[int]):
    __hash__ = object.__hash__  # type: ignore[assignment]


class HashableDict(dict[str, int]):
    __hash__ = object.__hash__  # type: ignore[assignment]


def _documents_by_field(members: set[object], /) -> dict[str, dict[str, Any]]:
    return {
        "pairs": {"pairs": members},
        "parts[0].pairs": {"parts": [{"pairs": members}]},
        "parts[1]": {"parts": ("a", members)},
        "value": {"$type": "set", "value": members},
    }


@pytest.mark.parametrize("member", [(1, 2), (), ((1,), 2), HashableList([1]), HashableDict(a=1)])
@pytest.mark.parametrize("field", _documents_by_field(set()))
def test_a_set_refuses_a_member_it_could_not_hold_when_read_back(member: object, field: str) -> None:
    with pytest.raises(InfrastructureError) as exc_info:
        encode_document(_documents_by_field({"a", member})[field])

    assert exc_info.value.error_type == InfrastructureErrorType.VALIDATION_ERROR
    assert exc_info.value.message.startswith(f"{field} is a set holding a {type(member).__name__}")


def test_a_set_of_every_scalar_comes_back_equal() -> None:
    members = {None, True, 7, 0.1, "a", b"\x00", Decimal("1.10"), date(2026, 1, 1), datetime(2026, 1, 1, tzinfo=UTC)}

    assert decode_document(encode_document({"in": [{"members": members}]})) == {"in": [{"members": members}]}


def test_a_key_that_is_not_text_is_refused() -> None:
    with pytest.raises(InfrastructureError) as exc_info:
        encode_document({"by_position": {1: "a"}})

    assert "by_position" in exc_info.value.message


def test_plain_json_carries_no_tags() -> None:
    plain = json.loads(as_plain_json({**EVERY_KIND, "tags": {"a"}}))

    assert plain["at"] == "2026-01-01T12:30:00.123456+00:00"
    assert plain["on"] == "2026-01-01"
    assert plain["price"] == "1.10"
    assert plain["tags"] == ["a"]
    assert plain["nested"] == {"items": [{"at": "2026-01-01T00:00:00+00:00"}, ["2"]]}
