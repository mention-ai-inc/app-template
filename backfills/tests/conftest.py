from collections.abc import Generator
from typing import Any

import pytest

from backfills import _audit, registry
from control_plane._testutils.users_client import FakeUsersClient
from control_plane.application.audit.context import get_audit_context
from control_plane.application.ports.users import Organization
from control_plane.domain.value_objects.users import OrganizationID
from control_plane.infrastructure.audit.publisher import AuditEventPublisher
from control_plane.providers.local.provider import PROVIDER as LOCAL_PROVIDER
from control_plane.providers.registry import reset_cloud_provider, set_cloud_provider
from tests import stub_migrations


class RecordingPublisher:
    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []
        self.fail = False


@pytest.fixture(autouse=True)
def _no_deployment_named_by_the_shell(monkeypatch: pytest.MonkeyPatch) -> None:  # pyright: ignore[reportUnusedFunction]
    for name in ("FEATURE_ENVIRONMENT", "SERVICE", "LOCAL_STATE_PATH"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def stub_backfills(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(registry, "migrations", stub_migrations)


@pytest.fixture
def on_the_local_provider() -> Generator[None]:
    set_cloud_provider(LOCAL_PROVIDER)
    yield
    reset_cloud_provider()


@pytest.fixture
def published(monkeypatch: pytest.MonkeyPatch, on_the_local_provider: None) -> RecordingPublisher:  # noqa: ARG001
    recording = RecordingPublisher()

    async def record(self: AuditEventPublisher, **kwargs: Any) -> None:
        if recording.fail:
            raise RuntimeError("the audit store refused the write")
        context = get_audit_context()
        assert context is not None
        recording.records.append(
            {**kwargs, "actor": context.actor, "source": context.source, "service": self._service}  # pyright: ignore[reportPrivateUsage]
        )

    monkeypatch.setattr(AuditEventPublisher, "quick_save", record)
    return recording


@pytest.fixture
def organizations(monkeypatch: pytest.MonkeyPatch) -> None:
    users = FakeUsersClient(
        organizations={
            OrganizationID(name): Organization.model_construct(id=OrganizationID(name)) for name in ("org_1", "org_2")
        }
    )
    monkeypatch.setattr(_audit, "get_users_client", lambda: users)
