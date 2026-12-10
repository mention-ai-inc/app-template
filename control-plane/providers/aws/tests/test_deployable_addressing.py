import json
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from typing import Any

import boto3
import pytest
from conftest import REGION

from control_plane._testutils.deployables import a_service
from control_plane.presentation.auth.tokens import verified_identity_claims
from control_plane_provider_aws.identity import KmsIdentity
from control_plane_provider_aws.messaging import SqsTaskQueue
from tests.application.ports.conformance.providers import ProviderUnderTest

APP = "channels"
TASK = "deliver_push"
AUDIENCE = "https://api.acme.example.com"


def _client(service_name: str, /, *, endpoint_url: str) -> Any:
    return boto3.client(service_name, endpoint_url=endpoint_url, region_name=REGION)  # pyright: ignore[reportUnknownMemberType]


@pytest.fixture
def app_queue_url(provider_under_test: ProviderUnderTest, moto_endpoint: str) -> Generator[str]:  # noqa: ARG001
    sqs = _client("sqs", endpoint_url=moto_endpoint)
    queue_url = str(sqs.create_queue(QueueName=SqsTaskQueue().queue_name(handled_by=APP, task=TASK))["QueueUrl"])
    yield queue_url
    sqs.delete_queue(QueueUrl=queue_url)


@pytest.fixture
def app_signing_key(provider_under_test: ProviderUnderTest, moto_endpoint: str) -> str:  # noqa: ARG001
    kms = _client("kms", endpoint_url=moto_endpoint)
    alias = KmsIdentity().signing_key_alias(identity=KmsIdentity().service_identity(service=APP))
    if alias not in [existing["AliasName"] for existing in kms.list_aliases()["Aliases"]]:
        key = kms.create_key(KeyUsage="SIGN_VERIFY", KeySpec="RSA_2048")
        kms.create_alias(AliasName=alias, TargetKeyId=key["KeyMetadata"]["KeyId"])
    return alias


class TestAnAppIsAddressedLikeAService:
    def test_its_queue_pool_host_and_url_follow_the_service_naming(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("FEATURE_ENVIRONMENT", "pr7")
        monkeypatch.setenv("AWS_REGION", REGION)
        task_queue = SqsTaskQueue()

        assert task_queue.queue_name(handled_by=APP, task=TASK) == "pr7channels-c-deliver-push"
        assert task_queue.pool_host(handled_by=APP, task=TASK) == f"pr7channels.{REGION}.ecs.internal"
        assert (
            task_queue.get_url(handled_by=APP, task=TASK)
            == f"https://pr7channels.{REGION}.ecs.internal/commands/{TASK}"
        )

    def test_a_declared_pool_routes_it_to_that_pool(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("FEATURE_ENVIRONMENT", "")
        monkeypatch.setenv("AWS_REGION", REGION)
        monkeypatch.setenv("EXECUTOR_POOLS_JSON", json.dumps({f"{APP}:{TASK}": "push"}))

        assert SqsTaskQueue().pool_host(handled_by=APP, task=TASK) == f"channels-p-push.{REGION}.ecs.internal"

    def test_its_task_names_are_claimed_apart_from_a_service_s(self) -> None:
        task_queue = SqsTaskQueue()

        assert task_queue.name_partition_key(handled_by=APP, task=TASK, name="cmd_1") != (
            task_queue.name_partition_key(handled_by=a_service().value, task=TASK, name="cmd_1")
        )

    async def test_a_task_it_handles_lands_on_its_queue(self, app_queue_url: str, moto_endpoint: str) -> None:
        await SqsTaskQueue().add_task(handled_by=APP, task=TASK, body={"push_id": "push_1"}, name="cmd_1")

        sqs = _client("sqs", endpoint_url=moto_endpoint)
        messages: list[dict[str, str]] = sqs.receive_message(QueueUrl=app_queue_url, MaxNumberOfMessages=10)["Messages"]
        envelopes = [json.loads(message["Body"]) for message in messages]
        assert [(envelope["handled_by"], envelope["task"], envelope["name"]) for envelope in envelopes] == [
            (APP, TASK, "cmd_1")
        ]

    def test_its_identity_is_its_task_role_and_signing_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("FEATURE_ENVIRONMENT", "pr7")
        monkeypatch.setenv("AWS_ACCOUNT_ID", "123456789012")
        identity = KmsIdentity()

        app_identity = identity.service_identity(service=APP)

        assert app_identity == "arn:aws:iam::123456789012:role/pr7channels-s"
        assert identity.signing_key_alias(identity=app_identity) == "alias/pr7channels-s"

    async def test_a_token_it_signs_verifies_against_its_keys(self, app_signing_key: str) -> None:  # noqa: ARG002
        app_identity = KmsIdentity().service_identity(service=APP)
        issued_at = datetime.now(UTC)
        token = await KmsIdentity().sign_jwt(
            identity=app_identity,
            payload={
                "aud": AUDIENCE,
                "iat": int(issued_at.timestamp()),
                "exp": int((issued_at + timedelta(minutes=5)).timestamp()),
            },
        )

        claims = await verified_identity_claims(token, issuers=[app_identity], audience=AUDIENCE)

        assert claims["iss"] == app_identity
