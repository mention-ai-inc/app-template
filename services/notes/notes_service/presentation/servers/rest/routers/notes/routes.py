from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends

from control_plane.domain.value_objects.users import UserRole
from control_plane.presentation.auth.confirmation import ConfirmationRequired, ConfirmationTokens
from control_plane.presentation.auth.types import AuthenticatedUser
from control_plane.presentation.tools import tool
from library.domain.value_objects.notes import NoteID
from library.presentation.auth.user import get_user
from notes_service.application.notes.dtos import NoteRead
from notes_service.application.notes.use_cases.create import CreateNoteUseCase
from notes_service.application.notes.use_cases.list import ListNotesUseCase
from notes_service.application.notes.use_cases.remove import RemoveNoteUseCase
from notes_service.presentation.dependencies.infrastructure_services import get_confirmation_tokens
from notes_service.presentation.dependencies.use_cases.notes import (
    get_create_note_use_case,
    get_list_notes_use_case,
    get_remove_note_use_case,
)
from notes_service.presentation.servers.rest.routers.notes.models import (
    CreateNoteRequest,
    ListNotesResponse,
    NoteRemoved,
    RemoveNoteInput,
    RemoveNoteRequest,
)

notes_router = APIRouter(prefix="/notes", tags=["Notes"])


@notes_router.get(
    "",
    summary="List notes",
    openapi_extra=tool(
        name="list_notes",
        description="List every note in the organization, newest first, with its id, title, when it was created and its summary; a note whose summary is still being written has no summary yet. Use it to read what the notes say or to find the id of a note the caller names.",
        who_may_call=(UserRole.ADMIN, UserRole.MEMBER),
        asks_first=False,
    ),
)
async def list_notes(
    user: Annotated[AuthenticatedUser, Depends(get_user)],
    use_case: Annotated[ListNotesUseCase, Depends(get_list_notes_use_case)],
) -> ListNotesResponse:
    notes = await use_case.execute(organization_id=user.organization_id)
    return ListNotesResponse(notes=notes)


@notes_router.post(
    "",
    summary="Create a note",
    openapi_extra=tool(
        name="create_note",
        description="Record a new note in the organization with a title and a body, both required. It returns the note at once, without a summary; the summary is written shortly afterwards and appears in list_notes.",
        who_may_call=(UserRole.ADMIN, UserRole.MEMBER),
        asks_first=False,
    ),
)
async def create_note(
    body: CreateNoteRequest,
    user: Annotated[AuthenticatedUser, Depends(get_user)],
    use_case: Annotated[CreateNoteUseCase, Depends(get_create_note_use_case)],
) -> NoteRead:
    return await use_case.execute(
        organization_id=user.organization_id,
        author_id=user.uid,
        title=body.title,
        body=body.body,
    )


@notes_router.post(
    "/{note_id}/remove",
    summary="Remove a note",
    openapi_extra=tool(
        name="remove_note",
        description="Remove a note from the organization, for every member; an admin may remove any note, and a member only the notes they wrote. It first shows the note; once the caller confirms, it removes the note, which cannot be undone, and returns its id.",
        who_may_call=(UserRole.ADMIN, UserRole.MEMBER),
        asks_first=True,
    ),
)
async def remove_note(
    note_id: NoteID,
    body: RemoveNoteRequest,
    user: Annotated[AuthenticatedUser, Depends(get_user)],
    use_case: Annotated[RemoveNoteUseCase, Depends(get_remove_note_use_case)],
    tokens: Annotated[ConfirmationTokens, Depends(get_confirmation_tokens)],
) -> ConfirmationRequired[NoteRead] | NoteRemoved:
    is_admin = user.user_role == UserRole.ADMIN

    async def preview() -> NoteRead:
        return await use_case.preview(
            organization_id=user.organization_id, user_id=user.uid, is_admin=is_admin, note_id=note_id
        )

    async def act() -> NoteRemoved:
        await use_case.execute(
            organization_id=user.organization_id, user_id=user.uid, is_admin=is_admin, note_id=note_id
        )
        return NoteRemoved(note_id=note_id)

    return await tokens.ask_first(
        user_id=user.uid,
        tool="remove_note",
        tool_input=RemoveNoteInput(note_id=note_id),
        confirmation=body.confirmation,
        now=datetime.now(UTC),
        preview=preview,
        act=act,
    )
