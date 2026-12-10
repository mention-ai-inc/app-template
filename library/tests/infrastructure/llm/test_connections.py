import asyncio
import gc
import os
import threading
import weakref
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx2
import pytest

from library.infrastructure.llm.connections import PROVIDER_LIMITS, PerEventLoop

RUNS = 30


class Ok(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        pass


@pytest.fixture
def local_url() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Ok)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}/"
    server.shutdown()
    server.server_close()
    thread.join()


def test_a_finished_loop_closes_and_releases_its_clients(local_url: str) -> None:
    shared = PerEventLoop(__build_client, close=httpx2.AsyncClient.aclose)
    loops: list[weakref.ref[asyncio.AbstractEventLoop]] = []
    clients: list[weakref.ref[httpx2.AsyncClient]] = []

    async def request() -> None:
        client = shared(None)
        loops.append(weakref.ref(asyncio.get_running_loop()))
        clients.append(weakref.ref(client))
        assert shared(None) is client
        assert (await client.get(local_url)).status_code == 200

    asyncio.run(request())
    gc.collect()
    descriptors_after_first = __open_descriptors()
    for _ in range(RUNS):
        asyncio.run(request())
    gc.collect()

    assert all(loop() is None for loop in loops)
    assert all(client() is None for client in clients)
    assert __open_descriptors() <= descriptors_after_first


def test_each_finished_loop_awaits_the_close_of_what_it_built(local_url: str) -> None:
    closed: list[httpx2.AsyncClient] = []

    async def close(client: httpx2.AsyncClient) -> None:
        await client.aclose()
        closed.append(client)

    shared = PerEventLoop(__build_client, close=close)

    async def request() -> httpx2.AsyncClient:
        client = shared(None)
        await client.get(local_url)
        return client

    built = [asyncio.run(request()) for _ in range(3)]

    assert closed == built
    assert len({id(client) for client in built}) == 3
    assert all(client.is_closed for client in built)


def test_a_loop_closed_without_finishing_is_released_on_the_next_loop() -> None:
    shared = PerEventLoop(__build_client)
    loop = asyncio.new_event_loop()
    first = loop.run_until_complete(__shared_client(shared))
    loop.close()
    loop_ref = weakref.ref(loop)
    del loop

    second = asyncio.run(__shared_client(shared))
    gc.collect()

    assert second is not first
    assert loop_ref() is None


def test_there_is_no_client_without_a_running_loop() -> None:
    shared = PerEventLoop(__build_client)

    with pytest.raises(RuntimeError):
        shared(None)


def __build_client(_: None, /) -> httpx2.AsyncClient:
    return httpx2.AsyncClient(limits=PROVIDER_LIMITS)


async def __shared_client(shared: PerEventLoop[None, httpx2.AsyncClient], /) -> httpx2.AsyncClient:
    return shared(None)


def __open_descriptors() -> int:
    return len(os.listdir("/dev/fd"))
