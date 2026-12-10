from __future__ import annotations

import pkgutil

import pytest

from backfills import migrations
from backfills.registry import Backfill, discover, get


@pytest.mark.usefixtures("stub_backfills")
def test_discover_returns_every_backfill_in_the_migrations_package() -> None:
    assert [backfill.name for backfill in discover()] == ["stamp-widget-colour"]
    assert all(isinstance(backfill, Backfill) for backfill in discover())


@pytest.mark.usefixtures("stub_backfills")
def test_get_returns_named_backfill() -> None:
    assert get("stamp-widget-colour").name == "stamp-widget-colour"


@pytest.mark.usefixtures("stub_backfills")
def test_get_raises_on_unknown_name() -> None:
    with pytest.raises(SystemExit, match="Available: stamp-widget-colour"):
        get("does-not-exist")


def test_every_shipped_backfill_is_discovered() -> None:
    shipped = list(pkgutil.iter_modules(migrations.__path__))

    assert len(discover()) == len(shipped)
