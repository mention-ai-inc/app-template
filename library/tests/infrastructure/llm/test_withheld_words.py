import json
from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock

import pytest
from logfire.testing import CaptureLogfire
from pydantic_ai import Agent, AgentRunResult
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pytest_mock import MockerFixture

import library.infrastructure.llm.run as run_module
from control_plane.domain.value_objects.users import OrganizationID
from control_plane.logs import WITHHELD_WORDS, init_withheld_words, reset_withheld_words
from library.domain.value_objects.llm import LLMModelName
from library.infrastructure.llm.run import run_llm
from library.infrastructure.llm.telemetry import LLMTelemetry

SPOKEN = "the quarterly churn number is seventeen percent"
MODEL = LLMModelName.GEMINI_36_FLASH


@pytest.fixture(autouse=True)
def _no_sleeping(mocker: MockerFixture) -> None:  # pyright: ignore[reportUnusedFunction]
    mocker.patch.object(run_module.asyncio, "sleep", new_callable=AsyncMock)


@pytest.fixture
def withheld() -> Iterator[None]:
    token = init_withheld_words()
    yield
    reset_withheld_words(token=token)


async def test_an_agent_run_records_its_prompt_and_output(capfire: CaptureLogfire) -> None:
    agent = Agent(FunctionModel(__echo))

    await run_llm(agent_run=lambda: agent.run(f"Line: {SPOKEN}"), telemetry=__telemetry(), model=MODEL, temperature=0.0)

    assert SPOKEN in json.dumps(capfire.exporter.exported_spans_as_dict(), default=str)


@pytest.mark.usefixtures("withheld")
async def test_a_withheld_call_retried_after_a_transient_error_logs_no_words(mocker: MockerFixture) -> None:
    warning = mocker.patch.object(run_module.logger, "warning")
    agent = Agent(FunctionModel(__echo))
    attempts: list[None] = []

    async def flaky_run() -> AgentRunResult[str]:
        attempts.append(None)
        if len(attempts) == 1:
            raise ModelHTTPError(status_code=503, model_name="function", body={"echo": SPOKEN})
        return await agent.run(f"Line: {SPOKEN}")

    await run_llm(agent_run=flaky_run, telemetry=__telemetry(), model=MODEL, temperature=0.0)

    assert WITHHELD_WORDS in __warned(warning)
    assert SPOKEN not in __warned(warning)


async def test_a_call_retried_after_a_transient_error_logs_the_error_when_words_are_not_withheld(
    mocker: MockerFixture,
) -> None:
    warning = mocker.patch.object(run_module.logger, "warning")
    agent = Agent(FunctionModel(__echo))
    attempts: list[None] = []

    async def flaky_run() -> AgentRunResult[str]:
        attempts.append(None)
        if len(attempts) == 1:
            raise ModelHTTPError(status_code=503, model_name="function", body={"echo": SPOKEN})
        return await agent.run(f"Line: {SPOKEN}")

    await run_llm(agent_run=flaky_run, telemetry=__telemetry(), model=MODEL, temperature=0.0)

    assert SPOKEN in __warned(warning)


def __telemetry() -> LLMTelemetry:
    return LLMTelemetry(
        service="summarizer", operation="summarize_note", organization_id=OrganizationID("org_1"), trace_id=""
    )


def __echo(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:  # noqa: ARG001
    return ModelResponse(parts=[TextPart(f"It matters: {SPOKEN}")])


def __warned(warning: MagicMock) -> str:
    return " ".join(str(call.args) for call in warning.call_args_list)
