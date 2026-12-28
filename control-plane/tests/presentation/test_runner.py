from collections.abc import Generator
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from pytest_mock import MockerFixture

from control_plane.presentation.api.runner import run, run_pool
from control_plane.providers.local.provider import PROVIDER as LOCAL_PROVIDER
from control_plane.providers.registry import reset_cloud_provider, set_cloud_provider


@pytest.fixture(autouse=True)
def _local_provider() -> Generator[None]:  # pyright: ignore[reportUnusedFunction]
    set_cloud_provider(LOCAL_PROVIDER)
    yield
    reset_cloud_provider()


@pytest.fixture
def pool() -> FastAPI:
    app = FastAPI()

    @app.post("/commands/summarize_note", name="summarize_note")
    async def summarize_note() -> None: ...

    return app


def _options(gunicorn: MagicMock, /) -> dict[str, Any]:
    _, options = gunicorn.call_args.args
    return options


def test_a_server_binds_8080_and_discards_gunicorn_errors_by_default(
    pool: FastAPI, mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("PORT", raising=False)
    monkeypatch.delenv("GUNICORN_HOST", raising=False)
    monkeypatch.delenv("GUNICORN_ERROR_LOG", raising=False)
    gunicorn = mocker.patch("control_plane.presentation.api.runner.__FastAPIGunicornApplication")

    run(app=pool)

    assert _options(gunicorn)["bind"] == "0.0.0.0:8080"
    assert _options(gunicorn)["errorlog"] == "/dev/null"


@pytest.mark.parametrize(("host", "address"), [("127.0.0.1", "127.0.0.1:8080"), ("", "0.0.0.0:8080")])
def test_the_environment_names_the_host_unless_it_is_empty(
    pool: FastAPI, mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch, host: str, address: str
) -> None:
    monkeypatch.setenv("HOST", "shell.example.com")
    monkeypatch.setenv("GUNICORN_HOST", host)
    monkeypatch.delenv("PORT", raising=False)
    gunicorn = mocker.patch("control_plane.presentation.api.runner.__FastAPIGunicornApplication")

    run(app=pool)

    assert _options(gunicorn)["bind"] == address


def test_the_environment_names_the_port_and_the_error_log(
    pool: FastAPI, mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GUNICORN_HOST", raising=False)
    monkeypatch.setenv("PORT", "8123")
    monkeypatch.setenv("GUNICORN_ERROR_LOG", "-")
    gunicorn = mocker.patch("control_plane.presentation.api.runner.__FastAPIGunicornApplication")

    run(app=pool)

    assert _options(gunicorn)["bind"] == "0.0.0.0:8123"
    assert _options(gunicorn)["errorlog"] == "-"


def test_a_push_provider_serves_the_pool_over_http(pool: FastAPI, mocker: MockerFixture) -> None:
    gunicorn = mocker.patch("control_plane.presentation.api.runner.__FastAPIGunicornApplication")

    run_pool(app=pool)

    assert gunicorn.called


def test_a_server_is_never_handed_to_a_driver(pool: FastAPI, mocker: MockerFixture) -> None:
    async def driver(*, app: FastAPI, routes: dict[str, str]) -> None:  # noqa: ARG001
        raise AssertionError("a server must always serve over HTTP")

    gunicorn = mocker.patch("control_plane.presentation.api.runner.__FastAPIGunicornApplication")
    mocker.patch.object(LOCAL_PROVIDER, "pool_driver", return_value=driver)

    run(app=pool)

    assert gunicorn.called


def test_a_pull_provider_runs_its_driver_instead_of_serving(pool: FastAPI, mocker: MockerFixture) -> None:
    delivered: list[dict[str, str]] = []

    async def driver(*, app: FastAPI, routes: dict[str, str]) -> None:  # noqa: ARG001
        delivered.append(routes)

    gunicorn = mocker.patch("control_plane.presentation.api.runner.__FastAPIGunicornApplication")
    mocker.patch.object(LOCAL_PROVIDER, "pool_driver", return_value=driver)

    run_pool(app=pool)

    assert delivered == [{"summarize_note": "/commands/summarize_note"}]
    assert not gunicorn.called
