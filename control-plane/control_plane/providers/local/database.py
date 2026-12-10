import copy
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

from control_plane.application.errors import ApplicationError, ApplicationErrorType
from control_plane.application.ports.documents import EXPIRY_FIELD, ArrayRemove, ArrayUnion, FieldUpdate, Increment


@dataclass
class StoredDocument:
    data: dict[str, Any]
    version: int


@dataclass
class BufferedWrite:
    collection_id: str
    document_id: str
    operation: Literal["set", "delete", "update"]
    payload: dict[str, Any] | None


@dataclass
class LocalTransaction:
    writes: list[BufferedWrite] = field(default_factory=list[BufferedWrite])
    read_versions: dict[tuple[str, str], int] = field(default_factory=dict[tuple[str, str], int])
    has_written: bool = False


def apply_field_updates(document: dict[str, Any], field_updates: dict[str, FieldUpdate], /) -> dict[str, Any]:
    updated = copy.deepcopy(document)
    for name, update in field_updates.items():
        if isinstance(update, Increment):
            updated[name] = _as_number(updated.get(name, 0)) + update.value
        elif isinstance(update, ArrayUnion):
            existing = list(updated.get(name, []))
            updated[name] = existing + [value for value in update.values if value not in existing]
        elif isinstance(update, ArrayRemove):
            existing = list(updated.get(name, []))
            updated[name] = [value for value in existing if value not in update.values]
        else:
            updated[name] = update
    return updated


class LocalDatabase:
    _collections: dict[str, dict[str, StoredDocument]] = {}
    _last_versions: dict[tuple[str, str], int] = {}

    @classmethod
    def read(cls, *, collection_id: str, document_id: str) -> StoredDocument | None:
        stored = cls._collections.get(collection_id, {}).get(document_id)
        if stored is not None and _has_expired(stored.data):
            cls.remove(collection_id=collection_id, document_id=document_id)
            return None
        return stored

    @classmethod
    def read_all(cls, *, collection_id: str) -> dict[str, StoredDocument]:
        collection = cls._collections.get(collection_id, {})
        for document_id in [document_id for document_id, stored in collection.items() if _has_expired(stored.data)]:
            del collection[document_id]
        return collection

    @classmethod
    def write(cls, *, collection_id: str, document_id: str, data: dict[str, Any]) -> None:
        version = cls._last_versions.get((collection_id, document_id), 0) + 1
        cls._last_versions[(collection_id, document_id)] = version
        cls._collections.setdefault(collection_id, {})[document_id] = StoredDocument(
            data=copy.deepcopy(data), version=version
        )

    @classmethod
    def remove(cls, *, collection_id: str, document_id: str) -> None:
        cls._collections.get(collection_id, {}).pop(document_id, None)

    @classmethod
    def commit(cls, transaction: LocalTransaction, /) -> None:
        for (collection_id, document_id), read_version in transaction.read_versions.items():
            stored = cls.read(collection_id=collection_id, document_id=document_id)
            current_version = 0 if stored is None else stored.version
            if current_version != read_version:
                raise ApplicationError(
                    error_type=ApplicationErrorType.TRANSACTION_CONFLICT,
                    message=(
                        f"{collection_id}/{document_id} changed during the transaction "
                        f"(read version {read_version}, now {current_version})"
                    ),
                    public_message="Error connecting to the database. Probably temporary! Please try again.",
                )

        cls.refuse_updates_of_absent_documents(transaction)

        for buffered in transaction.writes:
            if buffered.operation == "delete":
                cls.remove(collection_id=buffered.collection_id, document_id=buffered.document_id)
            elif buffered.operation == "set":
                cls.write(
                    collection_id=buffered.collection_id,
                    document_id=buffered.document_id,
                    data=buffered.payload or {},
                )
            else:
                stored = cls.read(collection_id=buffered.collection_id, document_id=buffered.document_id)
                cls.write(
                    collection_id=buffered.collection_id,
                    document_id=buffered.document_id,
                    data=apply_field_updates({} if stored is None else stored.data, buffered.payload or {}),
                )

    @classmethod
    def refuse_updates_of_absent_documents(cls, transaction: LocalTransaction, /) -> None:
        present: dict[tuple[str, str], bool] = {}
        for buffered in transaction.writes:
            key = (buffered.collection_id, buffered.document_id)
            if buffered.operation == "delete":
                present[key] = False
            elif buffered.operation == "set":
                present[key] = True
            elif not present.setdefault(
                key, cls.read(collection_id=buffered.collection_id, document_id=buffered.document_id) is not None
            ):
                raise ApplicationError(
                    error_type=ApplicationErrorType.RESOURCE_NOT_FOUND,
                    message=f"{buffered.collection_id} entity with ID {buffered.document_id} not found",
                    public_message="The requested resource was not found",
                )

    @classmethod
    def clear(cls) -> None:
        cls._collections = {}
        cls._last_versions = {}


def _has_expired(data: dict[str, Any], /) -> bool:
    expires_at = data.get(EXPIRY_FIELD)
    return isinstance(expires_at, datetime) and expires_at.tzinfo is not None and expires_at <= datetime.now(UTC)


def _as_number(value: Any, /) -> int | float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    return value
