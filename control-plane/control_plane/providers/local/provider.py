import os
from contextlib import AbstractAsyncContextManager
from typing import Any

from fastapi import Request
from pydantic import BaseModel, ValidationError

from control_plane.application.ports.cache import IAsyncCache
from control_plane.application.ports.documents import IDocumentStore
from control_plane.application.ports.pools import IPoolDriver
from control_plane.domain.entities import IEntity
from control_plane.domain.events.base import EventPayload
from control_plane.domain.value_objects.common import Service
from control_plane.domain.value_objects.core import IDValueObject, StringValueObject
from control_plane.providers.local.database import LocalTransaction
from control_plane.providers.local.documents import LocalDocumentStore
from control_plane.providers.local.events import LocalMessageParser
from control_plane.providers.local.jobs import LocalJobRunner, LocalLogReader
from control_plane.providers.local.messaging import LocalEventBus, LocalTaskQueue
from control_plane.providers.local.operators import LocalOperatorAuth
from control_plane.providers.local.pools import LocalPoolDriver
from control_plane.providers.local.state import STATE_PATH_VARIABLE, shared_state
from control_plane.providers.local.storage import LocalBlobStore, LocalIdentity, LocalRuntimeContext, LocalSecretStore
from control_plane.providers.local.unit_of_work import get_current_local_transaction, local_unit_of_work


class LocalDocumentChangeFeed[DataT: BaseModel]:
    def __init__(self, data_model: type[DataT], /) -> None:
        self._data_model = data_model

    async def __call__(self, request: Request) -> DataT | None:
        try:
            return self._data_model.model_validate(await request.json())
        except (ValidationError, ValueError):
            return None


class LocalProvider:
    def __init__(self) -> None:
        self._event_bus = LocalEventBus()
        self._task_queue = LocalTaskQueue(shared_state)
        self._secret_store = LocalSecretStore()
        self._identity = LocalIdentity(shared_state)
        self._runtime_context = LocalRuntimeContext()
        self._job_runner = LocalJobRunner()
        self._log_reader = LocalLogReader(runner=self._job_runner)
        self._operator_auth = LocalOperatorAuth()

    @property
    def name(self) -> str:
        return "local"

    def document_store[EntityT: IEntity[Any], PartitionKeyT: IDValueObject | StringValueObject](
        self,
        *,
        collection: str,
        model: type[EntityT],
        partition_key_type: type[PartitionKeyT],
        service: Service | str | None = None,
        feature_environment: str | None = None,
        use_blob_storage: bool = False,  # noqa: ARG002
    ) -> IDocumentStore[EntityT, PartitionKeyT, Any]:
        return LocalDocumentStore(
            collection=collection,
            model=model,
            partition_key_type=partition_key_type,
            service=service,
            feature_environment=feature_environment,
        )

    def unit_of_work(self) -> AbstractAsyncContextManager[None]:
        return local_unit_of_work()

    def current_transaction(self) -> LocalTransaction:
        return get_current_local_transaction()

    def change_feed[DataT: BaseModel](self, data_model: type[DataT], /) -> LocalDocumentChangeFeed[DataT]:
        return LocalDocumentChangeFeed(data_model)

    def event_bus(self) -> LocalEventBus:
        return self._event_bus

    def message_parser[DataT: EventPayload](
        self, *, data_models: list[type[DataT]], cache: IAsyncCache, deduplication_ttl_ms: int | None = None
    ) -> LocalMessageParser[DataT]:
        return LocalMessageParser(data_models=data_models, cache=cache, deduplication_ttl_ms=deduplication_ttl_ms)

    def task_queue(self) -> LocalTaskQueue:
        return self._task_queue

    def blob_store(self, *, service: Service, bucket: str, feature_environment: str | None = None) -> LocalBlobStore:
        name = f"{feature_environment or ''}{service.value}-{bucket}"
        return LocalBlobStore(bucket=name, open_state=shared_state)

    def secret_store(self) -> LocalSecretStore:
        return self._secret_store

    def identity(self) -> LocalIdentity:
        return self._identity

    def runtime_context(self) -> LocalRuntimeContext:
        return self._runtime_context

    def job_runner(self) -> LocalJobRunner:
        return self._job_runner

    def log_reader(self) -> LocalLogReader:
        return self._log_reader

    def operator_auth(self) -> LocalOperatorAuth:
        return self._operator_auth

    def pool_driver(self) -> IPoolDriver | None:
        return LocalPoolDriver() if os.getenv(STATE_PATH_VARIABLE) else None


PROVIDER = LocalProvider()
