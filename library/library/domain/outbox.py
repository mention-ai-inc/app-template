from control_plane.domain.events.base import EventID, EventPayload
from control_plane.domain.value_objects.users import OrganizationID
from library.domain.commands.base import CommandID, CommandPayload


class ICommandDispatcher:
    async def save(
        self,
        payload: CommandPayload,
        /,
        *,
        organization_id: OrganizationID,
        command_id: CommandID | None = None,
        delay_seconds: int = 0,
    ) -> CommandID: ...

    async def quick_save(
        self,
        payload: CommandPayload,
        /,
        *,
        organization_id: OrganizationID,
        command_id: CommandID | None = None,
        delay_seconds: int = 0,
    ) -> CommandID: ...

    async def save_if_absent(
        self,
        payload: CommandPayload,
        /,
        *,
        organization_id: OrganizationID,
        command_id: CommandID,
        delay_seconds: int,
    ) -> bool: ...


class IEventPublisher:
    async def save(
        self,
        payload: EventPayload,
        /,
        *,
        organization_id: OrganizationID,
        event_id: EventID | None = None,
    ) -> EventID: ...

    async def quick_save(
        self,
        payload: EventPayload,
        /,
        *,
        organization_id: OrganizationID,
        event_id: EventID | None = None,
    ) -> EventID: ...

    async def save_if_absent(
        self, payload: EventPayload, /, *, organization_id: OrganizationID, event_id: EventID
    ) -> bool: ...
