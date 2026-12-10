from typing import Any

from control_plane.domain.value_objects.users import OrganizationID
from library._testutils.unit_of_work import require_transaction
from library.domain.commands.base import Command, CommandID, CommandPayload
from library.domain.outbox import ICommandDispatcher


class FakeCommandDispatcher(ICommandDispatcher):
    """In-memory `ICommandDispatcher`.

    Captures every saved command into `saved_commands` so tests can assert on
    the dispatched payload, organization, and delay.
    """

    def __init__(self) -> None:
        self.saved_commands: list[Command[Any]] = []

    async def save(
        self,
        payload: CommandPayload,
        /,
        *,
        organization_id: OrganizationID,
        command_id: CommandID | None = None,
        delay_seconds: int = 0,
    ) -> CommandID:
        require_transaction()
        return self.__capture(
            payload, organization_id=organization_id, command_id=command_id, delay_seconds=delay_seconds
        )

    def __capture(
        self,
        payload: CommandPayload,
        /,
        *,
        organization_id: OrganizationID,
        command_id: CommandID | None,
        delay_seconds: int,
    ) -> CommandID:
        command_id = command_id or CommandID()
        self.saved_commands.append(
            Command[Any](
                id=command_id,
                organization_id=organization_id,
                payload=payload,
                delay_seconds=delay_seconds,
                handled_by=payload.HANDLED_BY,
            )
        )
        return command_id

    async def quick_save(
        self,
        payload: CommandPayload,
        /,
        *,
        organization_id: OrganizationID,
        command_id: CommandID | None = None,
        delay_seconds: int = 0,
    ) -> CommandID:
        return self.__capture(
            payload, organization_id=organization_id, command_id=command_id, delay_seconds=delay_seconds
        )

    async def save_if_absent(
        self,
        payload: CommandPayload,
        /,
        *,
        organization_id: OrganizationID,
        command_id: CommandID,
        delay_seconds: int,
    ) -> bool:
        if any(saved.id == command_id for saved in self.saved_commands):
            return False
        self.__capture(payload, organization_id=organization_id, command_id=command_id, delay_seconds=delay_seconds)
        return True
