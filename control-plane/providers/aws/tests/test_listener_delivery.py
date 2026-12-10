import base64
import json
import re
import uuid
from pathlib import Path
from typing import Any

import boto3
import pytest
from conftest import REGION
from test_changefeed import NoteCreated, UnusedCache

from control_plane._testutils.deployables import a_service
from control_plane_provider_aws.events import SnsMessageAttribute, SnsMessageParser, SnsNotification
from control_plane_provider_aws.messaging import SnsEventBus

ROOT = Path(__file__).resolve().parents[4]
LISTENER_SUBSCRIPTION = (
    ROOT / "infrastructure/terraform/modules/sqs-listener-subscription/aws_sns_topic_subscription.tf"
)
TOPIC = "listener_delivery"
ACTOR = '{"actor_type": "user", "actor_email": null}'


def _raw_message_delivery() -> str:
    declared = re.search(r"^\s*raw_message_delivery\s*=\s*(true|false)\s*$", LISTENER_SUBSCRIPTION.read_text(), re.M)
    assert declared is not None, f"{LISTENER_SUBSCRIPTION} declares no raw_message_delivery"
    return declared.group(1)


@pytest.fixture
def listener_queue(moto_endpoint: str, monkeypatch: pytest.MonkeyPatch) -> tuple[Any, str]:
    sns = boto3.client("sns", endpoint_url=moto_endpoint, region_name=REGION)  # pyright: ignore[reportUnknownMemberType]
    sqs = boto3.client("sqs", endpoint_url=moto_endpoint, region_name=REGION)  # pyright: ignore[reportUnknownMemberType]
    topic_arn = sns.create_topic(Name=TOPIC.replace("_", "-"))["TopicArn"]
    queue_url = sqs.create_queue(QueueName=f"listener-{uuid.uuid4().hex}")["QueueUrl"]
    queue_arn = sqs.get_queue_attributes(QueueUrl=queue_url, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
    sns.subscribe(
        TopicArn=topic_arn,
        Protocol="sqs",
        Endpoint=queue_arn,
        Attributes={"RawMessageDelivery": _raw_message_delivery()},
    )
    monkeypatch.setenv("FEATURE_ENVIRONMENT", "")
    monkeypatch.setenv("EVENT_TOPIC_ARNS_JSON", json.dumps({TOPIC: topic_arn}))
    return sqs, queue_url


async def test_a_published_event_reaches_a_listener_as_the_notification_its_parser_reads(
    listener_queue: tuple[Any, str],
) -> None:
    sqs, queue_url = listener_queue
    await SnsEventBus().publish(
        topic_name=TOPIC,
        messages=[
            {
                "data": json.dumps({"note_id": "note_1"}),
                "attributes": {"event": "NoteCreated", "service": a_service().value},
            }
        ],
    )

    [delivered] = sqs.receive_message(QueueUrl=queue_url, WaitTimeSeconds=1, MessageAttributeNames=["All"])["Messages"]
    event = await SnsMessageParser(data_models=[NoteCreated], cache=UnusedCache())(
        SnsNotification.model_validate_json(delivered["Body"])
    )

    assert event.data == NoteCreated(note_id="note_1")
    assert event.attributes.event == "NoteCreated"
    assert base64.b64decode(json.loads(delivered["Body"])["Message"]) == b'{"note_id": "note_1"}'


async def test_an_attribute_holding_json_travels_as_binary_so_sns_filter_policies_still_match(
    listener_queue: tuple[Any, str],
) -> None:
    sqs, queue_url = listener_queue
    await SnsEventBus().publish(
        topic_name=TOPIC,
        messages=[
            {
                "data": json.dumps({"note_id": "note_1"}),
                "attributes": {"event": "NoteCreated", "service": a_service().value, "actor": ACTOR},
            }
        ],
    )

    [delivered] = sqs.receive_message(QueueUrl=queue_url, WaitTimeSeconds=1)["Messages"]
    attributes = SnsNotification.model_validate_json(delivered["Body"]).attributes

    assert {name: attribute.type for name, attribute in attributes.items()} == {
        "event": "String",
        "service": "String",
        "actor": "Binary",
    }
    assert {name: attribute.text() for name, attribute in attributes.items()} == {
        "event": "NoteCreated",
        "service": a_service().value,
        "actor": ACTOR,
    }


def test_a_binary_attribute_reads_back_as_the_text_that_was_published() -> None:
    attribute = SnsMessageAttribute.model_validate(
        {"Type": "Binary", "Value": base64.b64encode(ACTOR.encode()).decode()}
    )

    assert attribute.text() == ACTOR


@pytest.mark.parametrize("value", ["bm90ZQ", base64.b64encode(b"\xff\xfe").decode()])
def test_a_binary_attribute_that_cannot_be_decoded_yields_no_delivered_attributes(value: str) -> None:
    body = json.dumps(
        {
            "MessageId": "message_1",
            "Message": "",
            "Timestamp": "2026-12-10T00:00:00Z",
            "MessageAttributes": {"actor": {"Type": "Binary", "Value": value}},
        }
    ).encode()

    assert SnsEventBus().delivered_attributes(body) == {}
