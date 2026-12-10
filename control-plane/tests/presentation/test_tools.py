import pytest
from fastapi import APIRouter, FastAPI

from control_plane.domain.value_objects.users import UserRole
from control_plane.presentation.tools import TOOL_EXTENSION, tool
from control_plane.presentation.withheld_words import WITHHELD_WORDS_EXTENSION, declares_withheld_words, withheld_words


def test_a_tool_declares_its_name_description_callers_and_whether_it_asks_first() -> None:
    declared = tool(
        name="archive_note",
        description="Archive a note.",
        who_may_call=(UserRole.ADMIN, UserRole.MEMBER),
        asks_first=True,
    )

    assert declared == {
        TOOL_EXTENSION: {
            "name": "archive_note",
            "description": "Archive a note.",
            "who_may_call": ["admin", "member"],
            "asks_first": True,
        }
    }


def test_a_tool_that_no_one_may_call_is_refused() -> None:
    with pytest.raises(ValueError):
        tool(name="archive_note", description="Archive a note.", who_may_call=(), asks_first=False)


def test_a_tool_composes_with_withheld_words_on_the_route_schema() -> None:
    async def note_line() -> None:
        return None

    router = APIRouter()
    router.add_api_route(
        "/lines",
        note_line,
        methods=["POST"],
        openapi_extra={
            **tool(name="note_line", description="Note a line.", who_may_call=(UserRole.MEMBER,), asks_first=False),
            **withheld_words(),
        },
    )
    app = FastAPI()
    app.include_router(router)

    operation = app.openapi()["paths"]["/lines"]["post"]

    assert operation[TOOL_EXTENSION]["name"] == "note_line"
    assert operation[WITHHELD_WORDS_EXTENSION] is True
    assert declares_withheld_words(operation)
