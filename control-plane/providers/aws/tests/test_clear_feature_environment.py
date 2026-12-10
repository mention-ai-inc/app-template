import importlib.util
import sys
from collections.abc import Generator
from pathlib import Path
from types import ModuleType
from typing import Any

import boto3
import pytest
from conftest import REGION

from control_plane._testutils.deployables import a_service
from control_plane_provider_aws.transactions import (
    COLLECTION_ATTRIBUTE,
    PARTITION_KEY_ATTRIBUTE,
    SORT_KEY_ATTRIBUTE,
)

HELPERS = Path(__file__).resolve().parents[4] / "infrastructure" / "cli" / "provider" / "helpers"


def _load(name: str, /) -> ModuleType:
    if str(HELPERS) not in sys.path:
        sys.path.insert(0, str(HELPERS))
    spec = importlib.util.spec_from_file_location(name, HELPERS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


delete_feature_database = _load("delete_feature_database")
list_feature_database_collections = _load("list_feature_database_collections")
purge_feature_tasks = _load("purge_feature_tasks")
feature_resources = _load("feature_resources")

OWN_TABLE = f"issue1{feature_resources.TABLE_BASE_NAME}"
OTHER_TABLE = f"issue12{feature_resources.TABLE_BASE_NAME}"
TABLES = (OWN_TABLE, OTHER_TABLE)
A_SERVICE = a_service().value


@pytest.fixture
def dynamodb(moto_endpoint: str) -> Generator[Any]:
    resource: Any = boto3.resource("dynamodb", endpoint_url=moto_endpoint, region_name=REGION)  # pyright: ignore[reportUnknownMemberType]
    for table_name in TABLES:
        resource.create_table(
            TableName=table_name,
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[
                {"AttributeName": PARTITION_KEY_ATTRIBUTE, "AttributeType": "S"},
                {"AttributeName": SORT_KEY_ATTRIBUTE, "AttributeType": "S"},
            ],
            KeySchema=[
                {"AttributeName": PARTITION_KEY_ATTRIBUTE, "KeyType": "HASH"},
                {"AttributeName": SORT_KEY_ATTRIBUTE, "KeyType": "RANGE"},
            ],
        )
        resource.Table(table_name).put_item(
            Item={
                PARTITION_KEY_ATTRIBUTE: f"{table_name.removesuffix(feature_resources.TABLE_BASE_NAME)}{A_SERVICE}_things#1",
                SORT_KEY_ATTRIBUTE: "root",
                COLLECTION_ATTRIBUTE: f"{table_name.removesuffix(feature_resources.TABLE_BASE_NAME)}{A_SERVICE}_things",
            }
        )
    yield resource
    for table_name in TABLES:
        resource.Table(table_name).delete()


@pytest.fixture
def sqs(moto_endpoint: str) -> Generator[Any]:
    sqs_client: Any = boto3.client("sqs", endpoint_url=moto_endpoint, region_name=REGION)  # pyright: ignore[reportUnknownMemberType]
    queue_urls = {
        environment: sqs_client.create_queue(
            QueueName=f"{environment}{A_SERVICE}-c-reindex", tags={"Environment": environment}
        )["QueueUrl"]
        for environment in ("issue1", "issue12")
    }
    for queue_url in queue_urls.values():
        sqs_client.send_message(QueueUrl=queue_url, MessageBody="{}")
    yield (sqs_client, queue_urls)
    for queue_url in queue_urls.values():
        sqs_client.delete_queue(QueueUrl=queue_url)


def _count(dynamodb: Any, table_name: str, /) -> int:
    return len(dynamodb.Table(table_name).scan()["Items"])


class TestDeletingTheDatabase:
    def test_it_empties_only_the_feature_environment_s_own_table(self, dynamodb: Any) -> None:
        delete_feature_database.delete_feature_environment(
            feature_environment="issue1", configured_table_name=None, dynamodb=dynamodb
        )

        assert (_count(dynamodb, OWN_TABLE), _count(dynamodb, OTHER_TABLE)) == (0, 1)

    def test_it_refuses_a_table_another_environment_s_settings_name(self, dynamodb: Any) -> None:
        with pytest.raises(SystemExit):
            delete_feature_database.delete_feature_environment(
                feature_environment="issue1", configured_table_name=OTHER_TABLE, dynamodb=dynamodb
            )

        assert (_count(dynamodb, OWN_TABLE), _count(dynamodb, OTHER_TABLE)) == (1, 1)

    def test_it_refuses_production(self, dynamodb: Any) -> None:
        with pytest.raises(SystemExit):
            delete_feature_database.delete_feature_environment(
                feature_environment="", configured_table_name=None, dynamodb=dynamodb
            )

    def test_it_lists_only_the_feature_environment_s_collections(self, dynamodb: Any) -> None:
        assert list_feature_database_collections.list_collections(
            feature_environment="issue1", configured_table_name=None, service=A_SERVICE, dynamodb=dynamodb
        ) == [f"issue1{A_SERVICE}_things"]


class TestPurgingTasks:
    def test_it_purges_only_queues_tagged_with_the_feature_environment(self, sqs: tuple[Any, dict[str, str]]) -> None:
        sqs_client, queue_urls = sqs

        purged = purge_feature_tasks.purge_all_queues(feature_environment="issue1", sqs=sqs_client)

        assert purged == [queue_urls["issue1"]]
        remaining = sqs_client.receive_message(QueueUrl=queue_urls["issue12"], MaxNumberOfMessages=10)
        assert len(remaining.get("Messages", [])) == 1

    def test_it_refuses_production(self, sqs: tuple[Any, dict[str, str]]) -> None:
        with pytest.raises(SystemExit):
            purge_feature_tasks.purge_all_queues(feature_environment="", sqs=sqs[0])
