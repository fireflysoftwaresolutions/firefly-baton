"""Validating an instance against an exact registry version (ADR 0033 decisions 5 and 6, ADR 0038).

A schema is compiled once per organization, reference and pointer on each replica and kept in a bounded cache: a
published version never changes, so an entry is never stale. ``$ref`` to a registry reference resolves from the
documents the registry loaded for it, never from the network. Errors come as ``(pointer, message)`` with RFC 6901
pointers into the instance, sorted, at most 50 of them; a missing required member is named by its own pointer.
Validating one write may spend 100 ms of CPU, after which it answers 422 ``schema-too-expensive`` (the safety rules
at publication keep ordinary schemas far below that).
"""

from __future__ import annotations

import json
import re
import time
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from typing import Any, Final, cast

from jsonschema import Draft202012Validator
from pyfly.container import component
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from baton_protocol.problems import ProblemType
from baton_server.registry.application.ports import CompiledSchema, ValidatorCache
from baton_server.registry.domain.refs import REF
from baton_server.registry.domain.safety import escape
from baton_server.shared.kernel.errors import ValidationFailed

CPU_BUDGET_SECONDS: Final = 0.1
MAX_ERRORS: Final = 50
MESSAGE_LIMIT: Final = 300
CACHE_CAPACITY: Final = 4_096
_REF_VALUE: Final = re.compile(r'"\$ref":\s*"([^"]+)"')


class SchemaTooExpensive(ValidationFailed):
    def __init__(self) -> None:
        super().__init__(
            "Validating this value against its schema took longer than the registry allows.",
            slug=ProblemType.SCHEMA_TOO_EXPENSIVE,
        )


def pointer_of(path: Sequence[object]) -> str:
    return "".join(f"/{escape(str(part))}" for part in path)


def _cut(message: str) -> str:
    return message if len(message) <= MESSAGE_LIMIT else message[: MESSAGE_LIMIT - 1] + "…"


class Compiled(CompiledSchema):
    def __init__(self, validator: Draft202012Validator, *, budget: float = CPU_BUDGET_SECONDS) -> None:
        self.validator = validator
        self._budget = budget

    def errors(self, instance: Any) -> list[tuple[str, str]]:
        started = time.process_time()
        found: list[tuple[str, str]] = []
        for error in self.validator.iter_errors(instance):
            at = pointer_of(list(error.absolute_path))
            if error.validator == "required" and isinstance(error.instance, dict):
                # jsonschema reports each missing field apart, each error carrying the whole list: keep one per field
                present = cast("dict[str, Any]", error.instance)
                names = cast("list[str]", error.validator_value)
                missing = [(f"{at}/{escape(name)}", "required") for name in names if name not in present]
                found += [entry for entry in missing if entry not in found]
            else:
                found.append((at, _cut(error.message)))
            if len(found) >= MAX_ERRORS:
                break
        if time.process_time() - started > self._budget:
            raise SchemaTooExpensive()
        return sorted(found)


def registry_refs(schema: Mapping[str, Any]) -> list[str]:
    """The registry references a schema's ``$ref`` values name, in order of first use."""
    found: list[str] = []
    for value in _REF_VALUE.findall(json.dumps(schema)):
        if REF.match(value) and value not in found:
            found.append(value)
    return found


def compile_schema(schema: Mapping[str, Any], referenced: Mapping[str, Mapping[str, Any]]) -> Compiled:
    """A validator for ``schema`` whose registry references resolve to ``referenced`` (reference → schema)."""
    registry: Registry[Any] = Registry()
    for uri, document in referenced.items():
        registry = registry.with_resource(uri, Resource.from_contents(document, default_specification=DRAFT202012))
    return Compiled(Draft202012Validator(cast("Mapping[str, Any]", schema), registry=registry))


@component
class ReplicaValidatorCache(ValidatorCache):
    """The replica's compiled validators, least recently used first out once ``capacity`` is reached."""

    def __init__(self, capacity: int = CACHE_CAPACITY) -> None:
        self._capacity = capacity
        self._entries: OrderedDict[tuple[Any, str, str], CompiledSchema] = OrderedDict()

    def get(self, key: tuple[Any, str, str]) -> CompiledSchema | None:
        compiled = self._entries.get(key)
        if compiled is not None:
            self._entries.move_to_end(key)
        return compiled

    def put(self, key: tuple[Any, str, str], compiled: CompiledSchema) -> None:
        self._entries[key] = compiled
        self._entries.move_to_end(key)
        while len(self._entries) > self._capacity:
            self._entries.popitem(last=False)
