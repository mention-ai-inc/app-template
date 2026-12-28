import os
import signal
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Callable, Generator
from pathlib import Path

import pytest

from control_plane._testutils.deployables import a_service
from control_plane.providers.local.deliveries import Delivery, DeliveryState, LocalDeliveries, consumer_name
from control_plane.providers.local.messaging import LocalTaskQueue
from control_plane.providers.local.pools import LEASE
from control_plane.providers.local.state import STATE_PATH_VARIABLE, shared_state
from tests.providers.local.pool_worker import ROUTE

A_SERVICE = a_service()
CONSUMER = consumer_name(deployable=A_SERVICE, route=ROUTE)
CONTROL_PLANE = Path(__file__).parents[3]
TASKS = 60
DEADLINE_SECONDS = 30
IDLE_SECONDS = 2
IDLE_CPU_SHARE = 0.1

type StartPool = Callable[..., subprocess.Popen[str]]


@pytest.fixture
def start_pool(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[StartPool]:
    monkeypatch.setenv(STATE_PATH_VARIABLE, f"{tmp_path / 'state.sqlite3'}")
    monkeypatch.setenv("SERVICE", A_SERVICE)
    monkeypatch.setenv("COMPONENT_TYPE", "executor")
    pools: list[subprocess.Popen[str]] = []

    def start(*arguments: str, ahead_seconds: float = 0) -> subprocess.Popen[str]:
        pool = subprocess.Popen(
            [sys.executable, "-m", "tests.providers.local.pool_worker", *arguments],
            cwd=CONTROL_PLANE,
            env={**os.environ, "CLOCK_AHEAD_SECONDS": f"{ahead_seconds}"},
            stdout=subprocess.PIPE,
            text=True,
        )
        pools.append(pool)
        assert _next_line(pool) == "ready"
        return pool

    yield start
    for pool in pools:
        pool.kill()
        pool.communicate()
    shared_state().close()


def _next_line(pool: subprocess.Popen[str], /) -> str:
    assert pool.stdout is not None
    return pool.stdout.readline().strip()


def _stop(pool: subprocess.Popen[str], /) -> list[str]:
    pool.send_signal(signal.SIGTERM)
    output, _ = pool.communicate(timeout=DEADLINE_SECONDS)
    assert pool.returncode == 0
    return output.splitlines()


def _deliveries() -> list[Delivery]:
    return LocalDeliveries().of(consumer=CONSUMER)


def _wait_until_all_done(count: int, /) -> None:
    gives_up_at = time.monotonic() + DEADLINE_SECONDS
    while [delivery.state for delivery in _deliveries()].count(DeliveryState.DONE) < count:
        assert time.monotonic() < gives_up_at, _deliveries()
        time.sleep(0.05)


async def _add_task(label: str, /) -> None:
    await LocalTaskQueue(shared_state).add_task(
        handled_by=A_SERVICE, task=ROUTE, body={"label": label}, headers={"x-invoking-service": A_SERVICE}
    )


async def test_two_pools_share_the_work_and_never_the_same_delivery(start_pool: StartPool) -> None:
    labels = [f"{index}" for index in range(TASKS)]
    pools = [start_pool("answer"), start_pool("answer")]
    for label in labels:
        await _add_task(label)

    _wait_until_all_done(TASKS)

    outputs = [_stop(pool) for pool in pools]
    started = [Counter(line.split()[1] for line in output if line.startswith("started")) for output in outputs]
    assert started[0] + started[1] == Counter(labels)
    assert all(started)
    assert {delivery.attempts for delivery in _deliveries()} == {1}


async def test_a_delivery_whose_process_was_killed_is_repeated_once_its_lease_ends(start_pool: StartPool) -> None:
    await _add_task("a")
    crashing = start_pool("hang")
    assert _next_line(crashing) == "started a"
    crashing.kill()
    crashing.wait()

    before_the_lease_ends = start_pool("answer", ahead_seconds=LEASE.total_seconds() / 2)
    time.sleep(0.5)
    assert not any(line.startswith("started") for line in _stop(before_the_lease_ends))

    start_pool("answer", ahead_seconds=LEASE.total_seconds() + 1)
    _wait_until_all_done(1)
    assert [delivery.attempts for delivery in _deliveries()] == [2]


@pytest.mark.parametrize("received", [signal.SIGTERM, signal.SIGINT])
async def test_a_stopped_pool_finishes_what_it_started_and_takes_nothing_new(
    start_pool: StartPool, received: signal.Signals
) -> None:
    pool = start_pool("answer", "0.5")
    await _add_task("a")
    assert _next_line(pool) == "started a"

    pool.send_signal(received)
    time.sleep(0.2)
    await _add_task("b")

    output, _ = pool.communicate(timeout=DEADLINE_SECONDS)
    assert pool.returncode == 0
    finished, *_, closed = output.splitlines()
    assert (finished, closed) == ("finished a", "closed")
    assert [delivery.state for delivery in _deliveries()] == [DeliveryState.DONE]


def test_an_idle_pool_uses_little_processor_time(start_pool: StartPool) -> None:
    idle = start_pool("answer")
    time.sleep(IDLE_SECONDS)

    (used, closed) = _stop(idle)

    assert closed == "closed"
    assert float(used.removeprefix("used ")) < IDLE_SECONDS * IDLE_CPU_SHARE
