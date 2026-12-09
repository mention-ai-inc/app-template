from control_plane.application.ports.unit_of_work import IUnitOfWork
from control_plane.domain.value_objects.users import OrganizationID
from control_plane.logs import add_log_context
from library.domain.value_objects.notes import NoteID
from notes_service.domain.aggregates.note.value_objects import NoteStatus
from notes_service.domain.interfaces.summarizer import ISummarizer
from notes_service.domain.repositories import INoteRepository


class SummarizeNoteUseCase:
    def __init__(
        self,
        *,
        note_repository: INoteRepository,
        summarizer: ISummarizer,
        unit_of_work: IUnitOfWork,
    ) -> None:
        self._note_repository = note_repository
        self._summarizer = summarizer
        self._unit_of_work = unit_of_work

    async def execute(self, *, organization_id: OrganizationID, note_id: NoteID) -> None:
        add_log_context(note_id=note_id)

        found = await self._note_repository.quick_get_many_existing([note_id], organization_id=organization_id)
        if not found:
            add_log_context(early_return_reason="note_removed")
            return
        note = found[0]
        if note.status == NoteStatus.SUMMARIZED:
            add_log_context(early_return_reason="already_summarized")
            return

        summary = await self._summarizer.summarize(organization_id=organization_id, title=note.title, body=note.body)

        async with self._unit_of_work():
            stored = await self._note_repository.get_many_existing([note_id], organization_id=organization_id)
            if not stored:
                add_log_context(outcome="note_removed")
                return
            note = stored[0]
            note.record_summary(summary=summary)
            await self._note_repository.save(note)

        add_log_context(outcome="summarized")
