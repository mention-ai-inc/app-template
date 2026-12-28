import base64
import json
from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal
from typing import Any, cast

from control_plane.infrastructure.errors import InfrastructureError, InfrastructureErrorType

TYPE_KEY = "$type"
VALUE_KEY = "value"
ESCAPED_OBJECT = "object"
SET = "set"

type Scalar = datetime | date | bytes | Decimal

SCALAR_READERS: dict[str, Callable[[str], Scalar]] = {
    "datetime": datetime.fromisoformat,
    "date": date.fromisoformat,
    "bytes": base64.b64decode,
    "decimal": Decimal,
}


def encode_document(data: dict[str, Any], /) -> str:
    return json.dumps(_tagged(data, field=""), separators=(",", ":"))


def decode_document(encoded: str, /) -> dict[str, Any]:
    return _untagged(json.loads(encoded))


def as_plain_json(data: dict[str, Any], /) -> str:
    return json.dumps(_plain(data), separators=(",", ":"))


def _tagged(value: Any, /, *, field: str) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, dict):
        mapping = cast(dict[Any, Any], value)
        tagged = {
            _text_key(key, field=field): _tagged(item, field=f"{field}.{key}" if field else str(key))
            for key, item in mapping.items()
        }
        return {TYPE_KEY: ESCAPED_OBJECT, VALUE_KEY: tagged} if TYPE_KEY in tagged else tagged
    if isinstance(value, (list, tuple)):
        return _tagged_items(cast(list[Any], value), field=field)
    if isinstance(value, set):
        members = list(cast(set[Any], value))
        _refuse_containers(members, field=field)
        return {TYPE_KEY: SET, VALUE_KEY: _tagged_items(members, field=field)}
    scalar = _scalar(value)
    if scalar is None:
        raise InfrastructureError(
            error_type=InfrastructureErrorType.VALIDATION_ERROR,
            message=f"{field} holds a {type(value).__name__}, which the local document store cannot keep",
        )
    name, text = scalar
    return {TYPE_KEY: name, VALUE_KEY: text}


def _tagged_items(items: list[Any], /, *, field: str) -> list[Any]:
    return [_tagged(item, field=f"{field}[{index}]") for index, item in enumerate(items)]


def _refuse_containers(members: list[Any], /, *, field: str) -> None:
    for member in members:
        if isinstance(member, (dict, list, tuple, set)):
            raise InfrastructureError(
                error_type=InfrastructureErrorType.VALIDATION_ERROR,
                message=(
                    f"{field} is a set holding a {type(cast(object, member)).__name__}, which the local document "
                    "store would read back as something no set can hold"
                ),
            )


def _text_key(key: Any, /, *, field: str) -> str:
    if not isinstance(key, str):
        raise InfrastructureError(
            error_type=InfrastructureErrorType.VALIDATION_ERROR,
            message=f"{field} has the key {key!r}, and the local document store keeps only text keys",
        )
    return key


def _scalar(value: Any, /) -> tuple[str, str] | None:
    if isinstance(value, datetime):
        return "datetime", value.isoformat()
    if isinstance(value, date):
        return "date", value.isoformat()
    if isinstance(value, bytes):
        return "bytes", base64.b64encode(value).decode()
    if isinstance(value, Decimal):
        return "decimal", str(value)
    return None


def _untagged(value: Any, /) -> Any:
    if isinstance(value, list):
        return [_untagged(item) for item in cast(list[Any], value)]
    if not isinstance(value, dict):
        return value
    mapping = cast(dict[str, Any], value)
    name = mapping.get(TYPE_KEY)
    if name is None:
        return {key: _untagged(item) for key, item in mapping.items()}
    if name == ESCAPED_OBJECT:
        return {key: _untagged(item) for key, item in cast(dict[str, Any], mapping[VALUE_KEY]).items()}
    if name == SET:
        return {_untagged(item) for item in mapping[VALUE_KEY]}
    return SCALAR_READERS[name](mapping[VALUE_KEY])


def _plain(value: Any, /) -> Any:
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in cast(dict[str, Any], value).items()}
    if isinstance(value, (list, tuple, set)):
        return [_plain(item) for item in cast(list[Any], value)]
    scalar = _scalar(value)
    return value if scalar is None else scalar[1]
