import asyncio
import json
import logging
import os
import signal
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

import pytest
from azure.cosmos.exceptions import CosmosHttpResponseError
from fastapi import FastAPI, Request, Response
from mocks import FakeChangeFeedContainer, LeaseContainer
from pytest_mock import MockerFixture

from control_plane._testutils.deployables import a_service
from control_plane.logs import SIMPLE_LOGGER_NAME
from control_plane.presentation.api.environment import ComponentType
from control_plane_provider_azure.documents import DOCUMENT_TYPE_FIELD
from control_plane_provider_azure.pools import AzurePoolDriver, change_feed_backoff_seconds, pause
from control_plane_provider_azure.settings import CHANGE_FEED_TRIGGERS_JSON

SERVICE = a_service().value
TRIGGER = "submit_command"
TRIGGER_PATH = f"/triggers/{TRIGGER}"
LEASES = f"{SERVICE}-submit-command-leases"
DOCUMENT_TYPE = f"{SERVICE}_commands"
POLL_SECONDS = 0.01
MAX_BACKOFF_SECONDS = 0.04
RUN_TIMEOUT_SECONDS = 5
RENEWAL_SECONDS = 0.02
LONGER_THAN_A_RENEWAL_SECONDS = 0.1

type Respond = Callable[[str, list[str]], Awaitable[int]]


def change(item_id: str, /) -> dict[str, Any]:
    return {"id": item_id, DOCUMENT_TYPE_FIELD: DOCUMENT_TYPE}


def terminate_this_process() -> None:
    os.kill(os.getpid(), signal.SIGTERM)


def a_trigger(received: list[str], respond: Respond, /) -> FastAPI:
    app = FastAPI()

    @app.post(TRIGGER_PATH, name=TRIGGER)
    async def trigger(request: Request) -> Response:
        item_id = (await request.json())["id"]
        received.append(item_id)
        return Response(status_code=await respond(item_id, received))

    return app


class Pool:
    def __init__(
        self,
        mocker: MockerFixture,
        monkeypatch: pytest.MonkeyPatch,
        feed: FakeChangeFeedContainer,
        *,
        max_delivery_attempts: int = 5,
    ) -> None:
        self.feed = feed
        self.leases = LeaseContainer()
        self.pauses: list[float] = []
        monkeypatch.setenv("COMPONENT_TYPE", ComponentType.TRIGGER.value)
        monkeypatch.setenv(
            CHANGE_FEED_TRIGGERS_JSON,
            json.dumps(
                {
                    f"{SERVICE}:{TRIGGER}": {
                        "trigger_name": TRIGGER,
                        "container_name": SERVICE,
                        "lease_container_name": LEASES,
                        "document_type": DOCUMENT_TYPE,
                        "max_delivery_attempts": max_delivery_attempts,
                    }
                }
            ),
        )
        monkeypatch.setattr("control_plane_provider_azure.pools.CHANGE_FEED_POLL_SECONDS", POLL_SECONDS)
        monkeypatch.setattr("control_plane_provider_azure.pools.CHANGE_FEED_MAX_BACKOFF_SECONDS", MAX_BACKOFF_SECONDS)
        monkeypatch.setattr("control_plane_provider_azure.pools.LEASE_RENEWAL_SECONDS", RENEWAL_SECONDS)
        containers: dict[str, Any] = {SERVICE: feed, LEASES: self.leases}

        def container(name: str) -> Any:
            return containers[name]

        mocker.patch("control_plane_provider_azure.pools.AzureClients.container", side_effect=container)

        async def recorded_pause(stopping: asyncio.Event, seconds: float, /) -> None:
            self.pauses.append(seconds)
            await pause(stopping, seconds)

        mocker.patch("control_plane_provider_azure.pools.pause", side_effect=recorded_pause)

    async def run(self, app: FastAPI, /) -> None:
        await asyncio.wait_for(AzurePoolDriver()(app=app, routes={TRIGGER: TRIGGER_PATH}), timeout=RUN_TIMEOUT_SECONDS)

    @property
    def continuation(self) -> str | None:
        return self.leases.items[TRIGGER]["continuation"]

    @property
    def parked(self) -> list[dict[str, Any]]:
        return [item for item_id, item in self.leases.items.items() if item_id != TRIGGER]


class TestAFailedDelivery:
    async def test_retries_from_the_page_it_failed_on_without_resending_the_pages_before_it(
        self, mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        pool = Pool(mocker, monkeypatch, FakeChangeFeedContainer(pages=[[change("a")], [change("b"), change("c")]]))

        async def respond(item_id: str, received: list[str]) -> int:
            if item_id != "b":
                return 200
            if received.count("b") == 3:
                terminate_this_process()
            return 500

        received: list[str] = []
        with caplog.at_level(logging.ERROR, logger=SIMPLE_LOGGER_NAME):
            await pool.run(a_trigger(received, respond))

        assert received == ["a", "b", "b", "b"]
        assert pool.continuation == "1"
        assert any(
            TRIGGER in record.message and "item b" in record.message and "3 consecutive failures" in record.message
            for record in caplog.records
        )

    async def test_backs_off_exponentially_up_to_a_bound_and_starts_again_after_a_success(
        self, mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pool = Pool(mocker, monkeypatch, FakeChangeFeedContainer(pages=[[change("a")], [change("b")], [change("c")]]))

        async def respond(item_id: str, received: list[str]) -> int:
            if item_id == "a" and received.count("a") < 5:
                return 500
            if item_id == "b" and received.count("b") == 1:
                return 500
            if item_id == "c":
                terminate_this_process()
                return 500
            return 200

        await pool.run(a_trigger([], respond))

        assert pool.pauses == [0.01, 0.02, 0.04, 0.04, 0.01, 0.01]

    def test_the_backoff_doubles_from_the_poll_interval_and_stops_at_its_bound(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("control_plane_provider_azure.pools.CHANGE_FEED_POLL_SECONDS", 2)
        monkeypatch.setattr("control_plane_provider_azure.pools.CHANGE_FEED_MAX_BACKOFF_SECONDS", 60)

        assert [change_feed_backoff_seconds(failures) for failures in range(1, 8)] == [2, 4, 8, 16, 32, 60, 60]


class TestAnItemThatNeverSucceeds:
    async def test_is_parked_after_its_attempts_and_the_items_after_it_are_delivered(
        self, mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        pool = Pool(
            mocker,
            monkeypatch,
            FakeChangeFeedContainer(pages=[[change("a")], [change("b"), change("c")]]),
            max_delivery_attempts=3,
        )

        async def respond(item_id: str, _: list[str]) -> int:
            if item_id == "b":
                return 500
            if item_id == "c":
                terminate_this_process()
            return 200

        received: list[str] = []
        with caplog.at_level(logging.ERROR, logger=SIMPLE_LOGGER_NAME):
            await pool.run(a_trigger(received, respond))

        assert received == ["a", "b", "b", "b", "c"]
        assert pool.continuation == "2"
        assert len(pool.parked) == 1
        parked = pool.parked[0]
        assert parked["trigger"] == TRIGGER
        assert parked["item"] == change("b")
        assert parked["failures"] == 3
        assert "500" in parked["reason"]
        assert datetime.fromisoformat(parked["parkedAt"]).tzinfo is not None
        assert any(
            TRIGGER in record.message and "parked" in record.message and "item b" in record.message
            for record in caplog.records
        )

    async def test_is_parked_before_the_continuation_moves_past_it(
        self, mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pool = Pool(mocker, monkeypatch, FakeChangeFeedContainer(pages=[[change("a")]]), max_delivery_attempts=1)
        upsert_item = pool.leases.upsert_item
        continuations_when_parked: list[str | None] = []

        async def park(*, body: dict[str, Any]) -> dict[str, Any]:
            continuations_when_parked.append(pool.continuation)
            terminate_this_process()
            return await upsert_item(body=body)

        monkeypatch.setattr(pool.leases, "upsert_item", park)

        async def respond(_: str, __: list[str]) -> int:
            return 500

        await pool.run(a_trigger([], respond))

        assert continuations_when_parked == [None]
        assert len(pool.parked) == 1

    async def test_that_cannot_be_parked_keeps_its_trigger_where_it_was(
        self, mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        pool = Pool(
            mocker,
            monkeypatch,
            FakeChangeFeedContainer(pages=[[change("a")], [change("b"), change("c")]]),
            max_delivery_attempts=2,
        )

        async def refuse(*, body: dict[str, Any]) -> dict[str, Any]:  # noqa: ARG001
            raise unavailable()

        monkeypatch.setattr(pool.leases, "upsert_item", refuse)

        async def respond(item_id: str, received: list[str]) -> int:
            if item_id == "b" and received.count("b") == 4:
                terminate_this_process()
            return 500 if item_id == "b" else 200

        received: list[str] = []
        with caplog.at_level(logging.ERROR, logger=SIMPLE_LOGGER_NAME):
            await pool.run(a_trigger(received, respond))

        assert "c" not in received
        assert pool.continuation == "1"
        assert pool.parked == []
        assert any("could not park" in record.message and "item b" in record.message for record in caplog.records)

    async def test_a_later_version_of_a_parked_item_is_still_delivered(
        self, mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        first = {**change("b"), "_lsn": 1}
        second = {**change("b"), "_lsn": 2}
        pool = Pool(mocker, monkeypatch, FakeChangeFeedContainer(pages=[[first, second]]), max_delivery_attempts=1)
        versions: list[int] = []

        async def respond(_: str, __: list[str]) -> int:
            versions.append(len(versions))
            if len(versions) == 1:
                return 500
            terminate_this_process()
            return 200

        received: list[str] = []
        await pool.run(a_trigger(received, respond))

        assert received == ["b", "b"]
        assert [parked["item"]["_lsn"] for parked in pool.parked] == [1]
        assert pool.continuation == "1"


class TestProgress:
    async def test_every_delivered_page_is_recorded_before_the_next_is_read(
        self, mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pool = Pool(mocker, monkeypatch, FakeChangeFeedContainer(pages=[[change("a")], [change("b")]]))
        continuations: list[str | None] = []

        async def respond(item_id: str, _: list[str]) -> int:
            continuations.append(pool.leases.items[TRIGGER]["continuation"])
            if item_id == "b":
                terminate_this_process()
            return 200

        await pool.run(a_trigger([], respond))

        assert continuations == [None, "1"]
        assert pool.continuation == "2"

    async def test_a_quiet_feed_still_renews_the_lease(
        self, mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        polls: list[str] = []
        feed = FakeChangeFeedContainer(pages=[])
        pool = Pool(mocker, monkeypatch, feed)

        def renewed_twice() -> None:
            polls.append(pool.leases.items[TRIGGER]["_etag"])
            if len(polls) == 3:
                terminate_this_process()

        feed.before_query = renewed_twice

        async def respond(_: str, __: list[str]) -> int:
            return 200

        await pool.run(a_trigger([], respond))

        assert len(set(polls)) == 3


class TestTheLeaseDuringABatch:
    async def test_is_renewed_while_a_handler_outlasts_the_renewal_interval(
        self, mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pool = Pool(mocker, monkeypatch, FakeChangeFeedContainer(pages=[[change("a")]]))
        etags: list[str] = []

        async def respond(_: str, __: list[str]) -> int:
            etags.append(pool.leases.items[TRIGGER]["_etag"])
            await asyncio.sleep(LONGER_THAN_A_RENEWAL_SECONDS)
            etags.append(pool.leases.items[TRIGGER]["_etag"])
            terminate_this_process()
            return 200

        await pool.run(a_trigger([], respond))

        assert etags[0] != etags[1]

    async def test_taken_over_mid_batch_stops_delivery_before_the_next_item(
        self, mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pool = Pool(mocker, monkeypatch, FakeChangeFeedContainer(pages=[[change("a"), change("b")]]))

        async def respond(_: str, __: list[str]) -> int:
            pool.leases.items[TRIGGER] = {
                "id": TRIGGER,
                "continuation": "theirs",
                "owner": "another replica",
                "renewedAt": datetime.now(UTC).isoformat(),
                "_etag": "taken",
            }
            await asyncio.sleep(LONGER_THAN_A_RENEWAL_SECONDS)
            asyncio.get_running_loop().call_later(LONGER_THAN_A_RENEWAL_SECONDS, terminate_this_process)
            return 200

        received: list[str] = []
        await pool.run(a_trigger(received, respond))

        assert received == ["a"]
        assert pool.continuation == "theirs"

    async def test_a_stopping_pool_delivers_nothing_after_the_item_in_flight(
        self, mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pool = Pool(mocker, monkeypatch, FakeChangeFeedContainer(pages=[[change("a"), change("b")]]))

        async def respond(_: str, __: list[str]) -> int:
            terminate_this_process()
            await asyncio.sleep(LONGER_THAN_A_RENEWAL_SECONDS)
            return 200

        received: list[str] = []
        await pool.run(a_trigger(received, respond))

        assert received == ["a"]
        assert pool.continuation is None
        assert pool.leases.items[TRIGGER]["owner"] is None


def unavailable() -> CosmosHttpResponseError:
    return CosmosHttpResponseError(status_code=503, message="Service Unavailable")


class TestTheTriggerPoolSurvives:
    async def test_a_change_feed_read_cosmos_refuses(
        self, mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        feed = FakeChangeFeedContainer(pages=[[change("a")]])
        pool = Pool(mocker, monkeypatch, feed)
        queries: list[None] = []

        def unavailable_once() -> None:
            queries.append(None)
            if len(queries) == 1:
                raise unavailable()

        feed.before_query = unavailable_once

        async def respond(_: str, __: list[str]) -> int:
            terminate_this_process()
            return 200

        received: list[str] = []
        await pool.run(a_trigger(received, respond))

        assert received == ["a"]
        assert pool.pauses[0] == POLL_SECONDS

    async def test_a_lease_read_cosmos_refuses(self, mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch) -> None:
        pool = Pool(mocker, monkeypatch, FakeChangeFeedContainer(pages=[[change("a")]]))
        read_item = pool.leases.read_item
        reads: list[None] = []

        async def unavailable_once(*, item: str, partition_key: str) -> dict[str, Any]:
            reads.append(None)
            if len(reads) == 1:
                raise unavailable()
            return await read_item(item=item, partition_key=partition_key)

        monkeypatch.setattr(pool.leases, "read_item", unavailable_once)

        async def respond(_: str, __: list[str]) -> int:
            terminate_this_process()
            return 200

        received: list[str] = []
        await pool.run(a_trigger(received, respond))

        assert received == ["a"]

    async def test_a_handler_that_raises_rather_than_answering(
        self, mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        pool = Pool(mocker, monkeypatch, FakeChangeFeedContainer(pages=[[change("a")]]))

        async def respond(_: str, received: list[str]) -> int:
            if len(received) == 1:
                raise RuntimeError("the handler blew up")
            terminate_this_process()
            return 200

        received: list[str] = []
        with caplog.at_level(logging.ERROR, logger=SIMPLE_LOGGER_NAME):
            await pool.run(a_trigger(received, respond))

        assert received == ["a", "a"]
        assert pool.continuation == "1"
        assert any("item a" in record.message and "RuntimeError" in record.message for record in caplog.records)
