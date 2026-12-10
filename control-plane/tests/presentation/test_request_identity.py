import os
from typing import Annotated

import httpx
import pytest
from fastapi import APIRouter, Depends, FastAPI
from pytest_mock import MockerFixture

from control_plane._testutils.deployables import a_service
from control_plane.application.errors import ApplicationError, ApplicationErrorType
from control_plane.presentation.api.app import create_server_app
from control_plane.presentation.dependencies import get_request_identity

A_SERVICE = a_service()


@pytest.fixture(autouse=True)
def _component_environment(mocker: MockerFixture) -> None:  # pyright: ignore[reportUnusedFunction]
    mocker.patch.dict(
        os.environ, {"SERVICE": A_SERVICE, "COMPONENT_TYPE": "server", "COMPONENT_NAME": f"server-{A_SERVICE}"}
    )
    mocker.patch("control_plane.presentation.api.error_handling.asyncio.sleep")


async def test_a_request_run_again_after_a_conflict_keeps_its_identity() -> None:
    seen: list[str] = []

    async with __client(seen, conflicts=1) as client:
        await client.post(f"/rest/{A_SERVICE}/step")

    assert len(seen) == 2 and seen[0] == seen[1]


async def test_two_requests_without_a_key_have_different_identities() -> None:
    seen: list[str] = []

    async with __client(seen, conflicts=0) as client:
        await client.post(f"/rest/{A_SERVICE}/step")
        await client.post(f"/rest/{A_SERVICE}/step")

    assert len(seen) == 2 and seen[0] != seen[1]


async def test_a_request_with_an_idempotency_key_is_identified_by_it() -> None:
    seen: list[str] = []

    async with __client(seen, conflicts=0) as client:
        await client.post(f"/rest/{A_SERVICE}/step", headers={"Idempotency-Key": "turn-1"})

    assert seen == ["turn-1"]


def __client(seen: list[str], *, conflicts: int) -> httpx.AsyncClient:
    router = APIRouter()
    remaining = [conflicts]

    @router.post("/step")
    async def step(request: Annotated[str, Depends(get_request_identity)]) -> None:  # pyright: ignore[reportUnusedFunction]
        seen.append(request)
        if remaining[0] > 0:
            remaining[0] -= 1
            raise ApplicationError(error_type=ApplicationErrorType.TRANSACTION_CONFLICT, message="written meanwhile")

    app: FastAPI = create_server_app(description="", routers=[router])
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
