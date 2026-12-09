from datetime import UTC, datetime

import httpx
import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute

from control_plane._testutils.cache import FakeAsyncCache
from control_plane._testutils.idempotency import InMemoryIdempotencyKeys
from control_plane.domain.value_objects.users import OrganizationID, UserID
from control_plane.infrastructure.users import ClerkRole
from control_plane.presentation.api.app import create_server_app
from control_plane.presentation.auth.confirmation import ConfirmationTokens
from control_plane.presentation.auth.types import AuthenticatedUser
from control_plane.presentation.dependencies import get_idempotency_keys
from control_plane.presentation.tools import TOOL_EXTENSION
from library._testutils.unit_of_work import FakeUnitOfWork
from library.domain.value_objects.notes import NoteID
from library.presentation.auth.user import get_user
from notes_service.application.notes.dtos import NoteRead
from notes_service.application.notes.use_cases.create import CreateNoteUseCase
from notes_service.application.notes.use_cases.list import ListNotesUseCase
from notes_service.application.notes.use_cases.remove import RemoveNoteUseCase
from notes_service.domain.aggregates.note.aggregate import Note
from notes_service.domain.aggregates.note.value_objects import NoteBody, NoteSummary, NoteTitle
from notes_service.presentation.dependencies.infrastructure_services import get_confirmation_tokens
from notes_service.presentation.dependencies.use_cases.notes import (
    get_create_note_use_case,
    get_list_notes_use_case,
    get_remove_note_use_case,
)
from notes_service.presentation.servers.rest.routers.notes.routes import notes_router
from tests.stubs.queries import InMemoryNoteQueryService
from tests.stubs.repositories import InMemoryNoteRepository


@pytest.fixture(autouse=True)
def _component_environment(monkeypatch: pytest.MonkeyPatch) -> None:  # pyright: ignore[reportUnusedFunction]
    monkeypatch.setenv("COMPONENT_TYPE", "server")
    monkeypatch.setenv("COMPONENT_NAME", "rest")


async def test_list_notes_returns_the_organizations_notes() -> None:
    note = NoteRead(
        id=NoteID(),
        title=NoteTitle("Release plan"),
        is_summarizing=False,
        summary=NoteSummary("Ship on Tuesday."),
        created_at=datetime(2026, 9, 11, tzinfo=UTC),
    )
    app = __build_app(query_service=InMemoryNoteQueryService(notes={__org(): [note]}))

    async with __client(app) as client:
        response = await client.get("/rest/notes/notes")

    assert response.status_code == 200
    assert response.json() == {
        "notes": [
            {
                "id": note.id,
                "title": "Release plan",
                "is_summarizing": False,
                "summary": "Ship on Tuesday.",
                "created_at": "2026-09-11T00:00:00Z",
            }
        ]
    }


async def test_create_note_saves_it_for_the_authenticated_user() -> None:
    note_repository = InMemoryNoteRepository()
    app = __build_app(note_repository=note_repository)

    async with __client(app) as client:
        response = await client.post("/rest/notes/notes", json={"title": "Release plan", "body": "Ship on Tuesday."})

    assert response.status_code == 200
    created = response.json()
    assert (created["title"], created["is_summarizing"], created["summary"]) == ("Release plan", True, None)
    saved = await note_repository.quick_get(NoteID(created["id"]), organization_id=__org())
    assert (saved.author_id, saved.body) == ("user_1", "Ship on Tuesday.")


def test_the_contract_names_operations_after_their_routes() -> None:
    schema = __build_app().openapi()

    assert schema["paths"]["/rest/notes/notes"]["get"]["operationId"] == "list_notes"
    assert schema["paths"]["/rest/notes/notes"]["post"]["operationId"] == "create_note"
    assert schema["paths"]["/rest/notes/notes"]["post"]["summary"] == "Create a note"
    assert list(schema["paths"]["/rest/notes/notes"]["post"]["responses"]) == ["200"]
    assert schema["paths"]["/rest/notes/notes"]["get"]["security"] == [{"HTTPBearer": []}]


def test_every_notes_route_is_a_tool_any_member_may_call() -> None:
    tools = {
        (method, route.path): route.openapi_extra[TOOL_EXTENSION]
        for route in notes_router.routes
        if isinstance(route, APIRoute) and route.openapi_extra
        for method in route.methods or ()
    }

    assert {key: (tool["name"], tool["who_may_call"], tool["asks_first"]) for key, tool in tools.items()} == {
        ("GET", "/notes"): ("list_notes", ["admin", "member"], False),
        ("POST", "/notes"): ("create_note", ["admin", "member"], False),
        ("DELETE", "/notes/{note_id}"): ("remove_note", ["admin", "member"], True),
    }


async def test_create_note_repeated_with_its_idempotency_key_creates_one_note() -> None:
    note_repository = InMemoryNoteRepository()
    app = __build_app(note_repository=note_repository)
    request = {"title": "Release plan", "body": "Ship on Tuesday."}

    async with __client(app) as client:
        first = await client.post("/rest/notes/notes", json=request, headers={"Idempotency-Key": "key-1"})
        repeat = await client.post("/rest/notes/notes", json=request, headers={"Idempotency-Key": "key-1"})

    assert (first.status_code, repeat.status_code) == (200, 200)
    assert repeat.json() == first.json()
    assert repeat.headers["Idempotent-Replayed"] == "true"
    assert len(await note_repository.list_ids(organization_id=__org())) == 1


async def test_remove_note_previews_then_removes_once_confirmed() -> None:
    note_repository = InMemoryNoteRepository()
    note = __make_note()
    await note_repository.seed(note, organization_id=__org())
    app = __build_app(note_repository=note_repository)

    async with __client(app) as client:
        asked = await client.request("DELETE", f"/rest/notes/notes/{note.id}", json={"confirmation": None})
        kept = await note_repository.exists(note.id, organization_id=__org())
        removed = await client.request(
            "DELETE", f"/rest/notes/notes/{note.id}", json={"confirmation": asked.json()["confirmation"]}
        )

    assert asked.status_code == 200
    assert asked.json()["preview"] == {
        "id": note.id,
        "title": "Release plan",
        "is_summarizing": True,
        "summary": None,
        "created_at": note.created_at.isoformat().replace("+00:00", "Z"),
    }
    assert kept
    assert (removed.status_code, removed.json()) == (200, {"note_id": note.id})
    assert not await note_repository.exists(note.id, organization_id=__org())


async def test_remove_note_refuses_a_confirmation_for_another_note() -> None:
    note_repository = InMemoryNoteRepository()
    first, second = __make_note(), __make_note()
    await note_repository.seed(first, organization_id=__org())
    await note_repository.seed(second, organization_id=__org())
    app = __build_app(note_repository=note_repository)

    async with __client(app) as client:
        asked = await client.request("DELETE", f"/rest/notes/notes/{first.id}", json={"confirmation": None})
        refused = await client.request(
            "DELETE", f"/rest/notes/notes/{second.id}", json={"confirmation": asked.json()["confirmation"]}
        )

    assert refused.status_code >= 400
    assert await note_repository.exists(second.id, organization_id=__org())


async def test_create_note_rejects_a_blank_title() -> None:
    app = __build_app()

    async with __client(app) as client:
        response = await client.post("/rest/notes/notes", json={"title": "  ", "body": "Ship on Tuesday."})

    assert response.status_code == 400


def __org() -> OrganizationID:
    return OrganizationID("org_1")


def __user() -> AuthenticatedUser:
    return AuthenticatedUser.model_validate(
        {
            "token": "token",
            "uid": UserID("user_1"),
            "organization_id": __org(),
            "clerk_role": ClerkRole.MEMBER,
            "organization_public_metadata": {},
        }
    )


def __build_app(
    *,
    note_repository: InMemoryNoteRepository | None = None,
    query_service: InMemoryNoteQueryService | None = None,
) -> FastAPI:
    app = create_server_app(description="Notes", routers=[notes_router], prefix="/rest/notes")
    app.dependency_overrides[get_user] = __user
    idempotency_keys = InMemoryIdempotencyKeys()
    app.dependency_overrides[get_idempotency_keys] = lambda: idempotency_keys
    tokens = ConfirmationTokens(cache=FakeAsyncCache(), secret="test-secret")
    app.dependency_overrides[get_confirmation_tokens] = lambda: tokens
    app.dependency_overrides[get_remove_note_use_case] = lambda: RemoveNoteUseCase(
        note_repository=note_repository or InMemoryNoteRepository(), unit_of_work=FakeUnitOfWork()
    )
    app.dependency_overrides[get_create_note_use_case] = lambda: CreateNoteUseCase(
        note_repository=note_repository or InMemoryNoteRepository(), unit_of_work=FakeUnitOfWork()
    )
    app.dependency_overrides[get_list_notes_use_case] = lambda: ListNotesUseCase(
        note_query_service=query_service or InMemoryNoteQueryService()
    )
    return app


def __make_note() -> Note:
    return Note.create(
        organization_id=__org(),
        author_id=UserID("user_1"),
        title=NoteTitle("Release plan"),
        body=NoteBody("Ship on Tuesday."),
    )


def __client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
