import logging
import os
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import Depends

from control_plane.application.ports.documents import DocumentID, IDocumentStore
from control_plane.application.ports.taskqueue import ITaskQueue
from control_plane.application.ports.transactions import ITransaction
from control_plane.domain.value_objects.common import Service
from control_plane.domain.value_objects.users import OrganizationID
from control_plane.logs import SIMPLE_LOGGER_NAME
from control_plane.presentation.api.app import trigger
from control_plane.presentation.dependencies import get_task_queue
from control_plane.providers.registry import get_cloud_provider
from library.domain.commands.base import CommandRead

logger = logging.getLogger(SIMPLE_LOGGER_NAME)


def get_command_store() -> IDocumentStore[CommandRead, OrganizationID, ITransaction]:
    return get_cloud_provider().document_store(
        collection="commands", model=CommandRead, partition_key_type=OrganizationID
    )


@trigger
async def submit_command(
    command: Annotated[CommandRead | None, Depends(get_cloud_provider().change_feed(CommandRead))],
    command_store: Annotated[IDocumentStore[CommandRead, OrganizationID, ITransaction], Depends(get_command_store)],
    task_queue: Annotated[ITaskQueue, Depends(get_task_queue)],
    service: Annotated[Service, Depends(lambda: os.getenv("SERVICE", ""))],
) -> None:
    if command is None or command.dispatched_at is not None:
        return

    headers = {
        "x-invoking-service": service,
        "x-organization-id": command.organization_id,
        **_audit_headers(command),
    }

    if command.delay_seconds > 0:
        scheduled_time = datetime.now(UTC) + timedelta(seconds=command.delay_seconds)
        await task_queue.add_task(
            handled_by=command.handled_by,
            task=command.executor_name,
            name=command.id,
            body=command.payload,
            scheduled_time=scheduled_time,
            params={"command_id": command.id},
            headers=headers,
        )
    else:
        await task_queue.add_task(
            handled_by=command.handled_by,
            task=command.executor_name,
            name=command.id,
            body=command.payload,
            params={"command_id": command.id},
            headers=headers,
        )

    await command_store.field_set(document_id=DocumentID(command.id), field="dispatched_at", value=datetime.now(UTC))


def _audit_headers(command: CommandRead) -> dict[str, str]:
    headers = {
        "x-audit-correlation-id": command.correlation_id or command.id,
        "x-audit-causation-id": command.id,
    }
    if command.actor is not None:
        headers["x-audit-actor"] = command.actor.model_dump_json()
    return headers
