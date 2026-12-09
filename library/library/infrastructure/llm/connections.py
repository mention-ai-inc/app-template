import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import suppress

import httpx2

IDLE_CONNECTION_SECONDS = 15 * 60
MAX_CONNECTIONS = 1000
MAX_IDLE_CONNECTIONS = 100
PROVIDER_LIMITS = httpx2.Limits(
    max_connections=MAX_CONNECTIONS,
    max_keepalive_connections=MAX_IDLE_CONNECTIONS,
    keepalive_expiry=IDLE_CONNECTION_SECONDS,
)


class PerEventLoop[KeyT, ValueT]:
    def __init__(
        self,
        build: Callable[[KeyT], ValueT],
        /,
        *,
        close: Callable[[ValueT], Awaitable[object]] | None = None,
    ) -> None:
        self.__build = build
        self.__close = close
        self.__built: dict[asyncio.AbstractEventLoop, dict[KeyT, ValueT]] = {}
        self.__until_loop_finishes: dict[asyncio.AbstractEventLoop, AsyncGenerator[None]] = {}

    def __call__(self, key: KeyT, /) -> ValueT:
        loop = asyncio.get_running_loop()
        if loop not in self.__built:
            self.__release_closed_loops()
            self.__built[loop] = {}
            self.__until_loop_finishes[loop] = self.__release_when_loop_finishes(loop)
            with suppress(StopIteration):
                self.__until_loop_finishes[loop].asend(None).send(None)
        built = self.__built[loop]
        if key not in built:
            built[key] = self.__build(key)
        return built[key]

    def cache_clear(self) -> None:
        self.__built.clear()
        self.__until_loop_finishes.clear()

    async def __release_when_loop_finishes(self, loop: asyncio.AbstractEventLoop, /) -> AsyncGenerator[None]:
        try:
            yield
        finally:
            self.__until_loop_finishes.pop(loop, None)
            built = self.__built.pop(loop, {})
            if self.__close is not None:
                await asyncio.gather(*(self.__close(value) for value in built.values()))

    def __release_closed_loops(self) -> None:
        for loop in [loop for loop in self.__built if loop.is_closed()]:
            self.__built.pop(loop)
            self.__until_loop_finishes.pop(loop, None)
