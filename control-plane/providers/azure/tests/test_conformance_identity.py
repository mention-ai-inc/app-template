from collections.abc import Generator

import pytest
from azure_conformance import identity_entry, install

from tests.application.ports.conformance.providers import ProviderUnderTest
from tests.application.ports.conformance.test_identity import *  # noqa: F403


@pytest.fixture
def provider_under_test(monkeypatch: pytest.MonkeyPatch) -> Generator[ProviderUnderTest]:
    yield from install(identity_entry(monkeypatch))
