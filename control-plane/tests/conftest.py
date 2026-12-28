import os
from collections.abc import Iterator

import logfire
import pytest
import sentry_sdk
from logfire.testing import CaptureLogfire, IncrementalIdGenerator, TimeGenerator
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from pytest_mock import MockerFixture

from control_plane._testutils.sentry import CapturingTransport
from control_plane.infrastructure.sentry import init_sentry
from control_plane.logs import configure_logfire, withhold_words_from_exception


@pytest.fixture(autouse=True)
def _no_deployment_named_by_the_shell(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("FEATURE_ENVIRONMENT", "SERVICE", "LOCAL_STATE_PATH"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def capfire(capfire: CaptureLogfire) -> Iterator[CaptureLogfire]:
    logfire.configure(
        send_to_logfire=False,
        console=False,
        distributed_tracing=False,
        advanced=logfire.AdvancedOptions(
            id_generator=IncrementalIdGenerator(),
            ns_timestamp_generator=TimeGenerator(),
            exception_callback=withhold_words_from_exception,
        ),
        additional_span_processors=[SimpleSpanProcessor(capfire.exporter)],
    )
    yield capfire
    configure_logfire()


@pytest.fixture
def sentry_transport(mocker: MockerFixture) -> Iterator[CapturingTransport]:
    mocker.patch.dict(os.environ, {"SENTRY_DSN": "https://public@o0.ingest.sentry.io/0"})
    init_sentry()
    transport = CapturingTransport()
    sentry_sdk.get_client().transport = transport
    yield transport
    sentry_sdk.init(dsn="", auto_enabling_integrations=False)
