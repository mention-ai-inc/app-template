import asyncio
import logging
import random
from collections.abc import Awaitable, Callable

import httpx
from pydantic_ai import AgentRunResult
from pydantic_ai.exceptions import AgentRunError, ConcurrencyLimitExceeded, ModelHTTPError

from control_plane.logs import SIMPLE_LOGGER_NAME, WITHHELD_WORDS, words_withheld
from control_plane.presentation.api.error_handling import ExceptionTranslation, register_exception_translator
from library.domain.value_objects.llm import LLMModelName
from library.infrastructure.llm.telemetry import LLMTelemetry, llm_span

logger = logging.getLogger(SIMPLE_LOGGER_NAME)

LLM_RETRY_ATTEMPTS = 4
LLM_RETRY_BASE_DELAY_SECONDS = 1.0
_TRANSIENT_LLM_STATUS_CODES = frozenset({408, 429, 500, 502, 503, 504, 529})
_TRUNCATED_FINISH_REASON = "length"


def translate_model_errors(exception: Exception, /) -> ExceptionTranslation | None:
    if isinstance(exception, ModelHTTPError):
        return exception.status_code, "Upstream model provider error. Please try again.", str(exception)
    if isinstance(exception, ConcurrencyLimitExceeded):
        return 503, "Service temporarily overloaded. Please try again.", str(exception)
    return None


register_exception_translator(translate_model_errors)


class LLMOutputTruncatedError(Exception):
    def __init__(self, *, service: str, operation: str, provider_finish_reason: str | None) -> None:
        self.service = service
        self.operation = operation
        self.provider_finish_reason = provider_finish_reason
        super().__init__(
            f"LLM output truncated on {service}.{operation} (provider finish_reason={provider_finish_reason})"
        )


MODEL_CALL_ERRORS: tuple[type[Exception], ...] = (AgentRunError, LLMOutputTruncatedError, httpx.HTTPError, OSError)


async def run_llm[OutputT](
    *,
    agent_run: Callable[[], Awaitable[AgentRunResult[OutputT]]],
    telemetry: LLMTelemetry,
    model: LLMModelName,
    temperature: float | None,
) -> AgentRunResult[OutputT]:
    async def _traced_agent_run() -> AgentRunResult[OutputT]:
        with llm_span(telemetry=telemetry, model=model, temperature=temperature):
            return await agent_run()

    result = await retry_transient_llm_errors(call=_traced_agent_run, telemetry=telemetry)

    if result.response.finish_reason == _TRUNCATED_FINISH_REASON:
        provider_finish_reason = (result.response.provider_details or {}).get("finish_reason")
        logger.warning(
            f"LLM output truncated on {telemetry.service}.{telemetry.operation} "
            f"(provider finish_reason={provider_finish_reason})"
        )
        raise LLMOutputTruncatedError(
            service=telemetry.service,
            operation=telemetry.operation,
            provider_finish_reason=provider_finish_reason,
        )

    return result


async def retry_transient_llm_errors[ResultT](
    *, call: Callable[[], Awaitable[ResultT]], telemetry: LLMTelemetry, attempts: int = LLM_RETRY_ATTEMPTS
) -> ResultT:
    attempt = 0
    while True:
        try:
            return await call()
        except ModelHTTPError as error:
            attempt += 1
            if attempt >= attempts or error.status_code not in _TRANSIENT_LLM_STATUS_CODES:
                raise
            delay = LLM_RETRY_BASE_DELAY_SECONDS * (2 ** (attempt - 1)) + random.uniform(0.0, 1.0)
            reason = WITHHELD_WORDS if words_withheld() else error
            logger.warning(
                f"Transient LLM error ({error.status_code}) on {telemetry.service}.{telemetry.operation} "
                f"(attempt {attempt}/{attempts}); retrying in {delay:.1f}s: {reason}"
            )
            await asyncio.sleep(delay)
