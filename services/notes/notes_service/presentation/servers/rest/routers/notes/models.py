from pydantic import BaseModel

from library.domain.value_objects.notes import NoteID
from notes_service.application.notes.dtos import NoteRead
from notes_service.domain.aggregates.note.value_objects import NoteBody, NoteTitle


class CreateNoteRequest(BaseModel):
    title: NoteTitle
    body: NoteBody


class ListNotesResponse(BaseModel):
    notes: list[NoteRead]


class RemoveNoteRequest(BaseModel):
    confirmation: str | None


class NoteRemoved(BaseModel):
    note_id: NoteID


class RemoveNoteInput(BaseModel):
    note_id: NoteID
