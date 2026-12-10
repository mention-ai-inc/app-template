from datetime import datetime

from control_plane.domain.value_objects.users import OrganizationID
from library._testutils.repository import InMemoryRepository
from library.domain.value_objects.notes import NoteID
from notes_service.domain.aggregates.note.aggregate import Note, NoteCommand, NoteEvent
from notes_service.domain.repositories import INoteRepository


class InMemoryNoteRepository(InMemoryRepository[Note, NoteID, NoteEvent, NoteCommand], INoteRepository):
    async def list_ids_created_before(
        self, *, organization_id: OrganizationID, cutoff: datetime, limit: int
    ) -> list[NoteID]:
        expired = [
            note.id
            for (org, _), note in self._aggregates.items()
            if org == organization_id and note.created_at < cutoff
        ]
        return expired[:limit]
