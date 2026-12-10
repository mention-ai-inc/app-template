from control_plane.application.ports.unit_of_work import IUnitOfWork
from control_plane.domain.value_objects.users import OrganizationID, UserID
from control_plane.logs import add_log_context
from library.domain.value_objects.notes import NoteID
from notes_service.application.notes.dtos import NoteRead
from notes_service.domain.repositories import INoteRepository


class RemoveNoteUseCase:
    def __init__(self, *, note_repository: INoteRepository, unit_of_work: IUnitOfWork) -> None:
        self._note_repository = note_repository
        self._unit_of_work = unit_of_work

    async def preview(
        self, *, organization_id: OrganizationID, user_id: UserID, is_admin: bool, note_id: NoteID
    ) -> NoteRead:
        add_log_context(note_id=note_id)
        note = await self._note_repository.quick_get(note_id, organization_id=organization_id)
        note.check_removable_by(user_id, is_admin=is_admin)
        return NoteRead.of(note)

    async def execute(
        self, *, organization_id: OrganizationID, user_id: UserID, is_admin: bool, note_id: NoteID
    ) -> None:
        add_log_context(note_id=note_id)

        async with self._unit_of_work():
            found = await self._note_repository.get_many_existing([note_id], organization_id=organization_id)
            if not found:
                add_log_context(early_return_reason="already_removed")
                return

            found[0].check_removable_by(user_id, is_admin=is_admin)
            await self._note_repository.delete(note_id, organization_id=organization_id)
