"""The tool catalog read from contracts/mcp-tools.json: what tools/list, resources/list and prompts/list announce.

Every schema the server sends is self-contained (the contract's ``$defs`` it references travel with it), every tool
carries the annotations hosts need (R11.8), and the board's tools carry the MCP Apps metadata (R38.9).
"""

import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from baton_server.integration.mcp.catalog import Catalog, CatalogError

CONTRACT = Path(__file__).resolve().parents[4] / "contracts" / "mcp-tools.json"


@pytest.fixture(scope="module")
def catalog() -> Catalog:
    return Catalog.load(CONTRACT.parent)


def _document() -> dict[str, Any]:
    return json.loads(CONTRACT.read_text(encoding="utf-8"))


def _references(node: Any) -> set[str]:
    if isinstance(node, dict):
        found = {node["$ref"]} if isinstance(node.get("$ref"), str) else set()
        for value in node.values():
            found |= _references(value)
        return found
    if isinstance(node, list):
        return set().union(*(_references(item) for item in node)) if node else set()
    return set()


def test_it_holds_every_tool_of_the_contract_in_its_order(catalog: Catalog) -> None:
    """AC-52 (in part: the briefing resource with ttlMs and cacheScope): The MCP server offers every tool."""
    assert [tool.name for tool in catalog.tools] == [tool["name"] for tool in _document()["tools"]]


@pytest.mark.parametrize("key", ["input_schema", "output_schema"])
def test_every_schema_is_self_contained_and_valid(catalog: Catalog, key: str) -> None:
    for tool in catalog.tools:
        schema = getattr(tool, key)
        Draft202012Validator.check_schema(schema)
        for reference in _references(schema):
            assert reference.startswith("#/$defs/"), f"{tool.name}: {reference}"
            assert reference.removeprefix("#/$defs/") in schema["$defs"], f"{tool.name}: {reference} is not carried"


def test_a_schema_carries_only_the_definitions_it_reaches(catalog: Catalog) -> None:
    renew = catalog.tool("baton_renew")
    assert renew is not None
    assert set(renew.input_schema.get("$defs", {})) <= set(_document()["$defs"])
    assert len(renew.input_schema.get("$defs", {})) < len(_document()["$defs"])


def _annotations(schema: Any, inside_properties: bool = False) -> set[str]:
    """The ``description`` and ``examples`` keywords of a schema, at any depth (not property names)."""
    found: set[str] = set()
    if isinstance(schema, dict):
        for key, value in schema.items():
            if not inside_properties and key in ("description", "examples"):
                found.add(key)
            found |= _annotations(value, inside_properties=key in ("properties", "$defs", "patternProperties"))
    elif isinstance(schema, list):
        for item in schema:
            found |= _annotations(item)
    return found


def test_output_schemas_carry_their_definitions_without_descriptions_or_examples(catalog: Catalog) -> None:
    session = catalog.tool("baton_session")
    assert session is not None
    assert _annotations(session.output_schema["$defs"]) == set()
    assert "description" in json.dumps(session.input_schema)


def test_a_property_named_description_survives_in_an_output_schema(catalog: Catalog) -> None:
    item = catalog.tool("baton_task_add")
    assert item is not None
    work_item = item.output_schema["$defs"]["WorkItem"]
    assert "description" in work_item["properties"]


def test_every_output_schema_is_an_object_at_its_top(catalog: Catalog) -> None:
    assert [tool.name for tool in catalog.tools if tool.output_schema.get("type") != "object"] == []


def test_every_tool_has_a_title_and_the_three_hints(catalog: Catalog) -> None:
    """AC-142 (in part: the named read-only tools): Every tool is titled and annotated."""
    for tool in catalog.tools:
        listed = tool.listed()
        assert listed.title, tool.name
        assert listed.annotations is not None
        assert listed.annotations.title, tool.name
        assert listed.annotations.read_only_hint is not None, tool.name
        assert listed.annotations.destructive_hint is not None, tool.name
        assert listed.annotations.open_world_hint is False, tool.name


def test_the_destructive_tools_give_up_or_move_what_someone_holds_or_give_a_persons_answer(catalog: Catalog) -> None:
    destructive = {tool.name for tool in catalog.tools if tool.listed().annotations.destructive_hint}  # type: ignore[union-attr]
    assert destructive == {
        "baton_release",
        "baton_handoff",
        "baton_handoff_respond",
        "baton_session_end",
        "baton_step_approve",
        "baton_take_answer",
        "baton_assign",
        "baton_distribute_apply",
    }


def test_status_links_the_board_and_board_is_for_the_app_only(catalog: Catalog) -> None:
    status, board = catalog.tool("baton_status"), catalog.tool("baton_board")
    assert status is not None
    assert board is not None
    assert status.listed().meta == {
        "ui": {"resourceUri": "ui://baton/board"},
        "openai/outputTemplate": "ui://baton/board",
    }
    assert board.listed().meta == {"ui": {"resourceUri": "ui://baton/board", "visibility": ["app"]}}


def test_scopes_budgets_and_past_moments_come_from_the_contract(catalog: Catalog) -> None:
    check, claim, run = catalog.tool("baton_check"), catalog.tool("baton_claim"), catalog.tool("baton_run")
    assert check is not None
    assert claim is not None
    assert run is not None
    assert [scope.value for scope in claim.scopes] == ["claims"]
    assert check.text_budget == 1200
    assert run.takes_as_of
    assert not check.takes_as_of


def test_the_read_only_tools_that_serve_the_present_take_no_as_of(catalog: Catalog) -> None:
    now_only = {tool.name for tool in catalog.tools if tool.read_only and not tool.takes_as_of}
    assert now_only == {
        "baton_check",
        "baton_lessons_recall",
        "baton_briefing",
        "baton_distribute",
        "baton_inbox",
        "baton_team_view",
        "baton_project_overview",
        "search",
        "fetch",
    }


def test_resources_templates_and_prompts_are_the_contracts(catalog: Catalog) -> None:
    assert [resource.uri for resource in catalog.resources] == ["ui://baton/board"]
    assert [template.uri_template for template in catalog.resource_templates] == [
        "baton://sessions/{session}/briefing",
        "baton://projects/{project}/note",
        "baton://projects/{project}/policy",
    ]
    assert [prompt.name for prompt in catalog.prompts] == [
        "baton_start_work",
        "baton_handoff_draft",
        "baton_resolve_conflict",
    ]
    draft = catalog.prompt("baton_handoff_draft")
    assert draft is not None
    assert [(argument.name, argument.required) for argument in draft.arguments or []] == [
        ("session", True),
        ("receiver", False),
    ]


def test_an_unknown_tool_is_none(catalog: Catalog) -> None:
    assert catalog.tool("baton_nothing") is None


def test_a_reference_that_does_not_resolve_stops_the_load(tmp_path: Path) -> None:
    document = _document()
    document["tools"][0]["inputSchema"]["properties"]["resume"] = {"$ref": "#/$defs/Missing"}
    (tmp_path / "mcp-tools.json").write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(CatalogError, match=r"baton_session: #/\$defs/Missing does not resolve"):
        Catalog.load(tmp_path)


def test_a_tool_without_a_scope_stops_the_load(tmp_path: Path) -> None:
    document = _document()
    document["tools"][1]["x-baton"]["scopes"] = []
    (tmp_path / "mcp-tools.json").write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(CatalogError, match="baton_briefing names no scope"):
        Catalog.load(tmp_path)


def test_a_work_items_answer_carries_its_templates_own_sections(catalog: Catalog) -> None:
    """A research item's ``sources_to_use`` section passes the output schema the server announces (the REST answer's
    ``WorkItem.description``); a name outside the pattern, or more than twelve sections, does not."""
    spec = catalog.tool("baton_task_add")
    assert spec is not None
    definitions = spec.output_schema["$defs"]
    description = Draft202012Validator({**definitions["WorkItem"]["properties"]["description"], "$defs": definitions})
    section = {"text": "Eurostat trade data", "author": {"id": "mbr_01jfb0q4z6x8n2m4k6h8g0f2d4", "display_name": "Ana"}}
    sample = next(iter(description.iter_errors({"sources_to_use": section})), None)
    assert sample is None, sample.message if sample else None
    assert not description.is_valid({"Sources To Use": section})
    assert not description.is_valid({f"part_{index}": section for index in range(13)})
