import json
import uuid
from typing import Any

import boto3
import pytest
from aws_under_test import ACCOUNT_ID
from conftest import REGION

from control_plane_provider_aws.messaging import SnsEventBus

FEATURE_ENVIRONMENT = "demo"
DECLARED_TOPIC = "domain_events"
ENVIRONMENT_TOPIC = f"{FEATURE_ENVIRONMENT}{DECLARED_TOPIC}"
CONFIGURED_ARN = f"arn:aws:sns:{REGION}:{ACCOUNT_ID}:demodomain-events-configured"


@pytest.fixture
def feature_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FEATURE_ENVIRONMENT", FEATURE_ENVIRONMENT)
    monkeypatch.delenv("EVENT_TOPIC_ARNS_JSON", raising=False)


@pytest.fixture
def subscribed_queue(moto_endpoint: str) -> tuple[Any, str]:
    sns = boto3.client("sns", endpoint_url=moto_endpoint, region_name=REGION)  # pyright: ignore[reportUnknownMemberType]
    sqs = boto3.client("sqs", endpoint_url=moto_endpoint, region_name=REGION)  # pyright: ignore[reportUnknownMemberType]
    topic_arn = sns.create_topic(Name="demodomain-events")["TopicArn"]
    queue_url = sqs.create_queue(QueueName=f"demo-topic-{uuid.uuid4().hex}")["QueueUrl"]
    queue_arn = sqs.get_queue_attributes(QueueUrl=queue_url, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
    sns.subscribe(TopicArn=topic_arn, Protocol="sqs", Endpoint=queue_arn)
    return sqs, queue_url


@pytest.mark.usefixtures("feature_environment")
def test_the_environment_s_topic_name_finds_the_arn_terraform_declared_for_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EVENT_TOPIC_ARNS_JSON", json.dumps({DECLARED_TOPIC: CONFIGURED_ARN}))

    assert SnsEventBus().topic_arn(topic_name=ENVIRONMENT_TOPIC) == CONFIGURED_ARN


@pytest.mark.usefixtures("feature_environment")
def test_without_declared_arns_the_topic_is_the_one_terraform_names_for_the_environment() -> None:
    assert (
        SnsEventBus().topic_arn(topic_name=ENVIRONMENT_TOPIC) == f"arn:aws:sns:{REGION}:{ACCOUNT_ID}:demodomain-events"
    )


def test_production_names_its_topics_without_a_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FEATURE_ENVIRONMENT", "")
    monkeypatch.setenv("EVENT_TOPIC_ARNS_JSON", json.dumps({DECLARED_TOPIC: CONFIGURED_ARN}))

    assert SnsEventBus().topic_arn(topic_name=DECLARED_TOPIC) == CONFIGURED_ARN


@pytest.mark.usefixtures("feature_environment")
async def test_a_feature_environment_publishes_to_its_own_topic(subscribed_queue: tuple[Any, str]) -> None:
    sqs, queue_url = subscribed_queue

    await SnsEventBus().publish(
        topic_name=ENVIRONMENT_TOPIC, messages=[{"data": "{}", "attributes": {"event": "NoteCreated"}}]
    )

    received = sqs.receive_message(QueueUrl=queue_url, WaitTimeSeconds=1).get("Messages", [])
    assert [json.loads(message["Body"])["TopicArn"].rsplit(":", 1)[-1] for message in received] == ["demodomain-events"]
