import logging
from dataclasses import dataclass
from decimal import Decimal

from pydantic_ai.embeddings import Embedder, infer_embedding_model

from control_plane.logs import SIMPLE_LOGGER_NAME
from library.domain.value_objects.llm import EmbeddingModelName
from library.infrastructure.llm.connections import PerEventLoop
from library.infrastructure.llm.model import shared_provider
from library.infrastructure.llm.run import retry_transient_llm_errors
from library.infrastructure.llm.telemetry import LLMTelemetry

logger = logging.getLogger(SIMPLE_LOGGER_NAME)


def build_embedder(key: tuple[EmbeddingModelName, int], /) -> Embedder:
    model, dimensions = key
    return Embedder(
        infer_embedding_model(model.value, provider_factory=shared_provider), settings={"dimensions": dimensions}
    )


shared_embedder = PerEventLoop(build_embedder)


@dataclass(frozen=True)
class Embedded:
    embeddings: list[tuple[float, ...]]
    cost_dollars: Decimal


async def run_embedding(
    *, texts: list[str], is_query: bool, model: EmbeddingModelName, dimensions: int, telemetry: LLMTelemetry
) -> Embedded:
    embedder = shared_embedder((model, dimensions))
    result = await retry_transient_llm_errors(
        call=lambda: embedder.embed_query(texts) if is_query else embedder.embed_documents(texts),
        telemetry=telemetry,
    )
    try:
        cost = result.cost().total_price
    except (LookupError, ValueError, AssertionError):
        logger.exception(f"No price for {model} on {telemetry.service}.{telemetry.operation}; counted as free")
        cost = Decimal(0)
    return Embedded(embeddings=[tuple(embedding) for embedding in result.embeddings], cost_dollars=cost)
