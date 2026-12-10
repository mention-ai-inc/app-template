import base64
import json
import os
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

from botocore.exceptions import ClientError

from control_plane.application.ports.documents import EXPIRY_FIELD
from control_plane.application.ports.eventbus import OutboundMessage
from control_plane.application.ports.taskqueue import TASK_NAME_PATTERN
from control_plane.conventions import COMMAND_PATH_PREFIX
from control_plane.infrastructure.errors import InfrastructureError, InfrastructureErrorType
from control_plane_provider_aws.clients import (
    client,
    cloud_error,
    error_code,
    get_account_id,
    get_document_table_name,
    get_region,
    scope_resource_name,
)
from control_plane_provider_aws.events import delivered_attributes
from control_plane_provider_aws.serialization import to_attribute_value, to_epoch_seconds, to_item
from control_plane_provider_aws.transactions import PARTITION_KEY_ATTRIBUTE, ROOT_SORT_KEY, SORT_KEY_ATTRIBUTE

PUBLISH_BATCH_LIMIT = 10
JSON_SHAPED_PREFIXES = ("{", "[")
MAXIMUM_DELAY_SECONDS = 900
POOL_HOST_SUFFIX = "ecs.internal"
TASK_NAME_WINDOW = timedelta(hours=1)
TASK_NAME_PARTITION_PREFIX = "task-name#"
TASK_NAME_SENT_ATTRIBUTE = "sent"
RECEIVE_COUNT_ATTRIBUTE = "ApproximateReceiveCount"
RECEIVE_COUNT_HEADER = "x-sqs-approximate-receive-count"


class SnsEventBus:
    async def publish(self, *, topic_name: str, messages: list[OutboundMessage]) -> list[str]:
        if len(messages) == 0:
            return []

        topic_arn = self.topic_arn(topic_name=topic_name)
        message_ids: list[str] = []

        async with client("sns") as sns:
            for start in range(0, len(messages), PUBLISH_BATCH_LIMIT):
                batch = messages[start : start + PUBLISH_BATCH_LIMIT]
                response = await sns.publish_batch(TopicArn=topic_arn, PublishBatchRequestEntries=self.__entries(batch))

                failed = response.get("Failed", [])
                if len(failed) > 0:
                    raise InfrastructureError(
                        error_type=InfrastructureErrorType.CLOUD_ERROR,
                        message=f"SNS refused {len(failed)} of {len(batch)} messages for {topic_arn}: {failed}",
                    )

                published_by_id = {str(entry["Id"]): str(entry["MessageId"]) for entry in response["Successful"]}
                message_ids.extend(published_by_id[str(position)] for position in range(len(batch)))

        return message_ids

    def delivered_attributes(self, body: bytes, /) -> dict[str, str]:
        return delivered_attributes(body)

    def topic_arn(self, *, topic_name: str) -> str:
        declared_name = topic_name.removeprefix(os.getenv("FEATURE_ENVIRONMENT", ""))
        configured = json.loads(os.getenv("EVENT_TOPIC_ARNS_JSON", "{}")).get(declared_name)
        if configured is not None:
            return str(configured)
        return f"arn:aws:sns:{get_region()}:{get_account_id()}:{topic_name.replace('_', '-')}"

    def __entries(self, messages: list[OutboundMessage], /) -> list[dict[str, Any]]:
        return [
            {
                "Id": str(position),
                "Message": base64.b64encode(message.get("data", "").encode()).decode(),
                "MessageAttributes": {
                    name: self.__attribute(value) for name, value in message.get("attributes", {}).items()
                },
            }
            for position, message in enumerate(messages)
        ]

    def __attribute(self, value: str, /) -> dict[str, Any]:
        if value.startswith(JSON_SHAPED_PREFIXES):
            return {"DataType": "Binary", "BinaryValue": value.encode()}
        return {"DataType": "String", "StringValue": value}


class SqsTaskQueue:
    def get_url(self, *, handled_by: str, task: str, params: dict[str, str] | None = None) -> str:
        query = "" if params is None else f"?{urlencode(params)}"
        return f"https://{self.pool_host(handled_by=handled_by, task=task)}{COMMAND_PATH_PREFIX}/{task}{query}"

    def pool_host(self, *, handled_by: str, task: str) -> str:
        pool = json.loads(os.getenv("EXECUTOR_POOLS_JSON", "{}")).get(f"{handled_by}:{task}")
        sanitized_handler = handled_by.replace("_", "-")
        if pool is None:
            return f"{scope_resource_name(sanitized_handler)}.{get_region()}.{POOL_HOST_SUFFIX}"
        sanitized_pool = str(pool).replace("_", "-")
        return f"{scope_resource_name(f'{sanitized_handler}-p-{sanitized_pool}')}.{get_region()}.{POOL_HOST_SUFFIX}"

    async def add_task(
        self,
        *,
        handled_by: str,
        task: str,
        body: dict[str, Any],
        params: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
        scheduled_time: datetime | None = None,
        name: str | None = None,
    ) -> None:
        if name is not None and not await self.__claim_name(
            handled_by=handled_by, task=task, name=name, scheduled_time=scheduled_time
        ):
            return

        payload = {
            "handled_by": handled_by,
            "task": task,
            "body": body,
            "params": params,
            "headers": headers,
            "scheduled_time": None if scheduled_time is None else scheduled_time.isoformat(),
            "name": name,
        }

        async with client("sqs") as sqs:
            await sqs.send_message(
                QueueUrl=await self.queue_url(handled_by=handled_by, task=task),
                MessageBody=json.dumps(payload),
                DelaySeconds=self.delay_seconds(scheduled_time),
            )

        if name is not None:
            await self.__mark_name_sent(handled_by=handled_by, task=task, name=name)

    def delivery_attempt(self, headers: Mapping[str, str], /) -> int:
        try:
            return max(int(headers.get(RECEIVE_COUNT_HEADER, "1")), 1)
        except ValueError:
            return 1

    def delay_seconds(self, scheduled_time: datetime | None, /) -> int:
        if scheduled_time is None:
            return 0
        delay = int((scheduled_time - datetime.now(UTC)).total_seconds())
        return max(0, min(delay, MAXIMUM_DELAY_SECONDS))

    async def queue_url(self, *, handled_by: str, task: str) -> str:
        configured = json.loads(os.getenv("SQS_EXECUTOR_QUEUES_JSON", "{}")).get(f"{handled_by}:{task}")
        if configured is not None:
            return str(configured)

        async with client("sqs") as sqs:
            response = await sqs.get_queue_url(QueueName=self.queue_name(handled_by=handled_by, task=task))
        return str(response["QueueUrl"])

    def queue_name(self, *, handled_by: str, task: str) -> str:
        return scope_resource_name(f"{handled_by.replace('_', '-')}-c-{task.replace('_', '-')}")

    def name_partition_key(self, *, handled_by: str, task: str, name: str) -> str:
        return scope_resource_name(f"{TASK_NAME_PARTITION_PREFIX}{handled_by}#{task}#{name}")

    async def __claim_name(self, *, handled_by: str, task: str, name: str, scheduled_time: datetime | None) -> bool:
        if TASK_NAME_PATTERN.fullmatch(name) is None:
            raise InfrastructureError(
                error_type=InfrastructureErrorType.VALIDATION_ERROR,
                message=f"Task name {name!r} does not match {TASK_NAME_PATTERN.pattern}",
            )

        now = datetime.now(UTC)
        delivered_by = now if scheduled_time is None else max(now, scheduled_time)
        item = to_item(
            {
                PARTITION_KEY_ATTRIBUTE: self.name_partition_key(handled_by=handled_by, task=task, name=name),
                SORT_KEY_ATTRIBUTE: ROOT_SORT_KEY,
                EXPIRY_FIELD: delivered_by + TASK_NAME_WINDOW,
                TASK_NAME_SENT_ATTRIBUTE: False,
            }
        )

        try:
            async with client("dynamodb") as dynamodb:
                await dynamodb.put_item(
                    TableName=get_document_table_name(),
                    Item=item,
                    ConditionExpression=(
                        "attribute_not_exists(#partition_key_name) OR #expiry_name < :now OR #sent_name = :unsent"
                    ),
                    ExpressionAttributeNames={
                        "#partition_key_name": PARTITION_KEY_ATTRIBUTE,
                        "#expiry_name": EXPIRY_FIELD,
                        "#sent_name": TASK_NAME_SENT_ATTRIBUTE,
                    },
                    ExpressionAttributeValues={
                        ":now": to_attribute_value(to_epoch_seconds(now)),
                        ":unsent": to_attribute_value(False),
                    },
                )
        except ClientError as error:
            if error_code(error) == "ConditionalCheckFailedException":
                return False
            raise cloud_error(f"the claim on task name {name}", error) from error
        return True

    async def __mark_name_sent(self, *, handled_by: str, task: str, name: str) -> None:
        try:
            async with client("dynamodb") as dynamodb:
                await dynamodb.update_item(
                    TableName=get_document_table_name(),
                    Key={
                        PARTITION_KEY_ATTRIBUTE: to_attribute_value(
                            self.name_partition_key(handled_by=handled_by, task=task, name=name)
                        ),
                        SORT_KEY_ATTRIBUTE: to_attribute_value(ROOT_SORT_KEY),
                    },
                    UpdateExpression="SET #sent_name = :sent",
                    ConditionExpression="attribute_exists(#partition_key_name)",
                    ExpressionAttributeNames={
                        "#partition_key_name": PARTITION_KEY_ATTRIBUTE,
                        "#sent_name": TASK_NAME_SENT_ATTRIBUTE,
                    },
                    ExpressionAttributeValues={":sent": to_attribute_value(True)},
                )
        except ClientError as error:
            if error_code(error) == "ConditionalCheckFailedException":
                return
            raise cloud_error(f"marking task name {name} sent", error) from error
