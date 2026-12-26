"""Rules of contracts/openapi.yaml that Redocly cannot check: what an operation declares for answers clients rely on."""

from __future__ import annotations

from functools import cache
from pathlib import Path
from typing import Any, cast

import pytest
import yaml

CONTRACT = Path(__file__).resolve().parents[2] / "contracts" / "openapi.yaml"
METHODS = frozenset({"get", "put", "post", "patch", "delete"})

# The calls by which a client learns that its session ended and starts a new one (ADR 0037 decision 3): the CLI's
# doctor and header helper read the session, the heartbeat process beats it, the hook process posts its events.
SESSION_PROBES = ("getSession", "heartbeatSession", "postSessionEvent")


@cache
def _operations() -> dict[str, dict[str, Any]]:
    document = cast(dict[str, Any], yaml.safe_load(CONTRACT.read_text(encoding="utf-8")))
    found: dict[str, dict[str, Any]] = {}
    for item in cast(dict[str, dict[str, Any]], document["paths"]).values():
        for method, operation in item.items():
            if method in METHODS:
                found[str(operation["operationId"])] = cast(dict[str, Any], operation)
    return found


@pytest.mark.parametrize("operation_id", SESSION_PROBES)
def test_a_call_that_tells_a_client_its_session_ended_declares_409_session_ended(operation_id: str) -> None:
    operation = _operations()[operation_id]

    assert "409" in operation["responses"]
    assert "session-ended" in operation.get("x-baton-problems", [])


def test_every_confirmable_operation_lists_both_person_problems() -> None:
    # A write that takes a person confirmation answers person-confirmation-required without a valid one, and
    # person-required when its summary cannot name every change (ADR 0047, the PersonConfirmation header).
    confirmable = {
        operation_id: operation
        for operation_id, operation in _operations().items()
        if {"$ref": "#/components/parameters/PersonConfirmation"} in operation.get("parameters", [])
    }
    missing = {
        operation_id: sorted(
            {"person-required", "person-confirmation-required"} - set(operation.get("x-baton-problems", []))
        )
        for operation_id, operation in confirmable.items()
    }

    assert confirmable
    assert {operation_id: slugs for operation_id, slugs in missing.items() if slugs} == {}


def _nullable_values_refusing_null(node: object, where: str) -> list[str]:
    """Where a schema lets a value be null by its type, but a ``const`` or an ``enum`` beside it refuses null."""
    found: list[str] = []
    if isinstance(node, dict):
        schema = cast(dict[str, Any], node)
        kinds = schema.get("type")
        if kinds == "null" or (isinstance(kinds, list) and "null" in kinds):
            if "const" in schema and schema["const"] is not None:
                found.append(f"{where}: const {schema['const']!r}")
            if "enum" in schema and None not in schema["enum"]:
                found.append(f"{where}: enum without null")
        for key, value in schema.items():
            found += _nullable_values_refusing_null(value, f"{where}/{key}")
    elif isinstance(node, list):
        for index, value in enumerate(cast(list[object], node)):
            found += _nullable_values_refusing_null(value, f"{where}/{index}")
    return found


def test_a_value_the_contract_types_as_nullable_accepts_null() -> None:
    # JSON Schema applies every keyword: a type that allows null beside a const or an enum without null refuses the
    # null the type promises, so every answer that sends it fails a client's validation.
    document = yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))

    assert _nullable_values_refusing_null(document, "") == []
