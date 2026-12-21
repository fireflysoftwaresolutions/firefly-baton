"""The built-in documents the server loads at start from ``baton.contracts.dir`` (D108): every definition valid
against its meta-schema, its embedded schemas safe, its references resolved; the payload schemas built from the
contracts; and a start refused when a document is missing or invalid."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from baton_server.registry.application.contracts import (
    ContractDocumentsError,
    load_built_ins,
    load_definitions,
    load_payloads,
)
from baton_server.registry.domain.refs import SchemaKind, SchemaRef

CONTRACTS = Path(__file__).resolve().parents[5] / "contracts"


@pytest.fixture(scope="module")
def built_ins() -> Any:
    return load_built_ins(CONTRACTS)


@pytest.fixture
def copy(tmp_path: Path) -> Path:
    target = tmp_path / "contracts"
    shutil.copytree(CONTRACTS, target, ignore=shutil.ignore_patterns("*.md", ".*"))
    shutil.copy(CONTRACTS / "events.md", target / "events.md")
    return target


def problems_of(folder: Path) -> list[str]:
    return list(load_definitions(folder).problems)


def rewrite(path: Path, change: Any) -> None:
    document = json.loads(path.read_text(encoding="utf-8"))
    change(document)
    path.write_text(json.dumps(document), encoding="utf-8")


def test_every_built_in_definition_loads_with_its_meta_schema(built_ins: Any) -> None:
    refs = {str(document.ref) for document in built_ins.documents}
    assert {"baton:item-type/research@1", "baton:playbook/single-step@1", "baton:result-kind/finding@1"} <= refs
    assert {"baton:check-kind/fact_check@1", "baton:evidence-kind/approval@1", "baton:capability/research@1"} <= refs
    research = built_ins.document(SchemaRef.parse("baton:item-type/research@1"))
    assert research.meta_ref == SchemaRef.parse("baton:meta/item-type@1")
    assert research.title == "Research"
    metas = {str(document.ref) for document in built_ins.documents if document.ref.kind is SchemaKind.META}
    assert "baton:meta/playbook@1" in metas
    assert "baton:meta/common@1" in metas


def test_the_eleven_built_in_item_types_keep_the_prefixes_of_adr_0033(built_ins: Any) -> None:
    assert {item.key: item.prefix for item in built_ins.item_types} == {
        "task": "T",
        "feature": "F",
        "bug": "B",
        "spike": "S",
        "research": "RS",
        "analysis": "AN",
        "document": "DOC",
        "data": "DAT",
        "review": "RV",
        "decision": "DEC",
        "deliverable": "DLV",
    }
    assert all(str(item.template_ref) == f"baton:item-type/{item.key}@1" for item in built_ins.item_types)


def test_payload_schemas_are_built_from_the_contracts(built_ins: Any) -> None:
    by_ref = {str(document.ref): document for document in built_ins.documents}
    tools = json.loads((CONTRACTS / "mcp-tools.json").read_text(encoding="utf-8"))
    for tool in tools["tools"]:
        document = by_ref[f"baton:mcp-tool/{tool['name']}@1"].document
        assert document["properties"]["input"] == tool["inputSchema"]
        Draft202012Validator.check_schema(document)
    for ref in ("baton:handoff-package/handoff@1", "baton:briefing/briefing@1", "baton:hook-event/hook-event@1"):
        Draft202012Validator.check_schema(by_ref[ref].document)
    assert "baton:journal-payload/claim-granted@1" in by_ref
    assert "baton:live-event/claim-granted@1" in by_ref
    assert all(document.meta_ref is None for document in built_ins.documents if document.ref.kind.value == "mcp-tool")


def test_a_journal_payload_schema_requires_the_catalogs_fields_and_lets_optional_ones_be_null(built_ins: Any) -> None:
    schema = built_ins.document(SchemaRef.parse("baton:journal-payload/schema-published@1")).document
    validator = Draft202012Validator(schema)
    good = {"ref": "org:playbook/x@1", "kind": "playbook", "digest": "ab", "project": None, "based_on": None}
    assert list(validator.iter_errors(good)) == []
    assert sorted(schema["required"]) == ["digest", "kind", "ref"]
    assert [error.validator for error in validator.iter_errors({**good, "ref": 3})] == ["type"]
    assert [error.validator for error in validator.iter_errors({"kind": "playbook", "digest": "ab"})] == ["required"]
    surface = built_ins.document(SchemaRef.parse("baton:journal-payload/org-surface_changed@1")).document
    assert surface["properties"]["surface"] == {"enum": ["claude_connectors", "chatgpt_app", "api_tokens"]}


def test_a_live_event_schema_fixes_its_cloudevent_type(built_ins: Any) -> None:
    schema = built_ins.document(SchemaRef.parse("baton:live-event/claim-granted@1")).document
    assert schema["properties"]["type"] == {"const": "io.firefly.baton.claim.granted"}
    Draft202012Validator.check_schema(schema)


def test_a_missing_meta_schema_refuses_the_start(copy: Path) -> None:
    (copy / "schemas" / "meta" / "result-kind.schema.json").unlink()
    assert any("result-kind" in problem and "meta-schema" in problem for problem in problems_of(copy))
    with pytest.raises(ContractDocumentsError) as raised:
        load_built_ins(copy)
    assert raised.value.problems == problems_of(copy)


def test_a_definition_invalid_against_its_meta_schema_refuses_the_start(copy: Path) -> None:
    rewrite(copy / "schemas" / "item-types" / "research.v1.json", lambda d: d.update(prefix="P"))
    assert any(problem.startswith("schemas/item-types/research.v1.json: /prefix") for problem in problems_of(copy))


def test_a_reference_that_does_not_resolve_refuses_the_start(copy: Path) -> None:
    rewrite(copy / "schemas" / "item-types" / "research.v1.json", lambda d: d.update(result_kinds=["memo"]))
    assert "schemas/item-types/research.v1.json: /result_kinds/0: result kind 'memo' does not exist" in problems_of(
        copy
    )


def test_an_unsafe_embedded_schema_refuses_the_start(copy: Path) -> None:
    rewrite(
        copy / "schemas" / "result-kinds" / "report.v1.json",
        lambda d: d["details_schema"].setdefault("properties", {}).update(x={"type": "string", "pattern": "(a+)+"}),
    )
    assert any("details_schema" in p and "quantifies a group" in p for p in problems_of(copy))


def test_a_file_whose_name_disagrees_with_its_reference_refuses_the_start(copy: Path) -> None:
    (copy / "schemas" / "capabilities" / "code.v1.json").rename(copy / "schemas" / "capabilities" / "code.v2.json")
    assert any(problem.startswith("schemas/capabilities/code.v2.json: ref") for problem in problems_of(copy))


def test_a_broken_playbook_refuses_the_start(copy: Path) -> None:
    def unreachable(document: dict[str, Any]) -> None:
        document["steps"].append({**document["steps"][0], "key": "orphan"})

    rewrite(copy / "playbooks" / "single-step.v1.json", unreachable)
    assert any("orphan" in problem and "not reachable" in problem for problem in problems_of(copy))


def test_a_missing_events_catalog_refuses_the_start(copy: Path) -> None:
    (copy / "events.md").unlink()
    assert any("events.md" in problem for problem in load_payloads(copy).problems)
