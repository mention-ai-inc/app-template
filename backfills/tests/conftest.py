import pytest

from backfills import registry
from tests import stub_migrations


@pytest.fixture
def stub_backfills(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(registry, "migrations", stub_migrations)
