from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Literal
from uuid import uuid4

from control_plane_provider_aws.serialization import AttributeValue, to_attribute_value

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
    update_expression: str | None = None
    attribute_names: dict[str, str] | None = None
    attribute_values: dict[str, AttributeValue] | None = None


@dataclass
class AwsTransaction:
    writes: list[BufferedWrite] = field(default_factory=list[BufferedWrite])
    read_versions: dict[DocumentKey, ObservedVersion] = field(default_factory=dict[DocumentKey, ObservedVersion])
    has_written: bool = False

    def record_read(self, key: DocumentKey, version: ObservedVersion, /) -> None:
        self.read_versions.setdefault(key, version)

    def buffer(self, write: BufferedWrite, /) -> None:
        self.has_written = True
        self.writes.append(write)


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
