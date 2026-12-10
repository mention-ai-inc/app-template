from collections.abc import Generator
from dataclasses import dataclass, field
from typing import Any

import pytest
from mocks import MainId
from pytest_mock import MockerFixture

from control_plane._testutils.deployables import a_service
from control_plane.application.ports.documents import DocumentID
from control_plane.domain.entities import Entity
from control_plane.domain.value_objects.core import BlobValueObject
from control_plane.domain.value_objects.users import OrganizationID
from control_plane.infrastructure.errors import InfrastructureError, InfrastructureErrorType
from control_plane.infrastructure.persistence.storage import SERVICE_BUCKETS, BucketName
from control_plane_provider_gcp.blobs import ServiceBucket
from control_plane_provider_gcp.cloud.constants import FEATURE_PROJECT_ID
from control_plane_provider_gcp.cloud.project import get_project_id
from control_plane_provider_gcp.firestorage import FireStorage
from control_plane_provider_gcp.firestore import Firestore


class Attachment(Entity[MainId]):
    content: BlobValueObject
    preview: BlobValueObject


@pytest.fixture(autouse=True)
def service_with_a_cache_bucket(mocker: MockerFixture) -> None:
    mocker.patch.dict(SERVICE_BUCKETS, {a_service(): [BucketName.CACHE]})


@pytest.fixture(autouse=True)
def project(monkeypatch: pytest.MonkeyPatch) -> Generator[str]:
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", FEATURE_PROJECT_ID)
    get_project_id.cache_clear()
    yield FEATURE_PROJECT_ID
    get_project_id.cache_clear()


@dataclass
class CreateCalls:
    order: list[str] = field(default_factory=list[str])
    stored: list[Attachment] = field(default_factory=list[Attachment])
    uploaded: dict[str, bytes] = field(default_factory=dict[str, bytes])
    deleted: list[str] = field(default_factory=list[str])


async def _create(mocker: MockerFixture, *, created: bool) -> tuple[bool, CreateCalls]:
    calls = CreateCalls()

    async def document_create(self: Firestore[Any, Any], *, document_id: DocumentID, document_data: Attachment) -> bool:  # noqa: ARG001
        calls.order.append("document")
        calls.stored.append(document_data)
        return created

    async def blob_insert(self: ServiceBucket, *, filepath: str, content: bytes) -> None:  # noqa: ARG001
        calls.order.append("blob")
        calls.uploaded[filepath] = content

    async def blob_delete(self: ServiceBucket, *, filepath: str) -> None:  # noqa: ARG001
        calls.deleted.append(filepath)

    mocker.patch.object(Firestore, "create", document_create)
    mocker.patch.object(ServiceBucket, "insert", blob_insert)
    mocker.patch.object(ServiceBucket, "delete", blob_delete)
    store = FireStorage[Attachment, OrganizationID](
        collection="attachments", model=Attachment, partition_key_type=OrganizationID, service=a_service()
    )
    entity = Attachment(id=MainId(), content=BlobValueObject(b"payload"), preview=BlobValueObject(b"preview"))

    with store.connect_to_partition(OrganizationID("org_1")) as scoped:
        answer = await scoped.create(document_id=DocumentID(str(entity.id)), document_data=entity)

    return answer, calls


async def test_the_winning_create_uploads_its_blobs_before_the_document_points_at_them(
    mocker: MockerFixture,
) -> None:
    answer, calls = await _create(mocker, created=True)

    assert answer is True
    assert calls.order == ["blob", "blob", "document"]
    [stored] = calls.stored
    placeholder = stored.content.removeprefix(BlobValueObject.PLACEHOLDER_PREFIX).decode()
    [content_path] = [path for path in calls.uploaded if path.endswith(f"/{placeholder}.blob")]
    assert calls.uploaded[content_path] == b"payload"
    assert calls.deleted == []


async def test_each_create_attempt_writes_blobs_no_other_attempt_shares(mocker: MockerFixture) -> None:
    _, first = await _create(mocker, created=True)
    _, second = await _create(mocker, created=False)

    assert set(first.uploaded).isdisjoint(second.uploaded)


async def test_a_losing_create_removes_only_its_own_blobs(mocker: MockerFixture) -> None:
    answer, calls = await _create(mocker, created=False)

    assert answer is False
    assert sorted(calls.deleted) == sorted(calls.uploaded)


async def test_a_failed_upload_creates_no_document_removes_what_it_uploaded_and_a_retry_creates(
    mocker: MockerFixture,
) -> None:
    calls = CreateCalls()

    async def document_create(self: Firestore[Any, Any], *, document_id: DocumentID, document_data: Attachment) -> bool:  # noqa: ARG001
        calls.stored.append(document_data)
        return True

    attempts = {"count": 0}

    async def blob_insert(self: ServiceBucket, *, filepath: str, content: bytes) -> None:  # noqa: ARG001
        attempts["count"] += 1
        if attempts["count"] == 2:
            raise InfrastructureError(error_type=InfrastructureErrorType.CLOUD_ERROR, message="upload failed")
        calls.uploaded[filepath] = content

    async def blob_delete(self: ServiceBucket, *, filepath: str) -> None:  # noqa: ARG001
        calls.deleted.append(filepath)
        calls.uploaded.pop(filepath)

    mocker.patch.object(Firestore, "create", document_create)
    mocker.patch.object(ServiceBucket, "insert", blob_insert)
    mocker.patch.object(ServiceBucket, "delete", blob_delete)
    store = FireStorage[Attachment, OrganizationID](
        collection="attachments", model=Attachment, partition_key_type=OrganizationID, service=a_service()
    )
    entity = Attachment(id=MainId(), content=BlobValueObject(b"payload"), preview=BlobValueObject(b"preview"))

    with store.connect_to_partition(OrganizationID("org_1")) as scoped:
        with pytest.raises(InfrastructureError):
            await scoped.create(document_id=DocumentID(str(entity.id)), document_data=entity)
        assert calls.stored == []
        assert calls.uploaded == {}
        assert len(calls.deleted) == 1

        assert await scoped.create(document_id=DocumentID(str(entity.id)), document_data=entity) is True

    assert len(calls.stored) == 1
    assert len(calls.uploaded) == 2
