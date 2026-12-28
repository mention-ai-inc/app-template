import os
from datetime import UTC, datetime
from typing import Any

from control_plane.domain.value_objects.common import App, Service
from control_plane.providers.local.deliveries import DeliverySource, LocalDeliveries, consumer_name
from control_plane.providers.local.serialization import as_plain_json

OUTBOX_TRIGGERS = {"events": "publish_event", "commands": "submit_command", "audit": "publish_audit_event"}


def queue_outbox_trigger(*, collection_id: str, document_id: str, version: int, data: dict[str, Any]) -> None:
    consumer = _outbox_consumer(collection_id)
    if consumer is None:
        return
    LocalDeliveries().queue(
        consumer=consumer,
        source_kind=DeliverySource.DOCUMENT,
        source_id=f"{collection_id}/{document_id}@{version}",
        available_at=datetime.now(UTC),
        body=as_plain_json(data),
    )


def _outbox_consumer(collection_id: str, /) -> str | None:
    feature_environment = os.getenv("FEATURE_ENVIRONMENT", "")
    deployables: list[Service | App] = [*Service, *App]
    for deployable in deployables:
        for collection, trigger in OUTBOX_TRIGGERS.items():
            if collection_id == f"{feature_environment}{deployable}_{collection}":
                return consumer_name(deployable=deployable, route=trigger)
    return None
