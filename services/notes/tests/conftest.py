import pytest


@pytest.fixture(autouse=True)
def _the_service_and_no_deployment_named_by_the_shell(monkeypatch: pytest.MonkeyPatch) -> None:  # pyright: ignore[reportUnusedFunction]
    """Aggregates that emit commands read `SERVICE` from the environment."""
    for name in ("FEATURE_ENVIRONMENT", "LOCAL_STATE_PATH"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SERVICE", "notes")
