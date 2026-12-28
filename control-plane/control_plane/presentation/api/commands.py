import json
import logging
import os
from collections.abc import AsyncIterator

from fastapi import Depends, Header, Request

from control_plane.application.ports.eventbus import OutboundMessage
from control_plane.conventions import COMMAND_RESULT_EVENT
from control_plane.domain.value_objects.common import Service
from control_plane.logs import SIMPLE_LOGGER_NAME, add_log_context
from control_plane.providers.registry import get_cloud_provider

logger = logging.getLogger(SIMPLE_LOGGER_NAME)


def get_delivery_attempt(request: Request) -> int:
    return get_cloud_provider().task_queue().delivery_attempt(request.headers)


async def publish_command_result(
    command_id: str | None = None,
    invoker: Service = Header(alias="x-invoking-service"),
    attempt: int = Depends(get_delivery_attempt),
) -> AsyncIterator[None]:
    thrown: Exception | None = None

    if command_id is not None:
        add_log_context(invoker=invoker, attempt=attempt, command_id=command_id)

    try:
        yield
    except Exception as error:
        thrown = error

    if command_id is None:
        return

    message: OutboundMessage = {
        "data": json.dumps({"command_id": command_id, "success": thrown is None, "attempt": attempt}),
        "attributes": {"service": invoker, "event": COMMAND_RESULT_EVENT},
    }
    await (
        get_cloud_provider()
        .event_bus()
        .publish(topic_name=os.getenv("FEATURE_ENVIRONMENT", "") + "command_results", messages=[message])
    )

    if thrown is not None:
        raise thrown
