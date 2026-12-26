"""Validating an instance against an exact registry version: errors with RFC 6901 pointers in a stable order,
compiled validators kept per organization, reference and pointer, a CPU budget per write, registry references
resolved from the registry and never fetched."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from baton_protocol.problems import ProblemType
from baton_server.registry.application.validation import (
    Compiled,
    ReplicaValidatorCache,
    compile_schema,
    registry_refs,
)
from baton_server.shared.kernel.errors import ValidationFailed

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")


def test_errors_carry_rfc_6901_pointers_in_a_stable_order() -> None:
    compiled = compile_schema(
        {
            "type": "object",
            "properties": {"a/b": {"type": "integer"}, "list": {"type": "array", "items": {"type": "string"}}},
            "required": ["need"],
        },
        {},
    )
    errors = compiled.errors({"a/b": "x", "list": ["ok", 3]})
    assert [pointer for pointer, _ in errors] == ["/a~1b", "/list/1", "/need"]
    assert errors[2][1] == "required"


def test_each_missing_required_field_is_one_error_at_its_pointer() -> None:
    schema = {"type": "object", "required": ["dataset", "tool", "tool_ref", "row_count"]}
    assert compile_schema(schema, {}).errors({"tool": "lakefs"}) == [
        ("/dataset", "required"),
        ("/row_count", "required"),
        ("/tool_ref", "required"),
    ]


def test_a_valid_instance_has_no_errors() -> None:
    assert compile_schema({"type": "string", "maxLength": 3}, {}).errors("abc") == []


def test_messages_are_cut_so_an_echoed_value_stays_short() -> None:
    [(pointer, message)] = compile_schema({"type": "integer"}, {}).errors("x" * 5000)
    assert pointer == ""
    assert len(message) <= 300


def test_a_validation_over_its_cpu_budget_answers_schema_too_expensive() -> None:
    compiled = Compiled(compile_schema({"type": "array", "items": {"type": "string"}}, {}).validator, budget=0.0)
    with pytest.raises(ValidationFailed) as raised:
        compiled.errors(list(range(2000)))
    assert raised.value.slug is ProblemType.SCHEMA_TOO_EXPENSIVE


def test_registry_references_resolve_from_the_documents_given_and_nothing_is_fetched() -> None:
    finding: dict[str, Any] = {"type": "object", "required": ["statement"]}
    schema = {"type": "array", "items": {"$ref": "baton:result-kind/finding@1"}}
    assert registry_refs(schema) == ["baton:result-kind/finding@1"]
    compiled = compile_schema(schema, {"baton:result-kind/finding@1": finding})
    assert compiled.errors([{"statement": "x"}, {}]) == [("/1/statement", "required")]


def test_the_replica_cache_keeps_a_bounded_number_of_validators() -> None:
    cache = ReplicaValidatorCache(capacity=2)
    first, second, third = (compile_schema({"type": "string"}, {}) for _ in range(3))
    cache.put((ORG, "org:result-kind/a@1", ""), first)
    cache.put((ORG, "org:result-kind/b@1", ""), second)
    assert cache.get((ORG, "org:result-kind/a@1", "")) is first
    cache.put((None, "baton:result-kind/c@1", "/details_schema"), third)
    assert cache.get((ORG, "org:result-kind/b@1", "")) is None
    assert cache.get((ORG, "org:result-kind/a@1", "")) is first
    assert cache.get((None, "baton:result-kind/c@1", "/details_schema")) is third
