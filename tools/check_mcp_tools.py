"""Validate contracts/mcp-tools.json: every tool schema is valid JSON Schema 2020-12 and every $ref resolves.

Each tool's input and output schemas reference the shared ``$defs`` of the document; the server inlines them
when it registers a tool. This check validates each schema together with those definitions, resolves every
``$ref`` against them, and checks that every tool has both schemas and a unique name, and that each schema's top
level is ``"type": "object"``: MCP hosts refuse a tool whose input or output schema is anything else, such as a bare
``anyOf``.

Every definition that mirrors an openapi.yaml component (the same name under ``components.schemas``) must validate
exactly what that component validates, since a tool's structured content is the REST answer: every keyword but the
annotations (``description``, ``examples``), which validate nothing and may say more to a model, with references to
``#/components/schemas/`` read as ``#/$defs/``. A field the REST answer gained and the definition lacks would make
the server refuse every answer that carries it.

Usage: uv run python tools/check_mcp_tools.py [PATH]   (openapi.yaml is read from PATH's folder)
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import yaml
from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_KEYS = ("inputSchema", "outputSchema")
ANNOTATIONS = frozenset({"description", "examples"})
SCHEMA_MAPS = frozenset({"properties", "patternProperties", "$defs"})
COMPONENTS = "#/components/schemas/"
DEFINITIONS = "#/$defs/"


def _references(node: Any) -> Iterator[str]:
    if isinstance(node, dict):
        for key, value in cast(dict[str, Any], node).items():
            if key == "$ref" and isinstance(value, str):
                yield value
            else:
                yield from _references(value)
    elif isinstance(node, list):
        for item in cast(list[Any], node):
            yield from _references(item)


def _resolves(reference: str, document: dict[str, Any]) -> bool:
    if not reference.startswith("#/"):
        return False
    node: Any = document
    for raw in reference[2:].split("/"):
        part = raw.replace("~1", "/").replace("~0", "~")
        if not isinstance(node, dict) or part not in node:
            return False
        node = cast(dict[str, Any], node)[part]
    return True


def _top_level_type(schema: dict[str, Any]) -> str | None:
    """What is wrong with the schema's top-level type, or None when it is exactly ``object``."""
    declared = schema.get("type")
    if declared == "object":
        return None
    if declared is None:
        combinators = [key for key in ("anyOf", "oneOf", "allOf", "$ref") if key in schema]
        return f"{combinators[0]} without a type" if combinators else "missing"
    return str(declared)


def openapi_components(path: Path) -> dict[str, Any]:
    """The ``components.schemas`` of the OpenAPI document at ``path``."""
    document = cast(dict[str, Any], yaml.safe_load(path.read_text(encoding="utf-8")))
    return cast(dict[str, Any], document.get("components", {}).get("schemas", {}))


def _validating(node: Any, *, names: bool = False) -> Any:
    """``node`` without annotations, its component references read as definition references; under ``properties``
    (``names``) the keys are property names, kept whatever they are."""
    if isinstance(node, list):
        return [_validating(item) for item in cast(list[Any], node)]
    if not isinstance(node, dict):
        return node
    kept: dict[str, Any] = {}
    for key, value in cast(dict[str, Any], node).items():
        if not names and key in ANNOTATIONS:
            continue
        if not names and key == "$ref" and isinstance(value, str):
            kept[key] = value.replace(COMPONENTS, DEFINITIONS, 1) if value.startswith(COMPONENTS) else value
        else:
            kept[key] = _validating(value, names=not names and key in SCHEMA_MAPS)
    return kept


def _first_difference(mine: Any, theirs: Any, pointer: str = "") -> str | None:
    if isinstance(mine, dict) and isinstance(theirs, dict):
        ours, other = cast(dict[str, Any], mine), cast(dict[str, Any], theirs)
        for key in sorted(set(ours) | set(other)):
            if key not in ours:
                return f"{pointer}/{key}: only in openapi.yaml"
            if key not in other:
                return f"{pointer}/{key}: only in mcp-tools.json"
            found = _first_difference(ours[key], other[key], f"{pointer}/{key}")
            if found is not None:
                return found
        return None
    return None if mine == theirs else pointer or "/"


def mirror_problems(definitions: dict[str, Any], components: dict[str, Any]) -> list[str]:
    """Each definition that differs from the openapi.yaml component of its name, at the first place it differs."""
    found: list[str] = []
    for name in sorted(set(definitions) & set(components)):
        where = _first_difference(_validating(definitions[name]), _validating(components[name]))
        if where is not None:
            found.append(f"$defs.{name} differs from openapi.yaml's components.schemas.{name} at {where}")
    return found


def problems(document: dict[str, Any], components: dict[str, Any] | None = None) -> list[str]:
    found: list[str] = []
    definitions = document.get("$defs", {})
    tools = document.get("tools", [])
    if not tools:
        found.append("the document lists no tools")

    try:
        Draft202012Validator.check_schema({"$defs": definitions})
    except SchemaError as error:
        found.append(f"$defs: {error.message}")
    for reference in sorted(set(_references(definitions))):
        if not _resolves(reference, {"$defs": definitions}):
            found.append(f"$defs: {reference} does not resolve")

    names = Counter(tool.get("name") for tool in tools)
    found += [f"tool name {name!r} appears {count} times" for name, count in names.items() if count > 1]

    for tool in tools:
        name = tool.get("name", "<unnamed>")
        for key in SCHEMA_KEYS:
            schema = tool.get(key)
            if not isinstance(schema, dict):
                found.append(f"{name}: {key} is missing")
                continue
            wrong_type = _top_level_type(cast(dict[str, Any], schema))
            if wrong_type is not None:
                found.append(f"{name}: {key}: the top level must be type object, it is {wrong_type}")
            try:
                Draft202012Validator.check_schema({**schema, "$defs": definitions})
            except SchemaError as error:
                found.append(f"{name}: {key}: {error.message}")
            for reference in sorted(set(_references(schema))):
                if not _resolves(reference, {"$defs": definitions}):
                    found.append(f"{name}: {key}: {reference} does not resolve")
    if components is not None:
        found += mirror_problems(definitions, components)
    return found


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    path = Path(arguments[0]) if arguments else ROOT / "contracts/mcp-tools.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    openapi = path.parent / "openapi.yaml"
    found = problems(document, openapi_components(openapi) if openapi.exists() else None)
    if found:
        for problem in found:
            print(f"{path.name}: {problem}", file=sys.stderr)
        return 1
    print(f"{path.name}: {len(document['tools'])} tools, {len(document.get('$defs', {}))} definitions, all valid")
    return 0


if __name__ == "__main__":
    sys.exit(main())
