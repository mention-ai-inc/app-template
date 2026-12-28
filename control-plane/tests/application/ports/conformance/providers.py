import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any

from control_plane._testutils.deployables import a_service
from control_plane.application.ports.documents import EXPIRY_FIELD, DocumentID
from control_plane.application.ports.provider import ICloudProvider
from control_plane.infrastructure.persistence.storage import BucketName
from control_plane.logs import SIMPLE_LOGGER_NAME
from control_plane.providers.local.database import LocalDatabase
from control_plane.providers.local.events import LocalMessage
from control_plane.providers.local.messaging import LocalEventBus
from control_plane.providers.local.operators import LOCAL_OPERATOR_HEADER
from control_plane.providers.local.provider import PROVIDER as LOCAL_PROVIDER
from control_plane.providers.local.state import STATE_PATH_VARIABLE

A_SERVICE = a_service()

logger = logging.getLogger(SIMPLE_LOGGER_NAME)

CONFORMANCE_SERVICE = A_SERVICE
CONFORMANCE_BUCKET = BucketName.CACHE.value
CONFORMANCE_JOB = "conformance-job"
CONFORMANCE_LOG_LINE = "the conformance job ran"


@dataclass(frozen=True)
class RecordedMessage:
    topic_name: str
    data: str
    attributes: dict[str, str]
    message_id: str


@dataclass(frozen=True)
class RecordedTask:
    handled_by: str
    task: str
    body: dict[str, Any]
    params: dict[str, str] | None
    headers: dict[str, str] | None
    scheduled_time: datetime | None
    name: str | None = None


@dataclass(frozen=True)
class ExpiryProbe:
    read_stored_expiry: Callable[[str, DocumentID], Awaitable[object]]
    is_native_expiry: Callable[[object, datetime], bool]


@dataclass(frozen=True)
class ProviderUnderTest:
    name: str
    factory: Callable[[], ICloudProvider]
    reset: Callable[[], None] | None = None
    skip_reason: str | None = None
    environment: Callable[[Path], dict[str, str]] | None = None
    supports_presigned_urls: bool = True
    presigned_urls_create_missing_objects: bool = True
    recorded_messages: Callable[[], list[RecordedMessage]] | None = None
    delivered_messages: Callable[[], list[bytes]] | None = None
    recorded_tasks: Callable[[], list[RecordedTask]] | None = None
    install_conformance_job: Callable[[], str] | None = None
    operator_headers: Callable[[], dict[str, str]] | None = None
    expiry_probe: ExpiryProbe | None = None


def reset_local() -> None:
    LocalDatabase.clear()
    LocalEventBus.clear()
    LOCAL_PROVIDER.job_runner().clear()
    LOCAL_PROVIDER.task_queue().clear()
    LOCAL_PROVIDER.blob_store(service=CONFORMANCE_SERVICE, bucket=CONFORMANCE_BUCKET).clear()


def local_recorded_messages() -> list[RecordedMessage]:
    return [
        RecordedMessage(
            topic_name=published.topic_name,
            data=published.data,
            attributes=published.attributes,
            message_id=published.message_id,
        )
        for published in LocalEventBus.published
    ]


def local_delivered_messages() -> list[bytes]:
    return [
        LocalMessage(
            data=published.data,
            attributes=published.attributes,
            message_id=published.message_id,
            publish_time=published.publish_time,
        )
        .model_dump_json()
        .encode()
        for published in LocalEventBus.published
    ]


def local_recorded_tasks() -> list[RecordedTask]:
    return [
        RecordedTask(
            handled_by=enqueued.handled_by,
            task=enqueued.task,
            body=enqueued.body,
            params=enqueued.params,
            headers=enqueued.headers,
            scheduled_time=enqueued.scheduled_time,
            name=enqueued.name,
        )
        for enqueued in LOCAL_PROVIDER.task_queue().enqueued
    ]


async def _conformance_job(args: list[str], /) -> None:
    logger.info("%s with %s", CONFORMANCE_LOG_LINE, args)


def install_local_conformance_job() -> str:
    LOCAL_PROVIDER.job_runner().register(job_name=CONFORMANCE_JOB, handler=_conformance_job, image="local:latest")
    return CONFORMANCE_JOB


def local_operator_headers() -> dict[str, str]:
    return {LOCAL_OPERATOR_HEADER: "conformance@local.invalid"}


async def local_stored_expiry(collection_id: str, document_id: DocumentID, /) -> object:
    stored = LocalDatabase.read(collection_id=collection_id, document_id=document_id)
    return None if stored is None else stored.data.get(EXPIRY_FIELD)


def local_expiry_is_native(stored: object, expires_at: datetime, /) -> bool:
    return isinstance(stored, datetime) and stored.tzinfo is not None and stored == expires_at


LOCAL = ProviderUnderTest(
    name="local",
    factory=lambda: LOCAL_PROVIDER,
    reset=reset_local,
    recorded_messages=local_recorded_messages,
    delivered_messages=local_delivered_messages,
    recorded_tasks=local_recorded_tasks,
    install_conformance_job=install_local_conformance_job,
    operator_headers=local_operator_headers,
    expiry_probe=ExpiryProbe(read_stored_expiry=local_stored_expiry, is_native_expiry=local_expiry_is_native),
)


def local_state_file_environment(directory: Path, /) -> dict[str, str]:
    return {STATE_PATH_VARIABLE: f"{directory / 'state.sqlite3'}"}


LOCAL_STATE_FILE = replace(
    LOCAL,
    name="local-state-file",
    environment=local_state_file_environment,
)

PROVIDERS_UNDER_TEST: list[ProviderUnderTest] = [LOCAL, LOCAL_STATE_FILE]
