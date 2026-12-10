from datetime import datetime
from typing import Self

from pydantic import BaseModel

from library.domain.value_objects.notes import NoteID
from notes_service.domain.aggregates.note.aggregate import Note
from notes_service.domain.aggregates.note.value_objects import NoteStatus, NoteSummary, NoteTitle


class NoteRead(BaseModel):
    """Omits the body and the summarizer's status; a person only needs to know whether the summary is coming."""

    id: NoteID
    title: NoteTitle
    is_summarizing: bool
    summary: NoteSummary | None
    created_at: datetime

    @classmethod
    def of(cls, note: Note, /) -> Self:
        return cls(
            id=note.id,
            title=note.title,
            is_summarizing=note.status != NoteStatus.SUMMARIZED,
            summary=note.summary,
            created_at=note.created_at,
        )
