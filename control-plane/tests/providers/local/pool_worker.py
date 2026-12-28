import asyncio
import os
import sys
import time
from datetime import UTC, datetime, timedelta

from fastapi import Request

from control_plane.presentation.api.app import executor, executor_pool
from control_plane.presentation.api.runner import run_pool
from control_plane.providers.local.pools import LocalPoolDriver
from control_plane.providers.local.provider import LocalProvider
from control_plane.providers.registry import set_cloud_provider

ROUTE = "handle"
HANDLING_SECONDS = 0.02

_ready_after_processor_seconds = 0.0


class ProviderInTheFuture(LocalProvider):
    def pool_driver(self) -> LocalPoolDriver:
        ahead = timedelta(seconds=float(os.environ["CLOCK_AHEAD_SECONDS"]))
        return LocalPoolDriver(now=lambda: datetime.now(UTC) + ahead)


def _say(word: str, /) -> None:
    print(word, flush=True)


async def _handle(request: Request) -> None:
    label = (await request.json())["label"]
    _say(f"started {label}")
    if sys.argv[1] == "hang":
        await asyncio.Event().wait()
    await asyncio.sleep(float(sys.argv[2]) if len(sys.argv) > 2 else HANDLING_SECONDS)
    _say(f"finished {label}")


async def _say_ready() -> None:
    global _ready_after_processor_seconds
    _say("ready")
    _ready_after_processor_seconds = time.process_time()


async def _say_closed() -> None:
    _say(f"used {time.process_time() - _ready_after_processor_seconds}")
    _say("closed")


if __name__ == "__main__":
    set_cloud_provider(ProviderInTheFuture())
    run_pool(app=executor_pool({ROUTE: executor(_handle, preloader=_say_ready, on_shutdown=_say_closed)}))
