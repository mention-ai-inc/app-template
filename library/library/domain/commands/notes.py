from typing import ClassVar

from control_plane.domain.value_objects.common import App, Service
from control_plane.domain.value_objects.users import OrganizationID
from library.domain.commands.base import CommandPayload
from library.domain.value_objects.notes import NoteID


class SummarizeNote(CommandPayload):
    HANDLED_BY: ClassVar[Service | App] = Service.NOTES

    organization_id: OrganizationID
    note_id: NoteID
