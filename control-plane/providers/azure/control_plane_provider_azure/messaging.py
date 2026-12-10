import base64
import json
import uuid
from collections.abc import Mapping
from datetime import datetime
from typing import Any, cast
from urllib.parse import urlencode

from azure.servicebus import ServiceBusMessage

from control_plane.application.ports.eventbus import OutboundMessage
from control_plane.application.ports.taskqueue import TASK_NAME_PATTERN
from control_plane.conventions import COMMAND_PATH_PREFIX
from control_plane.infrastructure.errors import InfrastructureError, InfrastructureErrorType
from control_plane_provider_azure.clients import AzureClients
from control_plane_provider_azure.events import delivered_attributes
from control_plane_provider_azure.settings import (
    SERVICE_BUS_NAMESPACE,
    SERVICE_BUS_QUEUES_JSON,
    required,
    route_key,
    routing_table,
)

ROUTE_PROPERTY = "route"
PARAMS_PROPERTY = "params"
HEADERS_PROPERTY = "headers"
DELIVERY_COUNT_HEADER = "x-servicebus-delivery-count"


def to_task_message_id(name: str | None, /) -> str:
    if name is None:
        return uuid.uuid4().hex
    if TASK_NAME_PATTERN.fullmatch(name) is None:
        raise InfrastructureError(
            error_type=InfrastructureErrorType.VALIDATION_ERROR,
            message=f"A task name must match {TASK_NAME_PATTERN.pattern}, but got {name!r}",
        )
    return name


def queue_name_for(*, handled_by: str, task: str) -> str:
    queues = routing_table(SERVICE_BUS_QUEUES_JSON)
    queue_name = queues.get(route_key(deployable=handled_by, name=task))

    if not isinstance(queue_name, str):
        raise InfrastructureError(
            error_type=InfrastructureErrorType.CLOUD_ERROR,
            message=f"No Service Bus queue is declared for handled_by={handled_by} task={task}",
        )

    return queue_name


class ServiceBusEventBus:
    async def publish(self, *, topic_name: str, messages: list[OutboundMessage]) -> list[str]:
        if len(messages) == 0:
            return []

        message_ids: list[str] = []
        outbound: list[ServiceBusMessage] = []
        for message in messages:
            message_id = uuid.uuid4().hex
            message_ids.append(message_id)
            outbound.append(
                ServiceBusMessage(
                    body=base64.b64encode(message.get("data", "").encode()).decode(),
                    message_id=message_id,
                    content_type="text/plain",
                    application_properties=cast(dict[str | bytes, Any], dict(message.get("attributes", {}))),
                )
            )

        async with AzureClients.service_bus().get_topic_sender(topic_name=topic_name) as sender:
            await sender.send_messages(outbound)

        return message_ids

    def delivered_attributes(self, body: bytes, /) -> dict[str, str]:
        return delivered_attributes(body)


class ServiceBusTaskQueue:
    def get_url(self, *, handled_by: str, task: str, params: dict[str, str] | None = None) -> str:
        queue_name = queue_name_for(handled_by=handled_by, task=task)
        query = "" if params is None else f"?{urlencode(params)}"
        return f"sb://{required(SERVICE_BUS_NAMESPACE)}/{queue_name}{COMMAND_PATH_PREFIX}/{task}{query}"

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
        message_id = to_task_message_id(name)
        queue_name = queue_name_for(handled_by=handled_by, task=task)
        properties: dict[str | bytes, Any] = {
            ROUTE_PROPERTY: task,
            PARAMS_PROPERTY: json.dumps(params or {}),
            HEADERS_PROPERTY: json.dumps(headers or {}),
        }
        message = ServiceBusMessage(
            body=json.dumps(body, default=str),
            message_id=message_id,
            content_type="application/json",
            application_properties=properties,
        )

        if scheduled_time is not None:
            message.scheduled_enqueue_time_utc = scheduled_time

        async with AzureClients.service_bus().get_queue_sender(queue_name=queue_name) as sender:
            await sender.send_messages(message)

    def delivery_attempt(self, headers: Mapping[str, str], /) -> int:
        try:
            return max(int(headers.get(DELIVERY_COUNT_HEADER, "1")), 1)
        except ValueError:
            return 1
