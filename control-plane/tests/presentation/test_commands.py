import base64
import json
from collections.abc import Mapping

import httpx
import pytest
from fastapi import APIRouter, Depends, FastAPI
from pytest_mock import MockerFixture

from control_plane._testutils.deployables import a_service
from control_plane.presentation.api.commands import publish_command_result
from control_plane.providers.local.messaging import LocalEventBus, LocalTaskQueue

A_SERVICE = a_service()


@pytest.fixture(autouse=True)
def _command_results_go_to_the_in_memory_bus() -> None:  # pyright: ignore[reportUnusedFunction]
    LocalEventBus.clear()


async def test_a_command_result_names_the_attempt_the_provider_reads_from_the_delivery(mocker: MockerFixture) -> None:
    def attempt_of(
        _: LocalTaskQueue,
        headers: Mapping[str, str],
        /,
    ) -> int:
        return int(headers["x-test-attempt"])

    mocker.patch.object(LocalTaskQueue, "delivery_attempt", attempt_of)

    await __deliver_command(headers={"x-test-attempt": "3", "x-cloudtasks-taskretrycount": "7"})

    assert __published_attempts() == [3]


async def test_a_command_delivered_locally_is_its_first_attempt() -> None:
    await __deliver_command(headers={"x-cloudtasks-taskretrycount": "7"})

    assert __published_attempts() == [1]


def __published_attempts() -> list[int]:
    return [json.loads(base64.b64decode(message.data))["attempt"] for message in LocalEventBus.published]


async def __deliver_command(*, headers: dict[str, str]) -> None:
    async def endpoint() -> dict[str, str]:
        return {}

    router = APIRouter(dependencies=[Depends(publish_command_result)])
    router.add_api_route("/commands/summarize_note", endpoint, methods=["POST"])
    app = FastAPI()
    app.include_router(router)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/commands/summarize_note",
            params={"command_id": "command_1"},
            headers={"x-invoking-service": A_SERVICE, **headers},
        )

    assert response.status_code == 200
