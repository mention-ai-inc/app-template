from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum

from control_plane.providers.local.state import LocalState, shared_state


class DeliverySource(StrEnum):
    DOCUMENT = "document"
    MESSAGE = "message"
    TASK = "task"


class DeliveryState(StrEnum):
    PENDING = "pending"
    DONE = "done"
    DEAD = "dead"


@dataclass(frozen=True)
class Delivery:
    sequence: int
    consumer: str
    source_kind: DeliverySource
    source_id: str
    body: str | None
    attempts: int
    available_at: datetime
    leased_until: datetime | None
    state: DeliveryState


def consumer_name(*, deployable: str, route: str) -> str:
    return f"{deployable}:{route}"


@dataclass
class LocalDeliveries:
    open_state: Callable[[], LocalState] = field(default=shared_state)

    def queue(
        self,
        *,
        consumer: str,
        source_kind: DeliverySource,
        source_id: str,
        available_at: datetime,
        body: str | None = None,
    ) -> None:
        with self.open_state().transaction() as connection:
            connection.execute(
                "INSERT INTO deliveries (consumer, source_kind, source_id, body, available_at) VALUES (?, ?, ?, ?, ?)"
                " ON CONFLICT DO NOTHING",
                (consumer, source_kind, source_id, body, available_at.timestamp()),
            )

    def of(self, *, consumer: str) -> list[Delivery]:
        with self.open_state().connect() as connection:
            rows = connection.execute(
                "SELECT sequence, consumer, source_kind, source_id, body, attempts, available_at, leased_until, state"
                " FROM deliveries WHERE consumer = ? ORDER BY sequence",
                (consumer,),
            ).fetchall()
        return [
            Delivery(
                sequence=sequence,
                consumer=consumer,
                source_kind=DeliverySource(source_kind),
                source_id=source_id,
                body=body,
                attempts=attempts,
                available_at=datetime.fromtimestamp(available_at, UTC),
                leased_until=None if leased_until is None else datetime.fromtimestamp(leased_until, UTC),
                state=DeliveryState(state),
            )
            for (
                sequence,
                consumer,
                source_kind,
                source_id,
                body,
                attempts,
                available_at,
                leased_until,
                state,
            ) in rows
        ]

    def clear(self, *, source_kind: DeliverySource) -> None:
        with self.open_state().transaction() as connection:
            connection.execute("DELETE FROM deliveries WHERE source_kind = ?", (source_kind,))
