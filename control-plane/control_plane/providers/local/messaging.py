import base64
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from pydantic import ValidationError

from control_plane.application.ports.eventbus import OutboundMessage
from control_plane.application.ports.taskqueue import TASK_NAME_PATTERN
from control_plane.infrastructure.errors import InfrastructureError, InfrastructureErrorType
from control_plane.providers.local.events import LocalMessage


@dataclass
class PublishedMessage:
    topic_name: str
    data: str
    attributes: dict[str, str]
    message_id: str


@dataclass
class EnqueuedTask:
    handled_by: str
    task: str
    body: dict[str, Any]
    params: dict[str, str] | None
    headers: dict[str, str] | None
    scheduled_time: datetime | None
    name: str | None


class LocalEventBus:
    published: list[PublishedMessage] = []

    async def publish(self, *, topic_name: str, messages: list[OutboundMessage]) -> list[str]:
        message_ids: list[str] = []
        for message in messages:
            message_id = uuid.uuid4().hex
            type(self).published.append(
                PublishedMessage(
                    topic_name=topic_name,
                    data=base64.b64encode(message.get("data", "").encode()).decode(),
                    attributes=message.get("attributes", {}),
                    message_id=message_id,
                )
            )
            message_ids.append(message_id)
        return message_ids

    def delivered_attributes(self, body: bytes, /) -> dict[str, str]:
        try:
            return LocalMessage.model_validate_json(body).attributes
        except ValidationError:
            return {}

    @classmethod
    def clear(cls) -> None:
        cls.published = []


@dataclass
class LocalTaskQueue:
    enqueued: list[EnqueuedTask] = field(default_factory=list[EnqueuedTask])
    names: set[tuple[str, str, str]] = field(default_factory=set[tuple[str, str, str]])

    def get_url(self, *, handled_by: str, task: str, params: dict[str, str] | None = None) -> str:
        query = "" if params is None else "?" + "&".join(f"{key}={value}" for key, value in params.items())
        return f"local://{handled_by}/commands/{task}{query}"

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
        if name is not None:
            if TASK_NAME_PATTERN.fullmatch(name) is None:
                raise InfrastructureError(
                    error_type=InfrastructureErrorType.VALIDATION_ERROR,
                    message=f"Task name {name!r} does not match {TASK_NAME_PATTERN.pattern}",
                )
            if (handled_by, task, name) in self.names:
                return
            self.names.add((handled_by, task, name))
        self.enqueued.append(
            EnqueuedTask(
                handled_by=handled_by,
                task=task,
                body=body,
                params=params,
                headers=headers,
                scheduled_time=scheduled_time,
                name=name,
            )
        )

    def delivery_attempt(
        self,
        headers: Mapping[str, str],  # noqa: ARG002
        /,
    ) -> int:
        return 1

    def clear(self) -> None:
        self.enqueued.clear()
        self.names.clear()
