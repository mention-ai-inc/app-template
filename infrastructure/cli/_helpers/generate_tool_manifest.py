import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, cast

TOOL_EXTENSION = "x-tool"
WITHHELD_WORDS_EXTENSION = "x-withheld-words"
TOOL_FIELDS = {"name", "description", "who_may_call", "asks_first"}
ROLES = ("admin", "member")
TOOL_NAME = re.compile(r"[A-Za-z0-9_-]{1,64}")
SERVICE_PATH = re.compile(r"/rest/(?P<service>[^/{}]+)/")
SCHEMA_REFERENCE_PREFIX = "#/components/schemas/"
HTTP_METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")
TOOL_PARAMETER_LOCATIONS = ("path", "query")
JSON_MEDIA_TYPE = "application/json"
SCHEMA_MAP_KEYS = ("properties", "patternProperties", "$defs", "definitions", "dependentSchemas")
VALUE_KEYS = ("default", "const", "enum", "example", "examples", "required")
DROPPED_KEYS = ("title",)


class ManifestError(Exception):
    pass


def manifest(spec: dict[str, Any]) -> dict[str, Any]:
    schemas = cast(dict[str, Any], spec.get("components", {}).get("schemas", {}))
    tools = [
        __entry(path=path, method=method, operation=operation, schemas=schemas)
        for path, method, operation in __operations(spec)
        if TOOL_EXTENSION in operation
    ]
    __check_unique_names(tools)
    return {"tools": sorted(tools, key=lambda tool: tool["name"])}


def render(spec: dict[str, Any]) -> str:
    return json.dumps(manifest(spec), indent=2) + "\n"


def __operations(spec: dict[str, Any]) -> list[tuple[str, str, dict[str, Any]]]:
    return [
        (path, method, cast(dict[str, Any], path_item[method]))
        for path, path_item in cast(dict[str, dict[str, Any]], spec.get("paths", {})).items()
        for method in HTTP_METHODS
        if method in path_item
    ]


def __entry(*, path: str, method: str, operation: dict[str, Any], schemas: dict[str, Any]) -> dict[str, Any]:
    declared = __declared_tool(operation, where=f"{method.upper()} {path}")
    name = declared["name"]
    properties: dict[str, Any] = {}
    required: list[str] = []
    path_params: list[str] = []
    query_params: list[str] = []
    for parameter in cast(list[dict[str, Any]], operation.get("parameters", [])):
        parameter = cast(dict[str, Any], __resolve(parameter, schemas, ()))
        location = parameter.get("in")
        parameter_name = cast(str, parameter["name"])
        if location not in TOOL_PARAMETER_LOCATIONS:
            raise ManifestError(
                f"Tool {name} takes the {location} parameter {parameter_name}, which a tool cannot pass"
            )
        field = cast(dict[str, Any], parameter.get("schema", {}))
        if parameter.get("description"):
            field = {**field, "description": parameter["description"]}
        properties[parameter_name] = field
        (path_params if location == "path" else query_params).append(parameter_name)
        if parameter.get("required"):
            required.append(parameter_name)
    body_fields = __body_fields(
        name=name, operation=operation, schemas=schemas, properties=properties, required=required
    )
    return {
        "name": name,
        "description": declared["description"],
        "input_schema": {"type": "object", "properties": properties, "required": required},
        "who_may_call": declared["who_may_call"],
        "asks_first": declared["asks_first"],
        "withheld_words": __withheld_words(operation, name=name),
        "service": __service(path, name=name),
        "method": method.upper(),
        "path": path,
        "path_params": path_params,
        "query_params": query_params,
        "body_fields": body_fields,
    }


def __declared_tool(operation: dict[str, Any], *, where: str) -> dict[str, Any]:
    declared = operation[TOOL_EXTENSION]
    if not isinstance(declared, dict):
        raise ManifestError(f"{where} declares {TOOL_EXTENSION} that is not an object")
    declared = cast(dict[str, Any], declared)
    if set(declared) != TOOL_FIELDS:
        raise ManifestError(
            f"{where} declares {TOOL_EXTENSION} with fields {sorted(declared)}, expected {sorted(TOOL_FIELDS)}"
        )
    name = declared["name"]
    if not isinstance(name, str) or not TOOL_NAME.fullmatch(name):
        raise ManifestError(f"{where} declares the tool name {name!r}, which is not 1-64 letters, digits, _ or -")
    if not isinstance(declared["description"], str) or not declared["description"].strip():
        raise ManifestError(f"Tool {name} has no description")
    who_may_call = declared["who_may_call"]
    if (
        not isinstance(who_may_call, list)
        or not who_may_call
        or any(role not in ROLES for role in cast(list[Any], who_may_call))
        or len(set(cast(list[str], who_may_call))) != len(cast(list[str], who_may_call))
    ):
        raise ManifestError(f"Tool {name} must name who may call it as distinct roles from {list(ROLES)}")
    if type(declared["asks_first"]) is not bool:
        raise ManifestError(f"Tool {name} must say whether it asks first with true or false")
    return {**declared, "who_may_call": [role for role in ROLES if role in who_may_call]}


def __withheld_words(operation: dict[str, Any], *, name: str) -> bool:
    withheld = operation.get(WITHHELD_WORDS_EXTENSION, False)
    if type(withheld) is not bool:
        raise ManifestError(f"Tool {name} declares {WITHHELD_WORDS_EXTENSION} that is not true or false")
    return withheld


def __service(path: str, *, name: str) -> str:
    match = SERVICE_PATH.match(path)
    if match is None:
        raise ManifestError(f"Tool {name} has the path {path}, which is not under /rest/<service>/")
    return match.group("service")


def __body_fields(
    *,
    name: str,
    operation: dict[str, Any],
    schemas: dict[str, Any],
    properties: dict[str, Any],
    required: list[str],
) -> list[str]:
    request_body = cast(dict[str, Any], __resolve(operation.get("requestBody", {}), schemas, ()))
    content = cast(dict[str, Any], request_body.get("content", {}))
    if not content:
        return []
    if set(content) != {JSON_MEDIA_TYPE}:
        raise ManifestError(f"Tool {name} takes a {', '.join(sorted(content))} body; a tool takes JSON only")
    body = cast(dict[str, Any], content[JSON_MEDIA_TYPE].get("schema", {}))
    body = cast(dict[str, Any], __resolve(body, schemas, ()))
    if body.get("type") != "object" or "properties" not in body:
        raise ManifestError(f"Tool {name} takes a body that is not an object with properties")
    body_fields: list[str] = []
    for field_name, field in cast(dict[str, Any], body["properties"]).items():
        if field_name in properties:
            raise ManifestError(f"Tool {name} takes {field_name} both as a parameter and in its body")
        properties[field_name] = field
        body_fields.append(field_name)
    required.extend(field_name for field_name in cast(list[str], body.get("required", [])))
    return body_fields


def __resolve(node: Any, schemas: dict[str, Any], seen: tuple[str, ...]) -> Any:
    if isinstance(node, list):
        return [__resolve(item, schemas, seen) for item in cast(list[Any], node)]
    if not isinstance(node, dict):
        return node
    node = cast(dict[str, Any], node)
    if "$ref" in node:
        return __resolve_reference(node, schemas, seen)
    resolved: dict[str, Any] = {}
    for key, value in node.items():
        if key in DROPPED_KEYS:
            continue
        if key in VALUE_KEYS:
            resolved[key] = value
        elif key in SCHEMA_MAP_KEYS and isinstance(value, dict):
            resolved[key] = {
                entry_name: __resolve(entry, schemas, seen) for entry_name, entry in cast(dict[str, Any], value).items()
            }
        else:
            resolved[key] = __resolve(value, schemas, seen)
    return resolved


def __resolve_reference(node: dict[str, Any], schemas: dict[str, Any], seen: tuple[str, ...]) -> Any:
    reference = cast(str, node["$ref"])
    if not reference.startswith(SCHEMA_REFERENCE_PREFIX):
        raise ManifestError(
            f"Cannot resolve {reference}: only {SCHEMA_REFERENCE_PREFIX}<name> references are supported"
        )
    schema_name = reference.removeprefix(SCHEMA_REFERENCE_PREFIX)
    if schema_name in seen:
        raise ManifestError(f"Schema {schema_name} refers to itself, so a tool cannot take it as input")
    if schema_name not in schemas:
        raise ManifestError(f"Cannot resolve {reference}: there is no such schema")
    siblings = {key: value for key, value in node.items() if key != "$ref"}
    target = __resolve(schemas[schema_name], schemas, (*seen, schema_name))
    return {**target, **__resolve(siblings, schemas, seen)}


def __check_unique_names(tools: list[dict[str, Any]]) -> None:
    names = [cast(str, tool["name"]) for tool in tools]
    duplicates = sorted({name for name in names if names.count(name) > 1})
    if duplicates:
        raise ManifestError("Tool names declared twice: " + ", ".join(duplicates))


def main() -> None:
    parser = argparse.ArgumentParser(description="Write the tool manifest of a raw OpenAPI document read from stdin.")
    parser.add_argument("--output", type=Path, default=None, help="Write here instead of stdout.")
    arguments = parser.parse_args()
    try:
        rendered = render(json.load(sys.stdin))
    except json.JSONDecodeError as error:
        print(f"The generator did not print an OpenAPI document: {error}", file=sys.stderr)
        sys.exit(1)
    except ManifestError as error:
        print(f"Tool manifest error: {error}", file=sys.stderr)
        sys.exit(1)
    if arguments.output is None:
        sys.stdout.write(rendered)
    else:
        arguments.output.parent.mkdir(parents=True, exist_ok=True)
        arguments.output.write_text(rendered)


if __name__ == "__main__":
    main()
