import asyncio
import os
import subprocess
import sys
import time
from collections.abc import Callable, Generator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from control_plane.domain.value_objects.users import OrganizationID, UserID
from control_plane.infrastructure.users import ClerkRole
from control_plane.presentation.api.app import create_server_app
from control_plane.presentation.auth.types import AuthenticatedUser
from control_plane.providers.local.database import LocalDatabase
from control_plane.providers.local.provider import PROVIDER as LOCAL_PROVIDER
from control_plane.providers.local.state import STATE_PATH_VARIABLE, shared_state
from control_plane.providers.registry import reset_cloud_provider, set_cloud_provider
from library.presentation.auth.user import get_user
from notes_service.presentation.servers.rest.routers.notes.routes import notes_router

SERVICE_DIRECTORY = Path(__file__).parents[2]
POOL_KINDS = ("trigger", "listener", "executor")
NOTES_PATH = "/rest/notes/notes"
DEADLINE_SECONDS = 30
POLL_SECONDS = 0.05

type Pools = list[subprocess.Popen[bytes]]


@pytest.fixture
def pools(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[Pools]:
    monkeypatch.setenv(STATE_PATH_VARIABLE, f"{tmp_path / 'state.sqlite3'}")
    monkeypatch.setenv("CLOUD_PROVIDER", "local")
    monkeypatch.setenv("FEATURE_ENVIRONMENT", "local")
    monkeypatch.setenv("REDIS_PASSWORD", "unused")
    monkeypatch.setenv("COMPONENT_TYPE", "server")
    monkeypatch.setenv("COMPONENT_NAME", "rest")
    set_cloud_provider(LOCAL_PROVIDER)
    started = [
        subprocess.Popen(
            [sys.executable, "-m", "tests.end_to_end.pool_worker", kind],
            cwd=SERVICE_DIRECTORY,
            env={**os.environ, "COMPONENT_TYPE": kind, "COMPONENT_NAME": f"{kind}s"},
        )
        for kind in POOL_KINDS
    ]
    yield started
    for pool in started:
        pool.kill()
        pool.wait()
    shared_state().close()
    reset_cloud_provider()


async def test_a_created_note_is_summarized_by_the_pools_and_its_command_succeeds(pools: Pools) -> None:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=__server()), base_url="http://test") as client:
        created = await client.post(NOTES_PATH, json={"title": "Release plan", "body": "Ship on Tuesday."})
        assert (created.status_code, created.json()["is_summarizing"]) == (200, True)

        await __wait_until(lambda: [command["success"] for command in __commands()] == [True], pools=pools)

        listed = await client.get(NOTES_PATH)

    (note,) = listed.json()["notes"]
    assert (note["id"], note["is_summarizing"], note["summary"]) == (created.json()["id"], False, "Ship on Tuesday.")
    (command,) = __commands()
    assert (command["name"], command["attempt_count"]) == ("SummarizeNote", 1)
    assert command["processed_at"] is not None


async def __wait_until(reached: Callable[[], bool], /, *, pools: Pools) -> None:
    gives_up_at = time.monotonic() + DEADLINE_SECONDS
    while not reached():
        assert [pool.poll() for pool in pools] == [None] * len(pools), "a pool stopped by itself"
        assert time.monotonic() < gives_up_at, __commands()
        await asyncio.sleep(POLL_SECONDS)


def __commands() -> list[dict[str, Any]]:
    return [document.data for document in LocalDatabase.read_all(collection_id="localnotes_commands").values()]


def __server() -> FastAPI:
    app = create_server_app(description="Notes", routers=[notes_router], prefix="/rest/notes")
    app.dependency_overrides[get_user] = __user
    return app


def __user() -> AuthenticatedUser:
    return AuthenticatedUser.model_validate(
        {
            "token": "token",
            "uid": UserID("user_1"),
            "organization_id": OrganizationID("org_1"),
            "clerk_role": ClerkRole.MEMBER,
            "organization_public_metadata": {},
        }
    )
