import pytest


@pytest.fixture(autouse=True)
def _no_deployment_named_by_the_shell(monkeypatch: pytest.MonkeyPatch) -> None:  # pyright: ignore[reportUnusedFunction]
    for name in ("FEATURE_ENVIRONMENT", "SERVICE", "LOCAL_STATE_PATH"):
        monkeypatch.delenv(name, raising=False)
