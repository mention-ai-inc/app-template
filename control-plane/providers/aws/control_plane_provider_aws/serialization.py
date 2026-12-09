import math
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any, cast
from uuid import UUID

from boto3.dynamodb.types import TypeDeserializer, TypeSerializer

from control_plane.application.ports.documents import EXPIRY_FIELD

AttributeValue = dict[str, Any]

_serializer = TypeSerializer()
_deserializer = TypeDeserializer()


def to_attribute_value(value: Any, /) -> AttributeValue:
    serialized: AttributeValue = _serializer.serialize(to_storable(value))
    return serialized


def from_attribute_value(attribute_value: AttributeValue, /) -> Any:
    return from_storable(_deserializer.deserialize(attribute_value))


def to_item(document: Mapping[str, Any], /) -> dict[str, AttributeValue]:
    return {name: to_field_attribute_value(name, value) for name, value in document.items()}


def from_item(item: Mapping[str, AttributeValue], /) -> dict[str, Any]:
    return {name: from_field_attribute_value(name, attribute_value) for name, attribute_value in item.items()}


def to_field_attribute_value(name: str, value: Any, /) -> AttributeValue:
    if name == EXPIRY_FIELD and isinstance(value, datetime):
        return to_attribute_value(to_epoch_seconds(value))
    return to_attribute_value(value)


def from_field_attribute_value(name: str, attribute_value: AttributeValue, /) -> Any:
    value = from_attribute_value(attribute_value)
    if name != EXPIRY_FIELD:
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return datetime.fromtimestamp(value, UTC)
    if isinstance(value, str):
        return _from_legacy_iso_expiry(value)
    return value


def to_epoch_seconds(instant: datetime, /) -> int:
    return math.ceil(_as_aware(instant).timestamp())


def _from_legacy_iso_expiry(value: str, /) -> datetime | str:
    try:
        return _as_aware(datetime.fromisoformat(value))
    except ValueError:
        return value


def _as_aware(instant: datetime, /) -> datetime:
    return instant if instant.tzinfo is not None else instant.replace(tzinfo=UTC)


def to_storable(value: Any, /) -> Any:
    if isinstance(value, bool) or value is None or isinstance(value, (str, int, bytes)):
        return value
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, Decimal):
        return value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, Enum):
        return to_storable(value.value)
    if isinstance(value, Mapping):
        return {str(key): to_storable(item) for key, item in cast(Mapping[Any, Any], value).items()}
    if isinstance(value, Sequence):
        return [to_storable(item) for item in cast(Sequence[Any], value)]
    return str(value)


def from_storable(value: Any, /) -> Any:
    if isinstance(value, bool) or value is None or isinstance(value, (str, int, bytes)):
        return value
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, Mapping):
        return {str(key): from_storable(item) for key, item in cast(Mapping[Any, Any], value).items()}
    if isinstance(value, (list, tuple, set)):
        return [from_storable(item) for item in cast(Sequence[Any], value)]
    return value
