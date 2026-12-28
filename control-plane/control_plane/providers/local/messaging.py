import base64
import json
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError

from control_plane.application.ports.eventbus import OutboundMessage
from control_plane.application.ports.taskqueue import TASK_NAME_PATTERN
from control_plane.infrastructure.errors import InfrastructureError, InfrastructureErrorType
from control_plane.providers.local.deliveries import DeliverySource, LocalDeliveries
from control_plane.providers.local.events import LocalMessage
from control_plane.providers.local.state import LocalState, private_state, shared_state

DELIVERY_ATTEMPT_HEADER = "x-local-delivery-attempt"
LAST_SEQUENCE = 2**63 - 1


@dataclass
class PublishedMessage:
    topic_name: str
    data: str
    attributes: dict[str, str]
    message_id: str
    publish_time: datetime


@dataclass
class EnqueuedTask:
    handled_by: str
    task: str
    body: dict[str, Any]
    params: dict[str, str] | None
    headers: dict[str, str] | None
    scheduled_time: datetime | None
    name: str | None


def stored_messages(*, after: int = 0, through: int = LAST_SEQUENCE) -> list[tuple[int, PublishedMessage]]:
    with shared_state().connect() as connection:
        rows = connection.execute(
            "SELECT sequence, topic, data, attributes, message_id, publish_time FROM messages"
            " WHERE sequence > ? AND sequence <= ? ORDER BY sequence",
            (after, through),
        ).fetchall()
    return [
        (
            sequence,
            PublishedMessage(
                topic_name=topic,
                data=data,
                attributes=json.loads(attributes),
                message_id=message_id,
                publish_time=datetime.fromtimestamp(publish_time, UTC),
            ),
        )
        for sequence, topic, data, attributes, message_id, publish_time in rows
    ]


class PublishedMessages:
    def __get__(self, instance: object, owner: type | None = None) -> list[PublishedMessage]:
        return [message for _, message in stored_messages()]


class LocalEventBus:
    published = PublishedMessages()

    async def publish(self, *, topic_name: str, messages: list[OutboundMessage]) -> list[str]:
        publish_time = datetime.now(UTC).timestamp()
        rows = [
            (
                topic_name,
                base64.b64encode(message.get("data", "").encode()).decode(),
                json.dumps(message.get("attributes", {})),
                uuid.uuid4().hex,
                publish_time,
            )
            for message in messages
        ]
        with shared_state().transaction() as connection:
            connection.executemany(
                "INSERT INTO messages (topic, data, attributes, message_id, publish_time) VALUES (?, ?, ?, ?, ?)", rows
            )
        return [message_id for _, _, _, message_id, _ in rows]

    def delivered_attributes(self, body: bytes, /) -> dict[str, str]:
        try:
            return LocalMessage.model_validate_json(body).attributes
        except ValidationError:
            return {}

    @classmethod
    def clear(cls) -> None:
        with shared_state().transaction() as connection:
            connection.execute("DELETE FROM messages")
            LocalDeliveries().clear(source_kind=DeliverySource.MESSAGE)


@dataclass
class LocalTaskQueue:
    open_state: Callable[[], LocalState] = field(default_factory=private_state)

    @property
    def enqueued(self) -> list[EnqueuedTask]:
        return [task for _, task in self.stored()]

    def stored(self, *, after: int = 0, through: int = LAST_SEQUENCE) -> list[tuple[int, EnqueuedTask]]:
        with self.open_state().connect() as connection:
            rows = connection.execute(
                "SELECT sequence, handled_by, task, body, params, headers, scheduled_time, name FROM tasks"
                " WHERE sequence > ? AND sequence <= ? ORDER BY sequence",
                (after, through),
            ).fetchall()
        return [
            (
                sequence,
                EnqueuedTask(
                    handled_by=handled_by,
                    task=task,
                    body=json.loads(body),
                    params=None if params is None else json.loads(params),
                    headers=None if headers is None else json.loads(headers),
                    scheduled_time=None if scheduled_time is None else datetime.fromtimestamp(scheduled_time, UTC),
                    name=name,
                ),
            )
            for sequence, handled_by, task, body, params, headers, scheduled_time, name in rows
        ]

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
        if name is not None and TASK_NAME_PATTERN.fullmatch(name) is None:
            raise InfrastructureError(
                error_type=InfrastructureErrorType.VALIDATION_ERROR,
                message=f"Task name {name!r} does not match {TASK_NAME_PATTERN.pattern}",
            )
        with self.open_state().transaction() as connection:
            connection.execute(
                "INSERT INTO tasks (handled_by, task, body, params, headers, scheduled_time, name)"
                " VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                (
                    handled_by,
                    task,
                    json.dumps(body),
                    None if params is None else json.dumps(params),
                    None if headers is None else json.dumps(headers),
                    None if scheduled_time is None else scheduled_time.timestamp(),
                    name,
                ),
            )

    def delivery_attempt(self, headers: Mapping[str, str], /) -> int:
        return int(headers.get(DELIVERY_ATTEMPT_HEADER, "1"))

    def clear(self) -> None:
        with self.open_state().transaction() as connection:
            connection.execute("DELETE FROM tasks")
            LocalDeliveries(self.open_state).clear(source_kind=DeliverySource.TASK)
