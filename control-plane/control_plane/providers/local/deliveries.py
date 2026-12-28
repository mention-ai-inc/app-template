from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from itertools import chain
from typing import Any

from control_plane.providers.local.state import LocalState, shared_state

COLUMNS = "sequence, consumer, source_kind, source_id, body, attempts, available_at, leased_until, state"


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

    def claim(
        self,
        *,
        consumers: Mapping[str, DeliverySource],
        excluding: Collection[int],
        at: datetime,
        leased_until: datetime,
        limit: int,
    ) -> list[Delivery]:
        belongs = " OR ".join("(consumer = ? AND source_kind = ?)" for _ in consumers)
        excluded = ", ".join("?" for _ in excluding)
        due = (
            f"SELECT sequence FROM deliveries WHERE ({belongs}) AND state = 'pending'"
            " AND available_at <= ? AND (leased_until IS NULL OR leased_until <= ?)"
            f" AND sequence NOT IN ({excluded}) ORDER BY available_at, sequence LIMIT ?"
        )
        parameters = (*chain.from_iterable(consumers.items()), at.timestamp(), at.timestamp(), *excluding, limit)
        with self.open_state().connect() as connection:
            if connection.execute(due, parameters).fetchone() is None:
                return []
        with self.open_state().transaction() as connection:
            rows = connection.execute(
                f"UPDATE deliveries SET attempts = attempts + 1, leased_until = ? WHERE sequence IN ({due})"
                f" RETURNING {COLUMNS}",
                (leased_until.timestamp(), *parameters),
            ).fetchall()
        return sorted((_delivery(row) for row in rows), key=lambda delivery: delivery.sequence)

    def finish(self, delivery: Delivery, /) -> None:
        self.__settle(delivery, state=DeliveryState.DONE, available_at=delivery.available_at)

    def retry(self, delivery: Delivery, /, *, at: datetime) -> None:
        self.__settle(delivery, state=DeliveryState.PENDING, available_at=at)

    def bury(self, delivery: Delivery, /) -> None:
        self.__settle(delivery, state=DeliveryState.DEAD, available_at=delivery.available_at)

    def of(self, *, consumer: str) -> list[Delivery]:
        with self.open_state().connect() as connection:
            rows = connection.execute(
                f"SELECT {COLUMNS} FROM deliveries WHERE consumer = ? ORDER BY sequence", (consumer,)
            ).fetchall()
        return [_delivery(row) for row in rows]

    def clear(self, *, source_kind: DeliverySource) -> None:
        with self.open_state().transaction() as connection:
            connection.execute("DELETE FROM deliveries WHERE source_kind = ?", (source_kind,))

    def __settle(self, delivery: Delivery, /, *, state: DeliveryState, available_at: datetime) -> None:
        with self.open_state().transaction() as connection:
            connection.execute(
                "UPDATE deliveries SET state = ?, available_at = ?, leased_until = NULL"
                " WHERE sequence = ? AND attempts = ? AND state = 'pending'",
                (state, available_at.timestamp(), delivery.sequence, delivery.attempts),
            )


def _delivery(row: tuple[Any, ...], /) -> Delivery:
    sequence, consumer, source_kind, source_id, body, attempts, available_at, leased_until, state = row
    return Delivery(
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
