from typing import Any

from control_plane.domain.events.base import Event, EventID, EventPayload
from control_plane.domain.value_objects.users import OrganizationID
from library._testutils.unit_of_work import require_transaction
from library.domain.outbox import IEventPublisher


class FakeEventPublisher(IEventPublisher):
    """In-memory `IEventPublisher`.

    Captures every saved event into `saved_events` so tests can assert on
    the published payload and organization.
    """

    def __init__(self) -> None:
        self.saved_events: list[Event[Any]] = []

    async def save(
        self,
        payload: EventPayload,
        /,
        *,
        organization_id: OrganizationID,
        event_id: EventID | None = None,
    ) -> EventID:
        require_transaction()
        return self.__capture(payload, organization_id=organization_id, event_id=event_id)

    def __capture(
        self, payload: EventPayload, /, *, organization_id: OrganizationID, event_id: EventID | None
    ) -> EventID:
        event_id = event_id or EventID()
        self.saved_events.append(
            Event[Any](id=event_id, organization_id=organization_id, payload=payload),
        )
        return event_id

    async def quick_save(
        self,
        payload: EventPayload,
        /,
        *,
        organization_id: OrganizationID,
        event_id: EventID | None = None,
    ) -> EventID:
        return self.__capture(payload, organization_id=organization_id, event_id=event_id)

    async def save_if_absent(
        self, payload: EventPayload, /, *, organization_id: OrganizationID, event_id: EventID
    ) -> bool:
        if any(saved.id == event_id for saved in self.saved_events):
            return False
        self.__capture(payload, organization_id=organization_id, event_id=event_id)
        return True
