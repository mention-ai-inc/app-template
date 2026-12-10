from collections.abc import Generator

import pytest
from azure_conformance import install, operator_entry

from tests.application.ports.conformance.providers import ProviderUnderTest
from tests.application.ports.conformance.test_operator_auth import *  # noqa: F403


@pytest.fixture
def provider_under_test(monkeypatch: pytest.MonkeyPatch) -> Generator[ProviderUnderTest]:
    yield from install(operator_entry(monkeypatch))
