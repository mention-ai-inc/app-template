import asyncio

import httpx2
import pytest
from pydantic_ai.models import Model
from pydantic_ai.models.google import GoogleModel
from pytest_mock import MockerFixture

import library.infrastructure.llm.model as model_module
from library.domain.value_objects.llm import EmbeddingModelName, LLMModelName
from library.infrastructure.llm.connections import IDLE_CONNECTION_SECONDS, PROVIDER_LIMITS
from library.infrastructure.llm.embed import shared_embedder
from library.infrastructure.llm.model import llm_model, shared_google_http_client, shared_provider


@pytest.fixture(autouse=True)
def provider_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-test")


def test_provider_connections_stay_open_for_minutes() -> None:
    assert PROVIDER_LIMITS.keepalive_expiry == IDLE_CONNECTION_SECONDS
    assert IDLE_CONNECTION_SECONDS >= 10 * 60


async def test_a_model_is_built_once_per_event_loop() -> None:
    first = llm_model(LLMModelName.GEMINI_35_FLASH_LITE)

    assert isinstance(first, GoogleModel)
    assert llm_model(LLMModelName.GEMINI_35_FLASH_LITE) is first
    assert await asyncio.to_thread(asyncio.run, __flash_lite()) is not first


async def test_every_google_model_and_embedder_shares_one_provider() -> None:
    flash = llm_model(LLMModelName.GEMINI_36_FLASH)
    lite = llm_model(LLMModelName.GEMINI_35_FLASH_LITE)
    embedder = shared_embedder((EmbeddingModelName.GEMINI_EMBEDDING_001, 768))

    assert isinstance(flash, GoogleModel) and isinstance(lite, GoogleModel)
    assert flash.provider is lite.provider is shared_provider("google")
    assert shared_embedder((EmbeddingModelName.GEMINI_EMBEDDING_001, 768)) is embedder
    assert getattr(embedder.model, "_provider") is shared_provider("google")


async def test_the_google_provider_is_given_the_long_lived_pool_with_the_default_timeouts(
    mocker: MockerFixture,
) -> None:
    built = mocker.spy(model_module, "create_async_httpx2_client")

    model_module.build_google_http_client(None)

    assert built.call_args.kwargs == {"limits": PROVIDER_LIMITS}
    assert shared_google_http_client(None).timeout == httpx2.Timeout(600, connect=5)


async def test_any_other_provider_is_inferred_by_name(mocker: MockerFixture) -> None:
    inferred = mocker.patch.object(model_module, "infer_provider")

    assert shared_provider("other") is inferred.return_value
    inferred.assert_called_once_with("other")


async def __flash_lite() -> Model:
    return llm_model(LLMModelName.GEMINI_35_FLASH_LITE)
