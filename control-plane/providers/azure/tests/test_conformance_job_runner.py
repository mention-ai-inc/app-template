from collections.abc import Generator

import pytest
from azure_conformance import install, runtime_entry

from control_plane_provider_azure.jobs import EXECUTION_VARIABLE, JOB_VARIABLE
from tests.application.ports.conformance.providers import ProviderUnderTest
from tests.application.ports.conformance.test_job_runner import test_outside_a_job_there_is_no_current_execution

__all__ = ["test_outside_a_job_there_is_no_current_execution"]


@pytest.fixture(autouse=True)
def _outside_a_job(monkeypatch: pytest.MonkeyPatch) -> None:  # pyright: ignore[reportUnusedFunction]
    monkeypatch.delenv(JOB_VARIABLE, raising=False)
    monkeypatch.delenv(EXECUTION_VARIABLE, raising=False)


@pytest.fixture
def provider_under_test() -> Generator[ProviderUnderTest]:
    yield from install(runtime_entry())
