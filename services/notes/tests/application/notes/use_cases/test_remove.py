import pytest

from control_plane.domain.errors import DomainError
from control_plane.domain.value_objects.users import OrganizationID, UserID
from library._testutils.unit_of_work import FakeUnitOfWork
from library.domain.value_objects.notes import NoteID
from notes_service.application.notes.use_cases.remove import RemoveNoteUseCase
from notes_service.domain.aggregates.note.aggregate import Note
from notes_service.domain.aggregates.note.value_objects import NoteBody, NoteTitle
from tests.stubs.repositories import InMemoryNoteRepository


async def test_preview_shows_the_note_without_removing_it() -> None:
    note_repository = InMemoryNoteRepository()
    note = __make_note()
    await note_repository.seed(note, organization_id=__org())

    read = await __build_use_case(note_repository).preview(
        organization_id=__org(), user_id=__author(), is_admin=False, note_id=note.id
    )

    assert (read.id, read.title, read.is_summarizing) == (note.id, note.title, True)
    assert await note_repository.exists(note.id, organization_id=__org())


async def test_preview_refuses_another_member() -> None:
    note_repository = InMemoryNoteRepository()
    note = __make_note()
    await note_repository.seed(note, organization_id=__org())

    with pytest.raises(DomainError):
        await __build_use_case(note_repository).preview(
            organization_id=__org(), user_id=UserID("user_2"), is_admin=False, note_id=note.id
        )


async def test_execute_removes_the_authors_note() -> None:
    note_repository = InMemoryNoteRepository()
    note = __make_note()
    await note_repository.seed(note, organization_id=__org())

    await __build_use_case(note_repository).execute(
        organization_id=__org(), user_id=__author(), is_admin=False, note_id=note.id
    )

    assert not await note_repository.exists(note.id, organization_id=__org())


async def test_execute_lets_an_admin_remove_another_members_note() -> None:
    note_repository = InMemoryNoteRepository()
    note = __make_note()
    await note_repository.seed(note, organization_id=__org())

    await __build_use_case(note_repository).execute(
        organization_id=__org(), user_id=UserID("user_2"), is_admin=True, note_id=note.id
    )

    assert not await note_repository.exists(note.id, organization_id=__org())


async def test_execute_refuses_another_member_and_keeps_the_note() -> None:
    note_repository = InMemoryNoteRepository()
    note = __make_note()
    await note_repository.seed(note, organization_id=__org())

    with pytest.raises(DomainError):
        await __build_use_case(note_repository).execute(
            organization_id=__org(), user_id=UserID("user_2"), is_admin=False, note_id=note.id
        )

    assert await note_repository.exists(note.id, organization_id=__org())


async def test_execute_returns_early_when_the_note_is_already_removed() -> None:
    note_repository = InMemoryNoteRepository()

    await __build_use_case(note_repository).execute(
        organization_id=__org(), user_id=__author(), is_admin=False, note_id=NoteID()
    )

    assert await note_repository.list_ids(organization_id=__org()) == []


def __build_use_case(note_repository: InMemoryNoteRepository) -> RemoveNoteUseCase:
    return RemoveNoteUseCase(note_repository=note_repository, unit_of_work=FakeUnitOfWork())


def __org() -> OrganizationID:
    return OrganizationID("org_1")


def __author() -> UserID:
    return UserID("user_1")


def __make_note() -> Note:
    return Note.create(
        organization_id=__org(),
        author_id=__author(),
        title=NoteTitle("Release plan"),
        body=NoteBody("Ship on Tuesday after the QA pass."),
    )
