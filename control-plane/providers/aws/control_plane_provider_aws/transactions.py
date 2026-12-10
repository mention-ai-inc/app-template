from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Literal
from uuid import uuid4

from control_plane.application.errors import ApplicationError, ApplicationErrorType
from control_plane.application.ports.documents import FieldUpdate, Increment
from control_plane_provider_aws.queries import apply_field_updates
from control_plane_provider_aws.serialization import (
    AttributeValue,
    from_item,
    to_attribute_value,
    to_field_attribute_value,
    to_item,
)

type DocumentKey = tuple[str, str]
type VersionToken = str | int


class NoVersionToken(Enum):
    DOCUMENT_ABSENT = "document_absent"
    ATTRIBUTE_MISSING = "attribute_missing"


type ObservedVersion = VersionToken | NoVersionToken
type Condition = tuple[str, dict[str, str], dict[str, AttributeValue]]

VERSION_ATTRIBUTE = "_version"
COLLECTION_ATTRIBUTE = "_collection"
DOCUMENT_ID_ATTRIBUTE = "_document_id"
SUBCOLLECTION_METADATA_ATTRIBUTE = "_subcollection_metadata"
PARTITION_KEY_ATTRIBUTE = "pk"
SORT_KEY_ATTRIBUTE = "sk"
ROOT_SORT_KEY = "root"
SUBDOCUMENT_SORT_KEY_PREFIX = "sub#"
COMMIT_ITEM_LIMIT = 100


@dataclass
class BufferedWrite:
    key: DocumentKey
    operation: Literal["put", "delete", "update"]
    item: dict[str, AttributeValue] | None = None
    field_updates: dict[str, FieldUpdate] | None = None


@dataclass
class AwsTransaction:
    writes: dict[DocumentKey, BufferedWrite] = field(default_factory=dict[DocumentKey, BufferedWrite])
    read_versions: dict[DocumentKey, ObservedVersion] = field(default_factory=dict[DocumentKey, ObservedVersion])
    has_written: bool = False

    def record_read(self, key: DocumentKey, version: ObservedVersion, /) -> None:
        self.read_versions.setdefault(key, version)

    def buffer(self, write: BufferedWrite, /) -> None:
        self.has_written = True
        pending = self.writes.get(write.key)
        self.writes[write.key] = write if pending is None else compose_writes(pending, write)

    def pending_document(self, key: DocumentKey, committed: dict[str, Any] | None, /) -> dict[str, Any] | None:
        pending = self.writes.get(key)
        if pending is None:
            return committed
        if pending.operation == "delete":
            return None
        if pending.operation == "put":
            return from_item(pending.item or {})
        if committed is None:
            return None
        return apply_field_updates(committed, pending.field_updates or {})


def compose_writes(earlier: BufferedWrite, later: BufferedWrite, /) -> BufferedWrite:
    if later.operation != "update":
        return later

    if earlier.operation == "delete":
        raise document_not_found(later.key)

    field_updates = later.field_updates or {}
    if earlier.operation == "update":
        return BufferedWrite(
            key=later.key,
            operation="update",
            field_updates=compose_field_updates(earlier.field_updates or {}, field_updates),
        )

    document = {
        **apply_field_updates(from_item(earlier.item or {}), field_updates),
        PARTITION_KEY_ATTRIBUTE: later.key[0],
        SORT_KEY_ATTRIBUTE: later.key[1],
        VERSION_ATTRIBUTE: new_version_token(),
    }
    return BufferedWrite(key=later.key, operation="put", item=to_item(document))


def compose_field_updates(earlier: dict[str, FieldUpdate], later: dict[str, FieldUpdate], /) -> dict[str, FieldUpdate]:
    composed = dict(earlier)
    for name, update in later.items():
        previous = composed.get(name)
        if name not in composed or not isinstance(update, Increment):
            composed[name] = update
        elif isinstance(previous, Increment):
            composed[name] = Increment(previous.value + update.value)
        else:
            composed[name] = apply_field_updates({name: previous}, {name: update})[name]
    return composed


def update_expression(
    field_updates: dict[str, FieldUpdate], /
) -> tuple[str, dict[str, str], dict[str, AttributeValue]]:
    names: dict[str, str] = {"#version_name": VERSION_ATTRIBUTE}
    values: dict[str, AttributeValue] = {":next_version": to_attribute_value(new_version_token())}
    set_clauses: list[str] = ["#version_name = :next_version"]
    add_clauses: list[str] = []

    for position, (name, update) in enumerate(field_updates.items()):
        placeholder_name = f"#field_{position}"
        placeholder_value = f":value_{position}"
        names[placeholder_name] = name
        if isinstance(update, Increment):
            values[placeholder_value] = to_attribute_value(update.value)
            add_clauses.append(f"{placeholder_name} {placeholder_value}")
        else:
            values[placeholder_value] = to_field_attribute_value(name, update)
            set_clauses.append(f"{placeholder_name} = {placeholder_value}")

    expression = f"SET {', '.join(set_clauses)}"
    if len(add_clauses) > 0:
        expression = f"{expression} ADD {', '.join(add_clauses)}"
    return (expression, names, values)


def subdocument_sort_key(*, subentity_name: str, subdocument_id: str) -> str:
    return f"{SUBDOCUMENT_SORT_KEY_PREFIX}{subentity_name}#{subdocument_id}"


def partition_key(*, collection_id: str, document_id: str) -> str:
    return f"{collection_id}#{document_id}"


def new_version_token() -> str:
    return uuid4().hex


def observed_version(document: dict[str, Any] | None, /) -> ObservedVersion:
    if document is None:
        return NoVersionToken.DOCUMENT_ABSENT
    version = document.get(VERSION_ATTRIBUTE)
    if isinstance(version, (str, int)) and not isinstance(version, bool):
        return version
    return NoVersionToken.ATTRIBUTE_MISSING


def version_condition(observed: ObservedVersion, /) -> Condition:
    if observed is NoVersionToken.DOCUMENT_ABSENT:
        return (f"attribute_not_exists({PARTITION_KEY_ATTRIBUTE})", {}, {})
    if observed is NoVersionToken.ATTRIBUTE_MISSING:
        return (
            f"attribute_exists({PARTITION_KEY_ATTRIBUTE}) AND attribute_not_exists(#expected_version_name)",
            {"#expected_version_name": VERSION_ATTRIBUTE},
            {},
        )
    return (
        "#expected_version_name = :expected_version",
        {"#expected_version_name": VERSION_ATTRIBUTE},
        {":expected_version": to_attribute_value(observed)},
    )


def document_not_found(key: DocumentKey, /) -> ApplicationError:
    return ApplicationError(
        error_type=ApplicationErrorType.RESOURCE_NOT_FOUND,
        message=f"{key[0]} not found",
        public_message="The requested resource was not found",
    )


def existence_condition(observed: ObservedVersion | None, /) -> Condition:
    exists = f"attribute_exists({PARTITION_KEY_ATTRIBUTE})"
    if observed is None:
        return (exists, {}, {})
    expression, names, values = version_condition(observed)
    return (f"{exists} AND {expression}", names, values)
