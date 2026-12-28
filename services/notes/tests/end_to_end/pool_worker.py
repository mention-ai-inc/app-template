import sys

from control_plane._testutils.cache import FakeAsyncCache
from control_plane.infrastructure.persistence.cache.base import AsyncCache
from control_plane.presentation.api.runner import run_pool
from library.presentation.service.triggers import pool as triggers
from notes_service.presentation.dependencies.infrastructure_services import get_summarizer
from notes_service.presentation.pools import executors, listeners
from tests.stubs.services import FakeSummarizer

POOLS = {"trigger": triggers.app, "listener": listeners.app, "executor": executors.app}

if __name__ == "__main__":
    app = POOLS[sys.argv[1]]
    cache = FakeAsyncCache()
    app.dependency_overrides[AsyncCache] = lambda: cache
    app.dependency_overrides[get_summarizer] = FakeSummarizer
    run_pool(app=app)
