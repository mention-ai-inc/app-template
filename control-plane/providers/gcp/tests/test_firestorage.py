from collections.abc import Generator
from unittest.mock import AsyncMock

import pytest
from mocks import MainId
from pytest_mock import MockerFixture

from control_plane.application.ports.documents import DocumentID
from control_plane.domain.entities import Entity
from control_plane.domain.value_objects.common import Service
from control_plane.domain.value_objects.core import BlobValueObject
from control_plane.domain.value_objects.users import OrganizationID
from control_plane_provider_gcp.blobs import ServiceBucket
from control_plane_provider_gcp.cloud.constants import FEATURE_PROJECT_ID
from control_plane_provider_gcp.cloud.project import get_project_id
from control_plane_provider_gcp.firestorage import FireStorage
from control_plane_provider_gcp.firestore import Firestore


class Attachment(Entity[MainId]):
    content: BlobValueObject


@pytest.fixture(autouse=True)
def project(monkeypatch: pytest.MonkeyPatch) -> Generator[str]:
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", FEATURE_PROJECT_ID)
    get_project_id.cache_clear()
    yield FEATURE_PROJECT_ID
    get_project_id.cache_clear()


async def _create(mocker: MockerFixture, *, created: bool) -> tuple[bool, AsyncMock, AsyncMock]:
    document_create = mocker.patch.object(Firestore, "create", AsyncMock(return_value=created))
    blob_insert = mocker.patch.object(ServiceBucket, "insert", AsyncMock())
    store = FireStorage[Attachment, OrganizationID](
        collection="attachments", model=Attachment, partition_key_type=OrganizationID, service=Service.NOTES
    )
    entity = Attachment(id=MainId(), content=BlobValueObject(b"payload"))

    with store.connect_to_partition(OrganizationID("org_1")) as scoped:
        answer = await scoped.create(document_id=DocumentID(str(entity.id)), document_data=entity)

    return answer, document_create, blob_insert


async def test_the_winning_create_writes_its_blobs_after_the_document(mocker: MockerFixture) -> None:
    answer, document_create, blob_insert = await _create(mocker, created=True)

    assert answer is True
    stored = document_create.await_args_list[0].kwargs["document_data"]
    assert stored.content.startswith(BlobValueObject.PLACEHOLDER_PREFIX)
    blob_insert.assert_awaited_once()
    assert blob_insert.await_args_list[0].kwargs["content"] == b"payload"


async def test_a_losing_create_leaves_the_winners_blobs_alone(mocker: MockerFixture) -> None:
    answer, _, blob_insert = await _create(mocker, created=False)

    assert answer is False
    blob_insert.assert_not_awaited()
