import asyncio
import json
import os
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any
from unittest.mock import MagicMock

import httpx
import jwt
import pytest
from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Request
from pydantic import BaseModel
from pytest_mock import MockerFixture

from control_plane._testutils.deployables import a_service
from control_plane._testutils.idempotency import InMemoryIdempotencyKeys
from control_plane.application.idempotency import ClaimStatus, KeyClaim
from control_plane.domain.errors import DomainError, DomainErrorType
from control_plane.domain.value_objects.users import OrganizationID, UserID, UserRole
from control_plane.logs import WITHHELD_WORDS
from control_plane.presentation.api.app import create_server_app
from control_plane.presentation.api.idempotency import IdempotencyKeyPolicy
from control_plane.presentation.auth.caller import remember_caller
from control_plane.presentation.dependencies import get_idempotency_keys
from control_plane.presentation.idempotency import (
    IDEMPOTENCY_EXTENSION,
    Idempotency,
    OutcomeUnknownError,
    declared_idempotency,
    idempotent,
)
from control_plane.presentation.tools import TOOL_EXTENSION, tool
from control_plane.presentation.withheld_words import WITHHELD_WORDS_EXTENSION, withheld_words

A_SERVICE = a_service()

SPOKEN = "the quarterly churn number is seventeen percent"


class Invited(BaseModel):
    invited: int


class Line(BaseModel):
    text: str


LONGER_THAN_KEPT = "x" * (IdempotencyKeyPolicy.MAX_KEPT_BYTES + 1)


class Calls:
    def __init__(self) -> None:
        self.count = 0
        self.error: Exception | None = None
        self.release: asyncio.Event | None = None


@pytest.fixture(autouse=True)
def _component_environment(mocker: MockerFixture) -> None:  # pyright: ignore[reportUnusedFunction]
    mocker.patch.dict(
        os.environ, {"SERVICE": A_SERVICE, "COMPONENT_TYPE": "server", "COMPONENT_NAME": f"server-{A_SERVICE}"}
    )


@pytest.fixture
def keys() -> InMemoryIdempotencyKeys:
    return InMemoryIdempotencyKeys()


@pytest.fixture
def calls() -> Calls:
    return Calls()


def test_a_declared_route_carries_the_extension_in_its_schema(keys: InMemoryIdempotencyKeys, calls: Calls) -> None:
    schema = __app(keys, calls).openapi()

    assert schema["paths"][f"/rest/{A_SERVICE}/messages"]["post"][IDEMPOTENCY_EXTENSION] == {"at_most_once": True}
    assert IDEMPOTENCY_EXTENSION not in schema["paths"][f"/rest/{A_SERVICE}/invite"]["post"]


def test_a_writing_tool_honours_the_key_without_declaring_it() -> None:
    declared_tool = tool(name="invite", description="Invite.", who_may_call=(UserRole.ADMIN,), asks_first=False)

    assert declared_idempotency(declared_tool, ["POST"]) == Idempotency(at_most_once=False)
    assert declared_idempotency(declared_tool, ["GET"]) is None
    assert declared_idempotency({**declared_tool, **idempotent(at_most_once=True)}, ["POST"]) == Idempotency(
        at_most_once=True
    )
    assert declared_idempotency(withheld_words(), ["POST"]) is None


async def test_a_repeated_tool_call_returns_the_first_response_without_running_again(
    keys: InMemoryIdempotencyKeys, calls: Calls
) -> None:
    async with __client(keys, calls) as client:
        first = await client.post(f"/rest/{A_SERVICE}/invite", headers=__headers(key="toolu_1"))
        second = await client.post(f"/rest/{A_SERVICE}/invite", headers=__headers(key="toolu_1"))

    assert first.status_code == second.status_code == 200
    assert first.json() == second.json() == {"invited": 1}
    assert second.headers["Idempotent-Replayed"] == "true"
    assert calls.count == 1


async def test_a_tool_call_without_a_key_runs_every_time(keys: InMemoryIdempotencyKeys, calls: Calls) -> None:
    async with __client(keys, calls) as client:
        await client.post(f"/rest/{A_SERVICE}/invite", headers=__headers(key=None))
        second = await client.post(f"/rest/{A_SERVICE}/invite", headers=__headers(key=None))

    assert second.json() == {"invited": 2}
    assert keys.claims == {}


async def test_a_reading_tool_ignores_the_key(keys: InMemoryIdempotencyKeys, calls: Calls) -> None:
    async with __client(keys, calls) as client:
        await client.get(f"/rest/{A_SERVICE}/invited", headers=__headers(key="toolu_1"))
        second = await client.get(f"/rest/{A_SERVICE}/invited", headers=__headers(key="toolu_1"))

    assert second.json() == {"invited": 2}
    assert keys.claims == {}


async def test_a_key_longer_than_allowed_is_refused(keys: InMemoryIdempotencyKeys, calls: Calls) -> None:
    async with __client(keys, calls) as client:
        refused = await client.post(f"/rest/{A_SERVICE}/invite", headers=__headers(key="k" * 256))

    assert refused.status_code == 400
    assert calls.count == 0


async def test_the_same_key_from_another_member_runs_again(keys: InMemoryIdempotencyKeys, calls: Calls) -> None:
    async with __client(keys, calls) as client:
        await client.post(f"/rest/{A_SERVICE}/invite", headers=__headers(key="toolu_1", member="user_a"))
        second = await client.post(f"/rest/{A_SERVICE}/invite", headers=__headers(key="toolu_1", member="user_b"))

    assert second.json() == {"invited": 2}


async def test_the_same_key_on_another_route_runs_again(keys: InMemoryIdempotencyKeys, calls: Calls) -> None:
    async with __client(keys, calls) as client:
        await client.post(f"/rest/{A_SERVICE}/invite", headers=__headers(key="toolu_1"))
        second = await client.post(f"/rest/{A_SERVICE}/messages", headers=__headers(key="toolu_1"))

    assert second.json() == {"invited": 2}


async def test_the_same_key_for_another_chosen_organization_runs_again(
    keys: InMemoryIdempotencyKeys, calls: Calls
) -> None:
    async with __client(keys, calls) as client:
        await client.post(f"/rest/{A_SERVICE}/invite", headers=__headers(key="toolu_1", acts_for="org_1"))
        second = await client.post(f"/rest/{A_SERVICE}/invite", headers=__headers(key="toolu_1", acts_for="org_2"))

    assert second.json() == {"invited": 2}
    assert "Idempotent-Replayed" not in second.headers


async def test_the_key_follows_the_chosen_organization_not_the_token_s(
    keys: InMemoryIdempotencyKeys, calls: Calls
) -> None:
    async with __client(keys, calls) as client:
        await client.post(
            f"/rest/{A_SERVICE}/invite", headers=__headers(key="toolu_1", token_organization="org_1", acts_for="org_2")
        )
        second = await client.post(
            f"/rest/{A_SERVICE}/invite", headers=__headers(key="toolu_1", token_organization="org_9", acts_for="org_2")
        )

    assert second.json() == {"invited": 1}
    assert second.headers["Idempotent-Replayed"] == "true"


async def test_a_refused_call_releases_its_key_so_a_retry_runs(keys: InMemoryIdempotencyKeys, calls: Calls) -> None:
    calls.error = DomainError(error_type=DomainErrorType.VALIDATION_ERROR, message="no seats")

    async with __client(keys, calls) as client:
        refused = await client.post(f"/rest/{A_SERVICE}/invite", headers=__headers(key="toolu_1"))
        calls.error = None
        retried = await client.post(f"/rest/{A_SERVICE}/invite", headers=__headers(key="toolu_1"))

    assert refused.status_code == 400
    assert retried.json() == {"invited": 2}


async def test_a_call_that_fails_unexpectedly_may_run_again(keys: InMemoryIdempotencyKeys, calls: Calls) -> None:
    calls.error = RuntimeError("boom")

    async with __client(keys, calls) as client:
        failed = await client.post(f"/rest/{A_SERVICE}/invite", headers=__headers(key="toolu_1"))
        calls.error = None
        retried = await client.post(f"/rest/{A_SERVICE}/invite", headers=__headers(key="toolu_1"))

    assert failed.status_code == 500
    assert retried.json() == {"invited": 2}


async def test_an_unauthenticated_request_neither_claims_nor_replays(
    keys: InMemoryIdempotencyKeys, calls: Calls
) -> None:
    async with __client(keys, calls) as client:
        await client.post(f"/rest/{A_SERVICE}/invite", headers=__headers(key="toolu_1"))
        refused = await client.post(
            f"/rest/{A_SERVICE}/invite", headers={**__headers(key="toolu_1"), "X-Signed-In": "no"}
        )

    assert refused.status_code == 401
    assert calls.count == 1


async def test_a_repeat_while_the_first_runs_waits_for_its_response(
    keys: InMemoryIdempotencyKeys, calls: Calls, mocker: MockerFixture
) -> None:
    mocker.patch.object(IdempotencyKeyPolicy, "POLL_SECONDS", 0.01)
    calls.release = asyncio.Event()

    async with __client(keys, calls) as client:
        first = asyncio.create_task(client.post(f"/rest/{A_SERVICE}/invite", headers=__headers(key="toolu_1")))
        await asyncio.sleep(0.05)
        second = asyncio.create_task(client.post(f"/rest/{A_SERVICE}/invite", headers=__headers(key="toolu_1")))
        await asyncio.sleep(0.05)
        calls.release.set()
        responses = await asyncio.gather(first, second)

    assert [response.json() for response in responses] == [{"invited": 1}, {"invited": 1}]
    assert calls.count == 1


async def test_a_repeat_told_to_retry_when_the_first_outlasts_the_wait(
    keys: InMemoryIdempotencyKeys, calls: Calls, mocker: MockerFixture
) -> None:
    mocker.patch.object(IdempotencyKeyPolicy, "POLL_SECONDS", 0.01)
    mocker.patch.object(IdempotencyKeyPolicy, "WAIT_FOR_CLAIM", timedelta(seconds=0.05))
    calls.release = asyncio.Event()

    async with __client(keys, calls) as client:
        first = asyncio.create_task(client.post(f"/rest/{A_SERVICE}/invite", headers=__headers(key="toolu_1")))
        await asyncio.sleep(0.02)
        second = await client.post(f"/rest/{A_SERVICE}/invite", headers=__headers(key="toolu_1"))
        calls.release.set()
        await first

    assert second.status_code == 409
    assert "Retry-After" in second.headers
    assert second.headers["Idempotency-Key-Status"] == "in_progress"
    assert calls.count == 1


async def test_a_claim_abandoned_past_its_lease_is_taken_over(keys: InMemoryIdempotencyKeys, calls: Calls) -> None:
    async with __client(keys, calls) as client:
        await client.post(f"/rest/{A_SERVICE}/invite", headers=__headers(key="toolu_1"))
        [key_id] = keys.claims
        keys.claims[key_id] = KeyClaim(
            status=ClaimStatus.CLAIMED, claimed_at=datetime.now(UTC) - timedelta(hours=1), response=None
        )
        retried = await client.post(f"/rest/{A_SERVICE}/invite", headers=__headers(key="toolu_1"))

    assert retried.json() == {"invited": 2}


async def test_an_at_most_once_post_that_timed_out_is_never_repeated(
    keys: InMemoryIdempotencyKeys, calls: Calls
) -> None:
    calls.error = httpx.ReadTimeout("no reply")

    async with __client(keys, calls) as client:
        failed = await client.post(f"/rest/{A_SERVICE}/messages", headers=__headers(key="push_1"))
        calls.error = None
        retried = await client.post(f"/rest/{A_SERVICE}/messages", headers=__headers(key="push_1"))

    assert failed.status_code == 500
    assert retried.status_code == 410
    assert retried.headers["Idempotency-Key-Status"] == "outcome_unknown"
    assert calls.count == 1


async def test_an_outcome_the_provider_left_unknown_is_answered_gone_and_never_repeated(
    keys: InMemoryIdempotencyKeys, calls: Calls
) -> None:
    calls.error = OutcomeUnknownError("the provider timed out after receiving it")

    async with __client(keys, calls) as client:
        failed = await client.post(f"/rest/{A_SERVICE}/messages", headers=__headers(key="push_1"))
        calls.error = None
        retried = await client.post(f"/rest/{A_SERVICE}/messages", headers=__headers(key="push_1"))

    assert failed.status_code == retried.status_code == 410
    assert failed.headers["Idempotency-Key-Status"] == "outcome_unknown"
    assert calls.count == 1


async def test_an_at_most_once_post_the_provider_refused_runs_again(
    keys: InMemoryIdempotencyKeys, calls: Calls
) -> None:
    calls.error = HTTPException(status_code=503, detail="refused", headers={"Retry-After": "30"})

    async with __client(keys, calls) as client:
        refused = await client.post(f"/rest/{A_SERVICE}/messages", headers=__headers(key="push_1"))
        calls.error = None
        retried = await client.post(f"/rest/{A_SERVICE}/messages", headers=__headers(key="push_1"))
        repeated = await client.post(f"/rest/{A_SERVICE}/messages", headers=__headers(key="push_1"))

    assert refused.status_code == 503
    assert refused.headers["Retry-After"] == "30"
    assert retried.json() == repeated.json() == {"invited": 2}
    assert calls.count == 2


async def test_an_at_most_once_claim_abandoned_past_its_lease_is_not_taken_over(
    keys: InMemoryIdempotencyKeys, calls: Calls
) -> None:
    async with __client(keys, calls) as client:
        await client.post(f"/rest/{A_SERVICE}/messages", headers=__headers(key="push_1"))
        [key_id] = keys.claims
        keys.claims[key_id] = KeyClaim(
            status=ClaimStatus.CLAIMED, claimed_at=datetime.now(UTC) - timedelta(hours=1), response=None
        )
        retried = await client.post(f"/rest/{A_SERVICE}/messages", headers=__headers(key="push_1"))

    assert retried.status_code == 410
    assert calls.count == 1


async def test_an_at_most_once_answer_too_large_to_keep_is_never_repeated(
    keys: InMemoryIdempotencyKeys, calls: Calls
) -> None:
    async with __client(keys, calls) as client:
        first = await client.post(f"/rest/{A_SERVICE}/messages/long", headers=__headers(key="push_1"))
        retried = await client.post(f"/rest/{A_SERVICE}/messages/long", headers=__headers(key="push_1"))

    assert first.status_code == 200
    assert retried.status_code == 410
    assert retried.headers["Idempotency-Key-Status"] == "outcome_unknown"
    assert calls.count == 1


async def test_a_tool_answer_too_large_to_keep_releases_its_key(keys: InMemoryIdempotencyKeys, calls: Calls) -> None:
    async with __client(keys, calls) as client:
        await client.post(f"/rest/{A_SERVICE}/long", headers=__headers(key="toolu_1"))
        retried = await client.post(f"/rest/{A_SERVICE}/long", headers=__headers(key="toolu_1"))

    assert retried.status_code == 200
    assert calls.count == 2
    assert keys.claims == {}


async def test_a_withheld_route_replays_without_logging_its_words(
    keys: InMemoryIdempotencyKeys, calls: Calls, mocker: MockerFixture
) -> None:
    request_logger: MagicMock = mocker.patch("control_plane.presentation.api.error_handling.logger")

    async with __client(keys, calls) as client:
        first = await client.post(f"/rest/{A_SERVICE}/lines", headers=__headers(key="toolu_1"), json={"text": SPOKEN})
        second = await client.post(f"/rest/{A_SERVICE}/lines", headers=__headers(key="toolu_1"), json={"text": SPOKEN})

    assert first.json() == second.json() == {"text": SPOKEN}
    assert second.headers["Idempotent-Replayed"] == "true"
    assert calls.count == 1
    logged = __logged(request_logger.info)
    assert [entry["context"]["idempotency_outcome"] for entry in logged] == ["claimed", "replayed"]
    assert all(SPOKEN not in json.dumps(entry) for entry in logged)
    assert all(entry["request_body"] == WITHHELD_WORDS for entry in logged)


async def test_one_router_serves_its_idempotent_tools_in_every_app_built_from_it(
    keys: InMemoryIdempotencyKeys, calls: Calls
) -> None:
    router = __router(calls)
    declared = list(router.routes)

    first_app, second_app = __served(keys, router), __served(keys, router)

    for app, key in ((first_app, "toolu_1"), (second_app, "toolu_2")):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            first = await client.post(f"/rest/{A_SERVICE}/lines", headers=__headers(key=key), json={"text": SPOKEN})
            second = await client.post(f"/rest/{A_SERVICE}/lines", headers=__headers(key=key), json={"text": SPOKEN})
        assert first.status_code == second.status_code == 200
        assert second.headers["Idempotent-Replayed"] == "true"
    assert calls.count == 2
    assert router.routes == declared
    assert first_app.openapi()["paths"] == second_app.openapi()["paths"]
    lines = first_app.openapi()["paths"][f"/rest/{A_SERVICE}/lines"]["post"]
    assert lines[TOOL_EXTENSION]["name"] == "note_line"
    assert lines[WITHHELD_WORDS_EXTENSION] is True
    assert first_app.openapi()["paths"][f"/rest/{A_SERVICE}/messages"]["post"][IDEMPOTENCY_EXTENSION] == {
        "at_most_once": True
    }


def __app(keys: InMemoryIdempotencyKeys, calls: Calls) -> FastAPI:
    return __served(keys, __router(calls))


def __served(keys: InMemoryIdempotencyKeys, router: APIRouter) -> FastAPI:
    app: FastAPI = create_server_app(description="", routers=[router])
    app.dependency_overrides[get_idempotency_keys] = lambda: keys
    return app


def __router(calls: Calls) -> APIRouter:
    async def signed_in(
        request: Request,
        x_signed_in: Annotated[str, Header()] = "yes",
        x_acts_for: Annotated[str | None, Header()] = None,
    ) -> None:
        if x_signed_in != "yes":
            raise HTTPException(status_code=401, detail="Sign in.")
        if x_acts_for is not None:
            remember_caller(request, user_id=UserID("user_a"), organization_id=OrganizationID(x_acts_for))

    async def run() -> Invited:
        calls.count += 1
        if calls.release is not None:
            await calls.release.wait()
        if calls.error is not None:
            raise calls.error
        return Invited(invited=calls.count)

    router = APIRouter(dependencies=[Depends(signed_in)])

    @router.post(
        "/invite",
        openapi_extra=tool(name="invite", description="Invite.", who_may_call=(UserRole.ADMIN,), asks_first=False),
    )
    async def invite() -> Invited:  # pyright: ignore[reportUnusedFunction]
        return await run()

    @router.get(
        "/invited",
        openapi_extra=tool(name="invited", description="Invited.", who_may_call=(UserRole.ADMIN,), asks_first=False),
    )
    async def invited() -> Invited:  # pyright: ignore[reportUnusedFunction]
        return await run()

    @router.post("/messages", openapi_extra=idempotent(at_most_once=True))
    async def post_message() -> Invited:  # pyright: ignore[reportUnusedFunction]
        return await run()

    @router.post("/messages/long", openapi_extra=idempotent(at_most_once=True))
    async def post_long_message() -> Line:  # pyright: ignore[reportUnusedFunction]
        await run()
        return Line(text=LONGER_THAN_KEPT)

    @router.post(
        "/long",
        openapi_extra=tool(name="long", description="Long.", who_may_call=(UserRole.ADMIN,), asks_first=False),
    )
    async def long() -> Line:  # pyright: ignore[reportUnusedFunction]
        await run()
        return Line(text=LONGER_THAN_KEPT)

    @router.post(
        "/lines",
        openapi_extra={
            **tool(name="note_line", description="Note a line.", who_may_call=(UserRole.MEMBER,), asks_first=False),
            **withheld_words(),
        },
    )
    async def note_line(line: Line) -> Line:  # pyright: ignore[reportUnusedFunction]
        await run()
        return line

    return router


def __client(keys: InMemoryIdempotencyKeys, calls: Calls) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=__app(keys, calls)), base_url="http://test")


def __headers(
    *, key: str | None, member: str = "user_a", token_organization: str = "org_1", acts_for: str | None = None
) -> dict[str, str]:
    token = jwt.encode(
        {"sub": member, "org_id": token_organization}, "a-test-signing-secret-of-32-bytes", algorithm="HS256"
    )
    return {
        "Authorization": f"Bearer {token}",
        **({"Idempotency-Key": key} if key is not None else {}),
        **({"X-Acts-For": acts_for} if acts_for is not None else {}),
    }


def __logged(method: MagicMock) -> list[dict[str, Any]]:
    return [json.loads(call.args[-1]) for call in method.call_args_list]
