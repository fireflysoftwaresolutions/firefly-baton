"""The registry's publication rules for a JSON Schema (ADR 0033, decision 6), as pure checks.

A published schema is at most 64 KiB in its RFC 8785 form, nested at most 32 containers deep, and holds at most
1,000 subschemas below its root. ``$ref`` points only into the document (``#…``) or at a registry reference, which
the registry resolves itself: nothing is ever fetched. ``pattern`` values and ``patternProperties`` keys are at
most 200 characters and hold no backreference and no quantified group that itself holds a quantifier, so no
pattern backtracks catastrophically. ``format`` annotates only. Whether the document is a valid JSON Schema
2020-12 at all is the application's check, with the validator library.

Each problem is ``(pointer, message)`` with an RFC 6901 pointer into the schema.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from typing import Any, Final, cast

from baton_server.registry.domain.canonical import NotCanonicalError, jcs
from baton_server.registry.domain.refs import REF

MAX_SCHEMA_BYTES: Final = 64 * 1024
MAX_DEPTH: Final = 32
MAX_SUBSCHEMAS: Final = 1_000
MAX_PATTERN: Final = 200

_BACKREFERENCE: Final = re.compile(r"\\[1-9]|\\k<|\(\?P=")
_NESTED_QUANTIFIER: Final = re.compile(r"\([^()]*[*+}][^()]*\)\s*[*+{]")

# Keywords whose value is a schema, a list of schemas, or a map of names to schemas (JSON Schema 2020-12).
_ONE: Final = frozenset(
    {
        "additionalProperties",
        "unevaluatedProperties",
        "unevaluatedItems",
        "propertyNames",
        "contains",
        "not",
        "if",
        "then",
        "else",
        "items",
        "additionalItems",
        "contentSchema",
    }
)
_MANY: Final = frozenset({"allOf", "anyOf", "oneOf", "prefixItems", "items"})
_MAP: Final = frozenset({"properties", "patternProperties", "$defs", "definitions", "dependentSchemas"})

type Problem = tuple[str, str]


def escape(token: str) -> str:
    """One RFC 6901 reference token."""
    return token.replace("~", "~0").replace("/", "~1")


def _depth(node: object) -> int:
    if isinstance(node, Mapping):
        values = cast("Mapping[str, object]", node).values()
        return 1 + max((_depth(value) for value in values), default=0)
    if isinstance(node, list):
        return 1 + max((_depth(item) for item in cast("list[object]", node)), default=0)
    return 0


def subschemas(schema: Mapping[str, Any], pointer: str = "") -> Iterator[tuple[str, Mapping[str, Any]]]:
    """Every schema object below ``schema`` with its pointer, through the keywords that hold schemas."""
    for keyword, value in schema.items():
        here = f"{pointer}/{escape(keyword)}"
        if keyword in _MAP and isinstance(value, Mapping):
            for name, child in cast("Mapping[str, Any]", value).items():
                if isinstance(child, Mapping):
                    child_pointer = f"{here}/{escape(name)}"
                    yield child_pointer, cast("Mapping[str, Any]", child)
                    yield from subschemas(cast("Mapping[str, Any]", child), child_pointer)
        elif keyword in _MANY and isinstance(value, list):
            for index, child in enumerate(cast("list[Any]", value)):
                if isinstance(child, Mapping):
                    child_pointer = f"{here}/{index}"
                    yield child_pointer, cast("Mapping[str, Any]", child)
                    yield from subschemas(cast("Mapping[str, Any]", child), child_pointer)
        elif keyword in _ONE and isinstance(value, Mapping):
            yield here, cast("Mapping[str, Any]", value)
            yield from subschemas(cast("Mapping[str, Any]", value), here)


def _pattern_problems(pattern: str) -> list[str]:
    found: list[str] = []
    if len(pattern) > MAX_PATTERN:
        found.append(f"pattern longer than {MAX_PATTERN} characters")
    if _BACKREFERENCE.search(pattern):
        found.append("pattern has a backreference")
    if _NESTED_QUANTIFIER.search(pattern):
        found.append("pattern quantifies a group that holds a quantifier")
    return found


def _own_problems(schema: Mapping[str, Any], pointer: str) -> Iterator[Problem]:
    reference = schema.get("$ref")
    if isinstance(reference, str) and not (reference.startswith("#") or REF.match(reference)):
        yield f"{pointer}/$ref", "$ref is neither local (#…) nor a registry reference"
    pattern = schema.get("pattern")
    if isinstance(pattern, str):
        for message in _pattern_problems(pattern):
            yield f"{pointer}/pattern", message
    keyed = schema.get("patternProperties")
    if isinstance(keyed, Mapping):
        for key in cast("Mapping[str, Any]", keyed):
            for message in _pattern_problems(str(key)):
                yield f"{pointer}/patternProperties/{escape(str(key))}", message


def schema_problems(schema: Mapping[str, Any]) -> list[Problem]:
    """Every rule ``schema`` breaks; an empty list means it may be published."""
    try:
        size = len(jcs(schema))
    except NotCanonicalError:
        return [("", "not a JSON document of the registry's value domain")]
    if size > MAX_SCHEMA_BYTES:
        return [("", f"larger than {MAX_SCHEMA_BYTES} bytes")]
    if _depth(schema) > MAX_DEPTH:
        return [("", f"nested deeper than {MAX_DEPTH}")]
    found: list[Problem] = list(_own_problems(schema, ""))
    count = 0
    for pointer, child in subschemas(schema):
        count += 1
        found.extend(_own_problems(child, pointer))
    if count > MAX_SUBSCHEMAS:
        found.append(("", f"more than {MAX_SUBSCHEMAS} subschemas"))
    return found
