from __future__ import annotations

import json
from typing import Any

from tools.check_mcp_tools import ROOT, openapi_components, problems


def _document(*tools: dict[str, Any]) -> dict[str, Any]:
    return {
        "tools": list(tools),
        "$defs": {"Claim": {"type": "object", "properties": {"id": {"type": "string"}}}},
    }


def _tool(name: str, output: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "name": name,
        "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}}},
        "outputSchema": output if output is not None else {"type": "object", "$ref": "#/$defs/Claim"},
    }


def test_valid_tools_with_resolving_references_pass() -> None:
    assert problems(_document(_tool("baton_claim"), _tool("baton_release"))) == []


def test_a_reference_to_a_missing_definition_fails() -> None:
    found = problems(_document(_tool("baton_claim", {"type": "object", "$ref": "#/$defs/Lease"})))

    assert found == ["baton_claim: outputSchema: #/$defs/Lease does not resolve"]


def test_an_invalid_schema_fails() -> None:
    found = problems(_document(_tool("baton_claim", {"type": "object", "required": "id"})))

    assert len(found) == 1
    assert found[0].startswith("baton_claim: outputSchema:")


def test_a_duplicate_tool_name_fails() -> None:
    assert problems(_document(_tool("baton_claim"), _tool("baton_claim"))) == [
        "tool name 'baton_claim' appears 2 times"
    ]


def test_a_tool_without_an_output_schema_fails() -> None:
    tool = _tool("baton_claim")
    del tool["outputSchema"]

    assert problems(_document(tool)) == ["baton_claim: outputSchema is missing"]


def test_an_output_schema_that_is_a_bare_any_of_fails() -> None:
    bare = {"anyOf": [{"$ref": "#/$defs/Claim"}, {"type": "null"}]}

    assert problems(_document(_tool("baton_claim", bare))) == [
        "baton_claim: outputSchema: the top level must be type object, it is anyOf without a type"
    ]


def test_an_input_schema_of_another_type_fails() -> None:
    tool = _tool("baton_claim")
    tool["inputSchema"] = {"type": "array", "items": {"type": "string"}}

    assert problems(_document(tool)) == ["baton_claim: inputSchema: the top level must be type object, it is array"]


def test_a_type_list_that_allows_more_than_object_fails() -> None:
    found = problems(_document(_tool("baton_claim", {"type": ["object", "null"], "$ref": "#/$defs/Claim"})))

    assert found == ["baton_claim: outputSchema: the top level must be type object, it is ['object', 'null']"]


def test_the_contract_passes() -> None:
    document = json.loads((ROOT / "contracts/mcp-tools.json").read_text(encoding="utf-8"))

    assert problems(document, openapi_components(ROOT / "contracts/openapi.yaml")) == []


def _components(**schemas: dict[str, Any]) -> dict[str, Any]:
    return {"Claim": {"type": "object", "properties": {"id": {"type": "string"}}}, **schemas}


def test_a_definition_equal_to_its_openapi_component_passes() -> None:
    assert problems(_document(_tool("baton_claim")), _components()) == []


def test_a_definition_whose_validation_differs_from_its_openapi_component_fails() -> None:
    components = _components(Claim={"type": "object", "properties": {"id": {"type": "integer"}}})

    assert problems(_document(_tool("baton_claim")), components) == [
        "$defs.Claim differs from openapi.yaml's components.schemas.Claim at /properties/id/type"
    ]


def test_a_property_only_the_openapi_component_has_fails() -> None:
    components = _components(
        Claim={"type": "object", "properties": {"id": {"type": "string"}, "source": {"type": ["object", "null"]}}}
    )

    assert problems(_document(_tool("baton_claim")), components) == [
        "$defs.Claim differs from openapi.yaml's components.schemas.Claim at /properties/source: only in openapi.yaml"
    ]


def test_descriptions_examples_and_reference_paths_are_not_differences() -> None:
    document = _document(_tool("baton_claim"))
    document["$defs"]["Lease"] = {"type": "object", "properties": {"claim": {"$ref": "#/$defs/Claim"}}}
    components = _components(
        Claim={
            "type": "object",
            "description": "A claim.",
            "properties": {"id": {"type": "string", "examples": ["x"]}},
        },
        Lease={"type": "object", "properties": {"claim": {"$ref": "#/components/schemas/Claim"}}},
    )

    assert problems(document, components) == []


def test_a_definition_without_an_openapi_component_is_not_compared() -> None:
    document = _document(_tool("baton_claim"))
    document["$defs"]["SessionHandle"] = {"type": "string"}

    assert problems(document, _components()) == []
