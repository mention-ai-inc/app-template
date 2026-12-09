from typing import Any

import httpx2
from pydantic_ai.models import Model, create_async_httpx2_client, infer_model
from pydantic_ai.providers import Provider, infer_provider
from pydantic_ai.providers.google import GoogleProvider

from library.domain.value_objects.llm import LLMModelName
from library.infrastructure.llm.connections import PROVIDER_LIMITS, PerEventLoop


def build_provider(name: str, /) -> Provider[Any]:
    if name == "google":
        return GoogleProvider(http_client=shared_google_http_client(None))
    return infer_provider(name)


def build_google_http_client(_: None, /) -> httpx2.AsyncClient:
    return create_async_httpx2_client(limits=PROVIDER_LIMITS)


def build_model(name: LLMModelName, /) -> Model:
    return infer_model(name.value, provider_factory=shared_provider)


shared_provider = PerEventLoop(build_provider)
shared_model = PerEventLoop(build_model)
shared_google_http_client = PerEventLoop(build_google_http_client, close=httpx2.AsyncClient.aclose)


def llm_model(name: LLMModelName) -> Model:
    return shared_model(name)
