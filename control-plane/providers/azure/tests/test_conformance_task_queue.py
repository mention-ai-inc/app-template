from collections.abc import Generator

import pytest
from azure_conformance import install, service_bus_entry, service_bus_queues

from tests.application.ports.conformance.providers import ProviderUnderTest
from tests.application.ports.conformance.test_task_queue import *  # noqa: F403


@pytest.fixture
def provider_under_test(monkeypatch: pytest.MonkeyPatch) -> Generator[ProviderUnderTest]:
    service_bus_queues(monkeypatch)
    yield from install(service_bus_entry())
