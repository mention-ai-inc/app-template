import os
from collections.abc import Iterator
from typing import Annotated

import httpx
import jwt
import pytest
from fastapi import APIRouter, Depends, FastAPI, Header
from pydantic import BaseModel
from pytest_mock import MockerFixture

from control_plane._testutils.deployables import a_service
from control_plane._testutils.idempotency import InMemoryIdempotencyKeys
from control_plane.domain.value_objects.common import App, Service
from control_plane.domain.value_objects.users import UserRole
from control_plane.presentation.api.app import create_server_app
from control_plane.presentation.auth.client import client_of, client_token
from control_plane.presentation.auth.impersonation import generate_impersonation_token, get_impersonated_user
from control_plane.presentation.auth.types import AuthenticatedUser
from control_plane.presentation.dependencies import get_idempotency_keys
from control_plane.presentation.tools import tool
from control_plane.providers.local.provider import PROVIDER as LOCAL_PROVIDER
from control_plane.providers.registry import reset_cloud_provider, set_cloud_provider

A_SERVICE = a_service()


class Answer(BaseModel):
    answer: str


@pytest.fixture(autouse=True)
def _local_provider(mocker: MockerFixture) -> Iterator[None]:  # pyright: ignore[reportUnusedFunction]
    mocker.patch.dict(
        os.environ, {"SERVICE": A_SERVICE, "COMPONENT_TYPE": "server", "COMPONENT_NAME": f"server-{A_SERVICE}"}
    )
    set_cloud_provider(LOCAL_PROVIDER)
    yield
    reset_cloud_provider()


async def test_two_impersonated_members_of_one_organization_sending_one_key_are_two_requests() -> None:
    first = await generate_impersonation_token(calling_service=A_SERVICE, user_id="user_a", organization_id="org_1")
    second = await generate_impersonation_token(calling_service=A_SERVICE, user_id="user_b", organization_id="org_1")

    async with __client() as client:
        for_a = await client.post(f"/rest/{A_SERVICE}/as-member", headers=__headers(first, key="toolu_1"))
        for_b = await client.post(f"/rest/{A_SERVICE}/as-member", headers=__headers(second, key="toolu_1"))

    assert for_a.json() == {"answer": "user_a"}
    assert for_b.json() == {"answer": "user_b"}
    assert "Idempotent-Replayed" not in for_b.headers


async def test_one_impersonated_member_repeating_a_key_is_answered_with_the_first_response() -> None:
    token = await generate_impersonation_token(calling_service=A_SERVICE, user_id="user_a", organization_id="org_1")

    async with __client() as client:
        await client.post(f"/rest/{A_SERVICE}/as-member", headers=__headers(token, key="toolu_1"))
        repeated = await client.post(f"/rest/{A_SERVICE}/as-member", headers=__headers(token, key="toolu_1"))

    assert repeated.headers["Idempotent-Replayed"] == "true"


async def test_a_deployable_repeating_a_key_is_answered_with_the_first_response() -> None:
    token = await client_token(caller=A_SERVICE, called=A_SERVICE)

    async with __client() as client:
        first = await client.post(f"/rest/{A_SERVICE}/as-deployable", headers=__headers(token, key="cmd_1"))
        repeated = await client.post(f"/rest/{A_SERVICE}/as-deployable", headers=__headers(token, key="cmd_1"))

    assert first.json() == repeated.json() == {"answer": A_SERVICE}
    assert repeated.headers["Idempotent-Replayed"] == "true"


async def test_two_deployables_sending_one_key_are_two_requests() -> None:
    identity = LOCAL_PROVIDER.identity()
    tokens = [
        await identity.sign_jwt(identity=identity.service_identity(service=deployable), payload={})
        for deployable in (A_SERVICE, "billing")
    ]

    async with __client() as client:
        first = await client.post(f"/rest/{A_SERVICE}/unverified", headers=__headers(tokens[0], key="cmd_1"))
        second = await client.post(f"/rest/{A_SERVICE}/unverified", headers=__headers(tokens[1], key="cmd_1"))

    assert first.json() == {"answer": f"{A_SERVICE}@local.invalid"}
    assert second.json() == {"answer": "billing@local.invalid"}
    assert "Idempotent-Replayed" not in second.headers


def __client() -> httpx.AsyncClient:
    keys = InMemoryIdempotencyKeys()
    router = APIRouter()
    who = tool(name="who", description="Who.", who_may_call=(UserRole.ADMIN,), asks_first=False)

    @router.post("/as-member", openapi_extra=who)
    async def as_member(  # pyright: ignore[reportUnusedFunction]
        user: Annotated[AuthenticatedUser, Depends(get_impersonated_user)],
    ) -> Answer:
        return Answer(answer=user.uid)

    @router.post("/as-deployable", openapi_extra=who)
    async def as_deployable(  # pyright: ignore[reportUnusedFunction]
        caller: Annotated[Service | App, Depends(client_of(A_SERVICE, callers=[A_SERVICE]))],
    ) -> Answer:
        return Answer(answer=str(caller))

    @router.post("/unverified", openapi_extra=who)
    async def unverified(authorization: Annotated[str, Header()]) -> Answer:  # pyright: ignore[reportUnusedFunction]
        token = authorization.removeprefix("Bearer ")
        return Answer(answer=jwt.decode(token, options={"verify_signature": False})["iss"])

    app: FastAPI = create_server_app(description="", routers=[router])
    app.dependency_overrides[get_idempotency_keys] = lambda: keys
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def __headers(token: str, /, *, key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "Idempotency-Key": key}
