from datetime import UTC, datetime, timedelta

import pytest
from pydantic import BaseModel

from control_plane._testutils.cache import FakeAsyncCache
from control_plane.domain.value_objects.users import UserID
from control_plane.presentation.auth.confirmation import ConfirmationRequired, ConfirmationTokens, Limit
from control_plane.presentation.errors import PresentationError


class _Input(BaseModel):
    seats: int


class _Ceiling(BaseModel):
    seats: int


async def test_redeem_accepts_a_token_once_for_the_same_user_tool_and_input() -> None:
    tokens = __tokens()
    token = tokens.issue(user_id=__USER, tool="subscribe", tool_input=_Input(seats=20), now=__NOW)

    await tokens.redeem(token=token, user_id=__USER, tool="subscribe", tool_input=_Input(seats=20), now=__NOW)

    with pytest.raises(PresentationError):
        await tokens.redeem(token=token, user_id=__USER, tool="subscribe", tool_input=_Input(seats=20), now=__NOW)


async def test_redeem_refuses_a_different_input_user_or_tool() -> None:
    tokens = __tokens()
    token = tokens.issue(user_id=__USER, tool="subscribe", tool_input=_Input(seats=20), now=__NOW)

    for user_id, tool, seats in [
        (__USER, "subscribe", 21),
        (UserID("user_2"), "subscribe", 20),
        (__USER, "x", 20),
    ]:
        with pytest.raises(PresentationError):
            await tokens.redeem(token=token, user_id=user_id, tool=tool, tool_input=_Input(seats=seats), now=__NOW)


async def test_redeem_refuses_a_token_older_than_a_day() -> None:
    tokens = __tokens()
    token = tokens.issue(user_id=__USER, tool="subscribe", tool_input=_Input(seats=20), now=__NOW)

    with pytest.raises(PresentationError):
        await tokens.redeem(
            token=token,
            user_id=__USER,
            tool="subscribe",
            tool_input=_Input(seats=20),
            now=__NOW + timedelta(hours=24, seconds=1),
        )


async def test_redeem_refuses_a_forged_token() -> None:
    with pytest.raises(PresentationError):
        await __tokens().redeem(
            token="nonce.1.forged", user_id=__USER, tool="subscribe", tool_input=_Input(seats=20), now=__NOW
        )


async def test_ask_first_previews_without_acting_then_acts_on_the_returned_token() -> None:
    tokens = __tokens()
    acted: list[int] = []

    async def preview() -> _Input:
        return _Input(seats=20)

    async def act() -> int:
        acted.append(1)
        return 1

    first = await tokens.ask_first(
        user_id=__USER,
        tool="subscribe",
        tool_input=_Input(seats=20),
        confirmation=None,
        now=__NOW,
        preview=preview,
        act=act,
    )
    assert isinstance(first, ConfirmationRequired)
    assert acted == []

    second = await tokens.ask_first(
        user_id=__USER,
        tool="subscribe",
        tool_input=_Input(seats=20),
        confirmation=first.confirmation,
        now=__NOW,
        preview=preview,
        act=act,
    )
    assert second == 1
    assert acted == [1]


__USER = UserID("user_1")
__NOW = datetime(2026, 11, 1, tzinfo=UTC)


async def test_a_limit_token_acts_once_on_any_input_within_its_limit_and_asks_again_beyond_it() -> None:
    tokens = __tokens()
    token = tokens.issue_limit(user_id=__USER, tool="subscribe", limit=_Ceiling(seats=20), now=__NOW)
    acted: list[int] = []

    async def run(seats: int, confirmation: str) -> object:
        async def admits(ceiling: _Ceiling) -> bool:
            return seats <= ceiling.seats

        async def preview() -> _Input:
            return _Input(seats=seats)

        async def act() -> str:
            acted.append(seats)
            return "done"

        return await tokens.ask_first(
            user_id=__USER,
            tool="subscribe",
            tool_input=_Input(seats=seats),
            confirmation=confirmation,
            now=__NOW,
            preview=preview,
            act=act,
            within=Limit(model=_Ceiling, admits=admits),
        )

    beyond = await run(21, token)
    within = await run(15, token)

    assert isinstance(beyond, ConfirmationRequired) and within == "done" and acted == [15]
    with pytest.raises(PresentationError):
        await run(10, token)


async def test_a_limit_token_works_only_for_its_user_and_tool_and_never_as_an_exact_token() -> None:
    tokens = __tokens()
    token = tokens.issue_limit(user_id=__USER, tool="subscribe", limit=_Ceiling(seats=20), now=__NOW)

    async def admits(ceiling: _Ceiling) -> bool:  # noqa: ARG001
        return True

    async def preview() -> _Input:
        return _Input(seats=1)

    async def act() -> str:
        return "done"

    for user_id, tool, within in [
        (UserID("user_2"), "subscribe", Limit(model=_Ceiling, admits=admits)),
        (__USER, "x", Limit(model=_Ceiling, admits=admits)),
        (__USER, "subscribe", None),
    ]:
        with pytest.raises(PresentationError):
            await tokens.ask_first(
                user_id=user_id,
                tool=tool,
                tool_input=_Input(seats=1),
                confirmation=token,
                now=__NOW,
                preview=preview,
                act=act,
                within=within,
            )


def __tokens() -> ConfirmationTokens:
    return ConfirmationTokens(cache=FakeAsyncCache(), secret="test-secret")


async def test_the_secret_comes_from_the_environment_when_none_is_given(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CONFIRMATION_TOKEN_SECRET", "environment-secret")
    from_environment = ConfirmationTokens(cache=FakeAsyncCache())
    token = from_environment.issue(user_id=__USER, tool="subscribe", tool_input=_Input(seats=20), now=__NOW)

    await ConfirmationTokens(cache=FakeAsyncCache(), secret="environment-secret").redeem(
        token=token, user_id=__USER, tool="subscribe", tool_input=_Input(seats=20), now=__NOW
    )
