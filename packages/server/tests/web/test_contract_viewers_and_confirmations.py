"""Where a viewer stands and which writes wait for a person confirmation, as the contract says (ADR 0048, ADR 0047).

Every operation names its ``x-baton-authorization.viewer`` (``reads``, ``refused`` or ``unaffected``); the
authentication filter marks exactly the refused ones, so the project access check answers 403 to a viewer there.
The operations that take ``X-Baton-Confirmation`` are exactly the gate's, each has baton's phrase, and every field of
its body is named by the summary, or the request is not confirmable: never a summary of a part of it.
"""

from __future__ import annotations

import dataclasses
import re
import uuid
from functools import cache
from pathlib import Path
from typing import Any, cast

import pytest
import yaml

from baton_server.identity.domain.confirmations import PHRASES, summarize
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.principal import Principal, PrincipalKind, Scope, Surface
from baton_server.shared.web.security import (
    CONFIRMABLE_OPERATIONS,
    VIEWER_REFUSED_OPERATIONS,
    confirmable_operation,
    marked,
    path_shape,
    refuses_viewers,
)

CONTRACT = Path(__file__).resolve().parents[4] / "contracts" / "openapi.yaml"
METHODS = ("get", "post", "put", "patch", "delete")
CONFIRMATION_PARAMETER = "#/components/parameters/PersonConfirmation"
SAMPLE_ID = "mbr_01jfb0q4z6x8n2m4k6h8g0f2d4"


@cache
def contract() -> dict[str, Any]:
    return cast("dict[str, Any]", yaml.safe_load(CONTRACT.read_text(encoding="utf-8")))


def operations() -> list[tuple[str, str, dict[str, Any]]]:
    return [
        (method.upper(), path, operation)
        for path, item in contract()["paths"].items()
        for method, operation in item.items()
        if method in METHODS
    ]


def concrete(path: str) -> str:
    return re.sub(r"\{[^}]*\}", SAMPLE_ID, path)


def viewer_of(operation: dict[str, Any]) -> str | None:
    return operation.get("x-baton-authorization", {}).get("viewer")


def test_every_operation_says_where_a_viewer_stands() -> None:
    missing = [
        op["operationId"] for _, _, op in operations() if viewer_of(op) not in ("reads", "refused", "unaffected")
    ]
    assert missing == []


def test_the_filters_refused_list_is_the_contracts() -> None:
    refused = {(method, path) for method, path, op in operations() if viewer_of(op) == "refused"}
    assert len(refused) > 100
    assert refused == VIEWER_REFUSED_OPERATIONS


@pytest.mark.parametrize(
    ("method", "path", "viewer"),
    [(method, path, viewer_of(op)) for method, path, op in operations()],
    ids=[op["operationId"] for _, _, op in operations()],
)
def test_a_request_is_marked_viewer_refused_exactly_when_its_operation_refuses_viewers(
    method: str, path: str, viewer: str
) -> None:
    assert refuses_viewers(method, concrete(path)) is (viewer == "refused")


def test_the_marked_caller_carries_the_refusal_and_reads_stay_unmarked() -> None:
    member = Principal(
        org_id=uuid.uuid4(),
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ, Scope.WORK}),
        trust=TrustLevel.DEVICE_CLI,
        surface=Surface.LOCAL,
        member_id=uuid.uuid4(),
        console_session_id=uuid.uuid4(),
    )
    item = "/v1/items/DOC-ihu5cyodam75"
    assert marked(member, "PATCH", item).viewer_refused
    assert not marked(member, "GET", item).viewer_refused
    assert marked(member, "PATCH", item).with_lane(uuid.uuid4()).viewer_refused  # kept on the lane's principal
    assert not dataclasses.replace(member).viewer_refused


def confirmable() -> dict[tuple[str, str], tuple[str, dict[str, Any]]]:
    return {
        (method, path): (op["operationId"], op)
        for method, path, op in operations()
        if CONFIRMATION_PARAMETER in [parameter.get("$ref") for parameter in op.get("parameters", [])]
    }


def test_the_gates_operations_are_the_ones_the_contract_gives_the_confirmation_header() -> None:
    declared = {(method, path_shape(path)): operation_id for (method, path), (operation_id, _) in confirmable().items()}
    assert len(declared) == 36
    assert declared == CONFIRMABLE_OPERATIONS
    assert set(PHRASES) == set(declared.values())
    for method, path in confirmable():
        assert confirmable_operation(method, path) is not None


def _schema(node: dict[str, Any]) -> dict[str, Any]:
    while "$ref" in node:
        node = contract()["components"]["schemas"][node["$ref"].rsplit("/", 1)[-1]]
    for key in ("anyOf", "oneOf"):
        if key in node:
            options = [_schema(option) for option in node[key] if option.get("type") != "null"]
            return options[0] if options else {"type": "null"}
    return node


def _sample(node: dict[str, Any], depth: int = 0) -> Any:
    """One value the schema accepts, every property of an object set (a sample of what a request can set)."""
    node = _schema(node)
    kind = node.get("type")
    kind = next((option for option in kind if option != "null"), "null") if isinstance(kind, list) else kind
    if "enum" in node:
        return next(value for value in node["enum"] if value is not None)
    if kind == "object" or "properties" in node:
        if depth >= 2:
            return {}
        return {name: _sample(child, depth + 1) for name, child in node.get("properties", {}).items()}
    if kind == "array":
        return [_sample(node.get("items", {}), depth + 1)] if depth < 2 else []
    if kind == "integer":
        return max(1, int(node.get("minimum", 1)))
    if kind == "boolean":
        return True
    if kind == "string":
        if node.get("format") == "date":
            return "2027-01-04"
        if node.get("format") == "date-time":
            return "2027-01-04T09:00:00Z"
        return "A note the requester wrote"
    return None


@pytest.mark.parametrize(
    ("operation_id", "operation", "path"),
    [(operation_id, op, path) for (_, path), (operation_id, op) in sorted(confirmable().items())],
    ids=[operation_id for _, (operation_id, _) in sorted(confirmable().items())],
)
def test_the_summary_of_each_confirmable_operation_names_every_field_its_request_sets(
    operation_id: str, operation: dict[str, Any], path: str
) -> None:
    content = operation.get("requestBody", {}).get("content", {}).get("application/json")
    body = _sample(content["schema"]) if content is not None else None
    target = concrete(path)

    # Each field alone is named, in baton's words, without the free text the requester chose.
    for field, value in (body or {}).items():
        alone = summarize(operation_id, target, {}, {field: value})
        assert alone is not None, f"{operation_id}: {field} alone cannot be summarized"
        assert alone.startswith(PHRASES[operation_id])
        assert f"{field} to " in alone
        assert "A note the requester wrote" not in alone
    # All at once, the summary names every field or the request is not confirmable: never a part of it.
    every = summarize(operation_id, target, {}, body)
    if every is not None:
        assert all(f"{field} to " in every for field in body or {}), every
    if body is None:
        assert every is not None


def test_the_composed_application_gives_the_command_gateway_identitys_confirmation_gate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pyfly.core import PyFlyApplication

    from baton_server.app import BatonApplication, configuration_path
    from baton_server.identity.application.confirmations import PersonConfirmationService
    from baton_server.shared.kernel.confirmations import PersonConfirmationGate

    monkeypatch.setenv("PYFLY_PROFILES_ACTIVE", "test")
    application = PyFlyApplication(BatonApplication, config_path=configuration_path())
    assert application.context.container._bindings.get(PersonConfirmationGate) == [PersonConfirmationService]
