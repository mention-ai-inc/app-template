from datetime import UTC, datetime
from enum import StrEnum

from control_plane.domain.entities import Entity
from control_plane.domain.value_objects.common import Service
from control_plane_provider_aws.dynamodb import DynamoDbDocumentStore
from tests.application.ports.conformance.providers import ProviderUnderTest
from tests.infrastructure.persistence.mocks import MainId, MockPartitionKey

WRITTEN_AT = datetime(2026, 12, 9, 12, 30, 15, 250000, tzinfo=UTC)


class Stage(StrEnum):
    DRAFT = "draft"


class Dated(Entity[MainId]):
    written_at: datetime
    reviewed_at: list[datetime]
    stage: Stage
    count: float


def _store() -> DynamoDbDocumentStore[Dated, MockPartitionKey]:
    return DynamoDbDocumentStore(
        collection="dated", model=Dated, partition_key_type=MockPartitionKey, service=Service.NOTES
    )


class TestFieldQueryValues:
    async def test_values_come_back_as_the_model_wrote_them(self, provider_under_test: ProviderUnderTest) -> None:  # noqa: ARG002
        store = _store()
        dated = Dated(id=MainId(), written_at=WRITTEN_AT, reviewed_at=[WRITTEN_AT], stage=Stage.DRAFT, count=1.5)
        await store.set(document_id=store.to_document_id(dated.id), document_data=dated)

        records = await store.query_fields(fields=["written_at", "reviewed_at", "stage", "count"])

        assert records == [dated.model_dump(include={"written_at", "reviewed_at", "stage", "count"})]
        assert isinstance(records[0]["written_at"], datetime)
