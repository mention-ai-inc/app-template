from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

GENERATOR = Path(__file__).resolve().parents[1] / "_helpers" / "generate_tool_manifest.py"
CANONICALIZER = Path(__file__).resolve().parents[1] / "_helpers" / "canonicalize_openapi.py"


def generate(spec: dict[str, Any]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["python3", "-I", str(GENERATOR)], input=json.dumps(spec), text=True, capture_output=True)


def tools(spec: dict[str, Any]) -> list[dict[str, Any]]:
    result = generate(spec)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)["tools"]


def tool_named(spec: dict[str, Any], name: str) -> dict[str, Any]:
    return next(tool for tool in tools(spec) if tool["name"] == name)


def raw_spec() -> dict[str, Any]:
    return {
        "openapi": "3.1.0",
        "info": {"title": "Unified API", "version": "0.1.0"},
        "paths": {
            "/rest/notes/notes": {
                "get": {
                    "operationId": "list_notes",
                    "summary": "List notes",
                    "tags": ["Notes"],
                    "responses": {"200": {"description": "OK"}},
                },
                "post": {
                    "operationId": "create_note",
                    "summary": "Create a note",
                    "tags": ["Notes"],
                    "x-tool": {
                        "name": "write_note",
                        "description": "Write a note the whole organization can read.",
                        "who_may_call": ["member", "admin"],
                        "asks_first": False,
                    },
                    "x-withheld-words": True,
                    "requestBody": {
                        "required": True,
                        "content": {"application/json": {"schema": {"$ref": "#/components/schemas/CreateNoteRequest"}}},
                    },
                    "responses": {"200": {"description": "OK"}},
                },
            },
            "/rest/notes/notes/{note_id}/archive": {
                "post": {
                    "operationId": "archive_note",
                    "summary": "Archive a note",
                    "tags": ["Notes"],
                    "x-tool": {
                        "name": "archive_note",
                        "description": "Archive a note so no one reads it again.",
                        "who_may_call": ["admin"],
                        "asks_first": True,
                    },
                    "parameters": [
                        {
                            "name": "note_id",
                            "in": "path",
                            "required": True,
                            "description": "The note to archive.",
                            "schema": {"type": "string", "title": "Note Id"},
                        }
                    ],
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {"schema": {"$ref": "#/components/schemas/ArchiveNoteRequest"}}
                        },
                    },
                    "responses": {"200": {"description": "OK"}},
                }
            },
        },
        "components": {
            "schemas": {
                "CreateNoteRequest": {
                    "title": "CreateNoteRequest",
                    "type": "object",
                    "required": ["title", "body"],
                    "properties": {
                        "title": {"title": "Title", "type": "string", "description": "What the note is about."},
                        "body": {"title": "Body", "type": "string"},
                        "status": {"$ref": "#/components/schemas/NoteStatus"},
                    },
                },
                "ArchiveNoteRequest": {
                    "title": "ArchiveNoteRequest",
                    "type": "object",
                    "properties": {
                        "confirmation": {
                            "anyOf": [{"type": "string"}, {"type": "null"}],
                            "title": "Confirmation",
                            "default": None,
                        }
                    },
                },
                "NoteStatus": {"title": "NoteStatus", "type": "string", "enum": ["draft", "published"]},
            }
        },
    }


def test_each_tool_operation_becomes_one_entry_sorted_by_name() -> None:
    assert [tool["name"] for tool in tools(raw_spec())] == ["archive_note", "write_note"]


def test_an_entry_carries_the_tool_fields_and_where_to_call_it() -> None:
    tool = tool_named(raw_spec(), "write_note")

    assert tool == {
        "name": "write_note",
        "description": "Write a note the whole organization can read.",
        "input_schema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "What the note is about."},
                "body": {"type": "string"},
                "status": {"type": "string", "enum": ["draft", "published"]},
            },
            "required": ["title", "body"],
        },
        "who_may_call": ["admin", "member"],
        "asks_first": False,
        "withheld_words": True,
        "service": "notes",
        "method": "POST",
        "path": "/rest/notes/notes",
        "path_params": [],
        "query_params": [],
        "body_fields": ["title", "body", "status"],
    }


def test_path_parameters_and_body_fields_share_one_input_schema() -> None:
    tool = tool_named(raw_spec(), "archive_note")

    assert tool["asks_first"] is True
    assert tool["withheld_words"] is False
    assert tool["path_params"] == ["note_id"]
    assert tool["body_fields"] == ["confirmation"]
    assert tool["input_schema"] == {
        "type": "object",
        "properties": {
            "note_id": {"type": "string", "description": "The note to archive."},
            "confirmation": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None},
        },
        "required": ["note_id"],
    }


def test_query_parameters_are_listed_apart_from_path_parameters() -> None:
    spec = raw_spec()
    spec["paths"]["/rest/notes/notes"]["get"]["x-tool"] = {
        "name": "list_notes",
        "description": "List the notes.",
        "who_may_call": ["member"],
        "asks_first": False,
    }
    spec["paths"]["/rest/notes/notes"]["get"]["parameters"] = [
        {"name": "limit", "in": "query", "required": False, "schema": {"type": "integer", "title": "Limit"}}
    ]

    tool = tool_named(spec, "list_notes")

    assert tool["query_params"] == ["limit"]
    assert tool["body_fields"] == []
    assert tool["input_schema"] == {"type": "object", "properties": {"limit": {"type": "integer"}}, "required": []}


def test_output_is_two_space_indented_json_with_a_trailing_newline_and_stable() -> None:
    first = generate(raw_spec())
    second = generate(raw_spec())

    assert first.returncode == 0, first.stderr
    assert first.stdout == second.stdout
    assert first.stdout == json.dumps(json.loads(first.stdout), indent=2) + "\n"


def test_a_spec_without_tools_gives_an_empty_manifest() -> None:
    spec = raw_spec()
    for operation in spec["paths"].values():
        for method in operation.values():
            method.pop("x-tool", None)

    result = generate(spec)

    assert result.returncode == 0, result.stderr
    assert result.stdout == '{\n  "tools": []\n}\n'


def test_the_canonical_spec_cannot_stand_in_for_the_raw_one() -> None:
    canonical = subprocess.run(
        ["python3", "-I", str(CANONICALIZER)], input=json.dumps(raw_spec()), text=True, capture_output=True
    )

    properties = tool_named(json.loads(canonical.stdout), "write_note")["input_schema"]["properties"]

    assert "description" not in properties["title"]


def test_duplicate_tool_names_are_refused() -> None:
    spec = raw_spec()
    spec["paths"]["/rest/notes/notes/{note_id}/archive"]["post"]["x-tool"]["name"] = "write_note"

    result = generate(spec)

    assert result.returncode == 1
    assert "write_note" in result.stderr


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"who_may_call": []}, "who may call"),
        ({"who_may_call": ["owner"]}, "who may call"),
        ({"who_may_call": ["admin", "admin"]}, "who may call"),
        ({"asks_first": "yes"}, "asks first"),
        ({"description": " "}, "no description"),
        ({"name": "write note"}, "tool name"),
        ({"in_conversation": True}, "expected"),
    ],
)
def test_a_malformed_tool_is_refused(change: dict[str, Any], message: str) -> None:
    spec = raw_spec()
    spec["paths"]["/rest/notes/notes"]["post"]["x-tool"].update(change)

    result = generate(spec)

    assert result.returncode == 1
    assert message in result.stderr


def test_a_tool_without_all_its_fields_is_refused() -> None:
    spec = raw_spec()
    del spec["paths"]["/rest/notes/notes"]["post"]["x-tool"]["asks_first"]

    result = generate(spec)

    assert result.returncode == 1
    assert "asks_first" in result.stderr


def test_a_header_parameter_is_refused() -> None:
    spec = raw_spec()
    spec["paths"]["/rest/notes/notes"]["post"]["parameters"] = [
        {"name": "x-request-id", "in": "header", "schema": {"type": "string"}}
    ]

    result = generate(spec)

    assert result.returncode == 1
    assert "x-request-id" in result.stderr


def test_a_path_outside_a_service_is_refused() -> None:
    spec = raw_spec()
    spec["paths"]["/notes"] = spec["paths"].pop("/rest/notes/notes")

    result = generate(spec)

    assert result.returncode == 1
    assert "/rest/<service>/" in result.stderr


def test_a_schema_that_refers_to_itself_is_refused() -> None:
    spec = raw_spec()
    spec["components"]["schemas"]["CreateNoteRequest"]["properties"]["parent"] = {
        "$ref": "#/components/schemas/CreateNoteRequest"
    }

    result = generate(spec)

    assert result.returncode == 1
    assert "CreateNoteRequest" in result.stderr


def test_a_withheld_words_flag_that_is_not_a_boolean_is_refused() -> None:
    spec = raw_spec()
    spec["paths"]["/rest/notes/notes"]["post"]["x-withheld-words"] = "yes"

    result = generate(spec)

    assert result.returncode == 1
    assert "x-withheld-words" in result.stderr


def test_input_that_is_not_json_is_refused() -> None:
    result = subprocess.run(["python3", "-I", str(GENERATOR)], input="not json", text=True, capture_output=True)

    assert result.returncode == 1
    assert "did not print an OpenAPI document" in result.stderr
