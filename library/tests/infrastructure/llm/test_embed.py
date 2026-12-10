from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic_ai.embeddings import Embedder
from pydantic_ai.exceptions import ModelHTTPError
from pytest_mock import MockerFixture

import library.infrastructure.llm.embed as embed_module
import library.infrastructure.llm.run as run_module
from control_plane.domain.value_objects.users import OrganizationID
from library.domain.value_objects.llm import EmbeddingModelName
from library.infrastructure.llm.embed import run_embedding, shared_embedder
from library.infrastructure.llm.telemetry import LLMTelemetry

TELEMETRY = LLMTelemetry(
    service="note_embedder",
    operation="embed_query",
    organization_id=OrganizationID("org_test"),
    trace_id="trace-1",
)


async def test_run_embedding_retries_transient_model_http_error_then_succeeds(mocker: MockerFixture) -> None:
    sleep_mock = mocker.patch.object(run_module.asyncio, "sleep", new_callable=AsyncMock)
    embed_query = AsyncMock(
        side_effect=[
            ModelHTTPError(status_code=503, model_name="gemini-embedding-001"),
            SimpleNamespace(embeddings=[[0.1, 0.2]], cost=lambda: SimpleNamespace(total_price=Decimal("0.00002"))),
        ]
    )
    mocker.patch.object(embed_module, "shared_embedder").return_value.embed_query = embed_query

    embedded = await run_embedding(
        texts=["what is a deductible"],
        is_query=True,
        model=EmbeddingModelName.GEMINI_EMBEDDING_001,
        dimensions=2,
        telemetry=TELEMETRY,
    )

    assert embedded.embeddings == [(0.1, 0.2)]
    assert embedded.cost_dollars == Decimal("0.00002")
    assert embed_query.await_count == 2
    assert sleep_mock.await_count == 1


async def test_run_embedding_embeds_documents_when_not_a_query(mocker: MockerFixture) -> None:
    embedder = mocker.patch.object(embed_module, "shared_embedder").return_value
    embedder.embed_documents = AsyncMock(
        return_value=SimpleNamespace(embeddings=[[0.3]], cost=lambda: SimpleNamespace(total_price=Decimal(0)))
    )
    embedder.embed_query = AsyncMock()

    embedded = await run_embedding(
        texts=["a renewal note"],
        is_query=False,
        model=EmbeddingModelName.GEMINI_EMBEDDING_001,
        dimensions=1,
        telemetry=TELEMETRY,
    )

    assert embedded.embeddings == [(0.3,)]
    embedder.embed_query.assert_not_awaited()


async def test_run_embedding_counts_an_unpriced_model_as_free(mocker: MockerFixture) -> None:
    def unpriced() -> SimpleNamespace:
        raise LookupError("no price")

    mocker.patch.object(embed_module, "shared_embedder").return_value.embed_query = AsyncMock(
        return_value=SimpleNamespace(embeddings=[[0.1]], cost=unpriced)
    )

    embedded = await run_embedding(
        texts=["what is a deductible"],
        is_query=True,
        model=EmbeddingModelName.GEMINI_EMBEDDING_001,
        dimensions=1,
        telemetry=TELEMETRY,
    )

    assert embedded.cost_dollars == Decimal(0)


async def test_run_embedding_uses_one_embedder_within_a_loop(
    mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-test")
    embed_query = mocker.patch.object(
        Embedder,
        "embed_query",
        autospec=True,
        return_value=SimpleNamespace(embeddings=[[0.1]], cost=lambda: SimpleNamespace(total_price=Decimal(0))),
    )

    for _ in range(2):
        await run_embedding(
            texts=["what is a deductible"],
            is_query=True,
            model=EmbeddingModelName.GEMINI_EMBEDDING_001,
            dimensions=1,
            telemetry=TELEMETRY,
        )

    first, second = (call.args[0] for call in embed_query.call_args_list)
    assert first is second is shared_embedder((EmbeddingModelName.GEMINI_EMBEDDING_001, 1))
