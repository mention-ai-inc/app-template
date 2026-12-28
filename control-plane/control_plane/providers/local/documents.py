import copy
import os
from collections.abc import Generator
from contextlib import AbstractContextManager, contextmanager, nullcontext
from typing import Any, Literal, Self, cast

from control_plane.application.errors import ApplicationError, ApplicationErrorType
from control_plane.application.ports.documents import (
    DocumentID,
    FieldUpdate,
    Primitive,
    QueryFilter,
    QueryResult,
    SortBy,
)
from control_plane.application.ports.filtering import after, matches, sort_key
from control_plane.domain.entities import IEntity
from control_plane.domain.value_objects.common import Service
from control_plane.domain.value_objects.core import IDValueObject, ModelValueObject, StringValueObject
from control_plane.infrastructure.errors import InfrastructureError, InfrastructureErrorType
from control_plane.providers.local.database import (
    BufferedWrite,
    LocalDatabase,
    LocalTransaction,
    StoredDocument,
    apply_field_updates,
)

SUBCOLLECTION_METADATA_FIELD = "_subcollection_metadata"
NoPartitionSelectedError = InfrastructureError(
    error_type=InfrastructureErrorType.QUERY_ERROR, message="Must select an Organization ID to use this collection"
)


class LocalDocumentStore[EntityT: IEntity[Any], PartitionKeyT: IDValueObject | StringValueObject]:
    def __init__(
        self,
        *,
        collection: str,
        model: type[EntityT],
        partition_key_type: type[PartitionKeyT],
        service: Service | str | None = None,
        feature_environment: str | None = None,
    ) -> None:
        self._collection = collection
        self._model = model
        self._partition_key_type = partition_key_type
        self._active_partition_key: PartitionKeyT | None = None
        resolved_service = service if service is not None else os.getenv("SERVICE", "")
        self._service = resolved_service.value if isinstance(resolved_service, Service) else resolved_service
        self._feature_environment = feature_environment or os.getenv("FEATURE_ENVIRONMENT", "")
        self._collection_id = f"{self._feature_environment}{self._service}_{collection}"

    @classmethod
    def to_document_id(cls, entity_id: str | int | ModelValueObject, /) -> DocumentID:
        if isinstance(entity_id, ModelValueObject):
            return DocumentID(entity_id.to_id())
        return DocumentID(str(entity_id))

    @contextmanager
    def connect_to_partition(self, partition_key: PartitionKeyT, /) -> Generator[Self]:
        scoped = copy.copy(self)
        scoped._collection_id = f"{self._feature_environment}{self._service}_{partition_key}_{self._collection}"
        scoped._active_partition_key = partition_key
        yield scoped

    @property
    def collection_id(self) -> str:
        return self._collection_id

    @property
    def active_partition_key(self) -> PartitionKeyT:
        if self._active_partition_key is None:
            raise NoPartitionSelectedError
        return self._active_partition_key

    async def get(self, *, document_id: DocumentID, uow: LocalTransaction | None = None) -> EntityT:
        self.__guard_read(uow)
        with LocalDatabase.atomic():
            stored = LocalDatabase.read(collection_id=self._collection_id, document_id=document_id)
            self.__record_read(uow, document_id=document_id, stored=stored)

            if stored is None:
                raise self.__not_found(document_id)

            hydrated = self.__hydrate(document_id=document_id, root=stored.data, deep=True)

        return self._model.model_validate(hydrated)

    async def get_many(
        self, *, document_ids: list[DocumentID], uow: LocalTransaction | None = None, ignore_missing: bool = False
    ) -> list[EntityT]:
        entities: list[EntityT] = []
        for document_id in document_ids:
            try:
                entities.append(await self.get(document_id=document_id, uow=uow))
            except ApplicationError as error:
                if not ignore_missing or error.error_type != ApplicationErrorType.RESOURCE_NOT_FOUND:
                    raise
        return entities

    async def set(
        self, *, document_id: DocumentID, document_data: EntityT, uow: LocalTransaction | None = None
    ) -> None:
        with self.__atomic_unless(uow):
            self.__write_entity(uow, document_id=document_id, document_data=document_data)

    async def create(self, *, document_id: DocumentID, document_data: EntityT) -> bool:
        if self._model.get_subentity_names():
            raise InfrastructureError(
                error_type=InfrastructureErrorType.ENVIRONMENT_ERROR,
                message=f"{self._model.__name__} has subentities, so it is never created in one write.",
            )
        with LocalDatabase.atomic():
            if LocalDatabase.read(collection_id=self._collection_id, document_id=document_id) is not None:
                return False
            self.__write_entity(None, document_id=document_id, document_data=document_data)
        return True

    async def update_fields(
        self, *, document_id: DocumentID, field_updates: dict[str, FieldUpdate], uow: LocalTransaction
    ) -> None:
        uow.has_written = True
        uow.writes.append(
            BufferedWrite(
                collection_id=self._collection_id,
                document_id=document_id,
                operation="update",
                payload=dict(field_updates),
            )
        )

    async def field_set(self, *, document_id: DocumentID, field: str, value: Primitive) -> None:
        await self.mutate_fields(document_id=document_id, field_updates={field: value})

    async def mutate_fields(self, *, document_id: DocumentID, field_updates: dict[str, FieldUpdate]) -> None:
        with LocalDatabase.atomic():
            stored = LocalDatabase.read(collection_id=self._collection_id, document_id=document_id)
            if stored is None:
                raise self.__not_found(document_id)
            LocalDatabase.write(
                collection_id=self._collection_id,
                document_id=document_id,
                data=apply_field_updates(stored.data, field_updates),
            )

    async def set_merge(self, *, document_id: DocumentID, document_data: dict[str, Any]) -> None:
        with LocalDatabase.atomic():
            stored = LocalDatabase.read(collection_id=self._collection_id, document_id=document_id)
            merged = {**({} if stored is None else stored.data), **document_data}
            LocalDatabase.write(collection_id=self._collection_id, document_id=document_id, data=merged)

    async def delete(self, *, document_id: DocumentID, uow: LocalTransaction | None = None) -> None:
        with self.__atomic_unless(uow):
            stored = LocalDatabase.read(collection_id=self._collection_id, document_id=document_id)
            if stored is not None:
                metadata: dict[str, list[str]] = stored.data.get(SUBCOLLECTION_METADATA_FIELD, {})
                for subentity_name, subdocument_ids in metadata.items():
                    subcollection_id = self.__subcollection_id(document_id=document_id, subentity_name=subentity_name)
                    for subdocument_id in subdocument_ids:
                        self.__delete(uow, subcollection_id, subdocument_id)

            self.__delete(uow, self._collection_id, document_id)

    async def query(
        self,
        *,
        mode: Literal["shallow", "deep"] = "shallow",
        filters: list[QueryFilter] | None = None,
        cursor: dict[str, Primitive] | None = None,
        limit: int | None = None,
        sort_by: SortBy | None = None,
        uow: LocalTransaction | None = None,
    ) -> QueryResult[EntityT]:
        self.__guard_read(uow)
        subentity_names = self._model.get_subentity_names()

        hydrated: list[dict[str, Any]] = []
        subcollection_counts: list[dict[str, int]] = []
        with LocalDatabase.atomic():
            for document_id, stored in self.__matching_documents(filters=filters, cursor=cursor, sort_by=sort_by):
                self.__record_read(uow, document_id=document_id, stored=stored)
                metadata: dict[str, list[str]] = stored.data.get(SUBCOLLECTION_METADATA_FIELD, {})
                subcollection_counts.append({name: len(metadata.get(name, [])) for name in subentity_names})
                hydrated.append(self.__hydrate(document_id=document_id, root=stored.data, deep=mode == "deep"))
        entities = [self._model.model_validate(document) for document in hydrated]

        if limit is not None and len(entities) > limit:
            return QueryResult(
                entities=entities[:limit], subcollection_counts=subcollection_counts[:limit], has_more=True
            )

        return QueryResult(entities=entities, subcollection_counts=subcollection_counts, has_more=False)

    async def count(self, *, filters: list[QueryFilter] | None = None) -> int:
        return len(self.__matching_documents(filters=filters, cursor=None, sort_by=None))

    async def query_ids(
        self,
        *,
        filters: list[QueryFilter] | None = None,
        cursor: dict[str, Primitive] | None = None,
        limit: int | None = None,
        sort_by: SortBy | None = None,
        uow: LocalTransaction | None = None,
    ) -> list[DocumentID]:
        self.__guard_read(uow)
        matches = self.__matching_documents(filters=filters, cursor=cursor, sort_by=sort_by)
        selected = matches if limit is None else matches[:limit]
        for document_id, stored in selected:
            self.__record_read(uow, document_id=document_id, stored=stored)
        return [document_id for document_id, _ in selected]

    async def query_fields(
        self, *, fields: list[str], filters: list[QueryFilter] | None = None
    ) -> list[dict[str, Any]]:
        return [
            {field: copy.deepcopy(stored.data[field]) for field in fields if field in stored.data}
            for _, stored in self.__matching_documents(filters=filters, cursor=None, sort_by=None)
        ]

    async def query_one(self, *, filters: list[QueryFilter], uow: LocalTransaction | None = None) -> EntityT | None:
        results = await self.query(filters=filters, uow=uow)

        if len(results.entities) == 0:
            return None

        if len(results.entities) > 1:
            raise InfrastructureError(
                error_type=InfrastructureErrorType.VALIDATION_ERROR,
                message="Multiple entities found for a query_one",
                public_message="Multiple resources were found",
            )

        return results.entities[0]

    async def exists(self, *, document_id: DocumentID, uow: LocalTransaction | None = None) -> bool:
        self.__guard_read(uow)
        stored = LocalDatabase.read(collection_id=self._collection_id, document_id=document_id)
        self.__record_read(uow, document_id=document_id, stored=stored)
        return stored is not None

    def __subcollection_id(self, *, document_id: DocumentID, subentity_name: str) -> str:
        return f"{self._collection_id}/{document_id}/{subentity_name}"

    def __hydrate(self, *, document_id: DocumentID, root: dict[str, Any], deep: bool) -> dict[str, Any]:
        hydrated = copy.deepcopy(root)
        metadata: dict[str, list[str]] = hydrated.get(SUBCOLLECTION_METADATA_FIELD, {})
        for subentity_name in self._model.get_subentity_names():
            if not deep:
                hydrated[subentity_name] = []
                continue
            subcollection_id = self.__subcollection_id(document_id=document_id, subentity_name=subentity_name)
            hydrated[subentity_name] = [
                stored.data
                for stored in (
                    LocalDatabase.read(collection_id=subcollection_id, document_id=subdocument_id)
                    for subdocument_id in metadata.get(subentity_name, [])
                )
                if stored is not None
            ]
        return hydrated

    def __matching_documents(
        self, *, filters: list[QueryFilter] | None, cursor: dict[str, Primitive] | None, sort_by: SortBy | None
    ) -> list[tuple[DocumentID, StoredDocument]]:
        selected = [
            (DocumentID(document_id), stored)
            for document_id, stored in LocalDatabase.read_all(collection_id=self._collection_id).items()
            if all(matches(stored.data.get(query_filter.field), query_filter) for query_filter in filters or [])
        ]

        if sort_by is not None:
            selected.sort(
                key=lambda entry: sort_key(entry[1].data.get(sort_by.field)),
                reverse=sort_by.direction == "DESCENDING",
            )
        else:
            selected.sort(key=lambda entry: entry[0])

        if cursor is not None:
            selected = [
                entry
                for entry in selected
                if all(after(entry[1].data.get(field), value) for field, value in cursor.items())
            ]

        return selected

    def __write_entity(self, uow: LocalTransaction | None, *, document_id: DocumentID, document_data: EntityT) -> None:
        subentity_names = self._model.get_subentity_names()
        record = document_data.model_dump(exclude=set(subentity_names))

        previous = LocalDatabase.read(collection_id=self._collection_id, document_id=document_id)
        previous_metadata: dict[str, list[str]] = (
            {} if previous is None else previous.data.get(SUBCOLLECTION_METADATA_FIELD, {})
        )

        metadata: dict[str, list[str]] = {}
        for subentity_name in subentity_names:
            metadata[subentity_name] = []
            subcollection_id = self.__subcollection_id(document_id=document_id, subentity_name=subentity_name)
            subentities = cast(list[IEntity[Any]], getattr(document_data, subentity_name))
            for subentity in subentities:
                subdocument_id = self.to_document_id(subentity.id)
                self.__write(uow, subcollection_id, subdocument_id, subentity.model_dump())
                metadata[subentity_name].append(subdocument_id)

            orphaned = set(previous_metadata.get(subentity_name, [])) - set(metadata[subentity_name])
            for orphaned_subdocument_id in sorted(orphaned):
                self.__delete(uow, subcollection_id, orphaned_subdocument_id)

        self.__write(uow, self._collection_id, document_id, {**record, SUBCOLLECTION_METADATA_FIELD: metadata})

    def __write(self, uow: LocalTransaction | None, collection_id: str, document_id: str, data: dict[str, Any]) -> None:
        if uow is None:
            LocalDatabase.write(collection_id=collection_id, document_id=document_id, data=data)
            return
        uow.has_written = True
        uow.writes.append(
            BufferedWrite(collection_id=collection_id, document_id=document_id, operation="set", payload=data)
        )

    def __delete(self, uow: LocalTransaction | None, collection_id: str, document_id: str) -> None:
        if uow is None:
            LocalDatabase.remove(collection_id=collection_id, document_id=document_id)
            return
        uow.has_written = True
        uow.writes.append(
            BufferedWrite(collection_id=collection_id, document_id=document_id, operation="delete", payload=None)
        )

    def __atomic_unless(self, uow: LocalTransaction | None, /) -> AbstractContextManager[None]:
        return LocalDatabase.atomic() if uow is None else nullcontext()

    def __not_found(self, document_id: DocumentID, /) -> ApplicationError:
        return ApplicationError(
            error_type=ApplicationErrorType.RESOURCE_NOT_FOUND,
            message=f"{self._collection_id} entity with ID {document_id} not found",
            public_message="The requested resource was not found",
        )

    def __record_read(
        self, uow: LocalTransaction | None, *, document_id: DocumentID, stored: StoredDocument | None
    ) -> None:
        if uow is None:
            return
        uow.read_versions[(self._collection_id, document_id)] = 0 if stored is None else stored.version

    def __guard_read(self, uow: LocalTransaction | None) -> None:
        if uow is not None and uow.has_written:
            raise InfrastructureError(
                error_type=InfrastructureErrorType.CLOUD_ERROR,
                message=(
                    "Read after write inside a unit of work. Phase every read before the first write "
                    "(see .agents/rules/read-after-write.md)"
                ),
            )
