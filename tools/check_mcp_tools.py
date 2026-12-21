"""Validate contracts/mcp-tools.json: every tool schema is valid JSON Schema 2020-12 and every $ref resolves.

Each tool's input and output schemas reference the shared ``$defs`` of the document; the server inlines them
when it registers a tool. This check validates each schema together with those definitions, resolves every
``$ref`` against them, and checks that every tool has both schemas and a unique name, and that each schema's top
level is ``"type": "object"``: MCP hosts refuse a tool whose input or output schema is anything else, such as a bare
``anyOf``.

Usage: uv run python tools/check_mcp_tools.py [PATH]
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_KEYS = ("inputSchema", "outputSchema")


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


def problems(document: dict[str, Any]) -> list[str]:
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
    return found


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    path = Path(arguments[0]) if arguments else ROOT / "contracts/mcp-tools.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    found = problems(document)
    if found:
        for problem in found:
            print(f"{path.name}: {problem}", file=sys.stderr)
        return 1
    print(f"{path.name}: {len(document['tools'])} tools, {len(document.get('$defs', {}))} definitions, all valid")
    return 0


if __name__ == "__main__":
    sys.exit(main())
