"""The registry's domain rules: references, the safety rules of a published schema (ADR 0033, decision 6), digests,
withdrawal with a fix (D82), item types and their prefixes, templates as field schemas, playbook summaries."""

from __future__ import annotations

import datetime as dt
import hashlib
import uuid
from typing import Any

import pytest

from baton_protocol.problems import ProblemType
from baton_server.registry.domain.canonical import NotCanonicalError, jcs
from baton_server.registry.domain.documents import SchemaDocument
from baton_server.registry.domain.item_types import RESERVED_PREFIXES, ItemType
from baton_server.registry.domain.playbooks import PlaybookOutline
from baton_server.registry.domain.refs import Namespace, SchemaKind, SchemaRef
from baton_server.registry.domain.safety import schema_problems
from baton_server.registry.domain.templates import ItemTemplate, RequiredApproval, RequiredCheck
from baton_server.shared.kernel.errors import Conflict, Forbidden, StaleVersion, TransitionNotAllowed, ValidationFailed
from baton_server.shared.kernel.events import TextField


def errors_of(error: ValidationFailed) -> list[tuple[str, str]]:
    return [(entry["pointer"], entry["message"]) for entry in error.extensions["errors"]]


# -- references ------------------------------------------------------------------------------------------------------


def test_a_reference_parses_into_its_parts_and_prints_back() -> None:
    ref = SchemaRef.parse("org:playbook/vendor-due-diligence@3")
    assert (ref.namespace, ref.kind, ref.name, ref.version) == (
        Namespace.ORG,
        SchemaKind.PLAYBOOK,
        "vendor-due-diligence",
        3,
    )
    assert str(ref) == "org:playbook/vendor-due-diligence@3"
    assert str(ref.family) == "org:playbook/vendor-due-diligence"


@pytest.mark.parametrize(
    "text",
    ["baton:item-type/research", "org:playbook/Vendor@1", "org:playbook/x@0", "acme:playbook/x@1", "org:playbook/x@01"],
)
def test_malformed_references_answer_validation_at_the_pointer(text: str) -> None:
    with pytest.raises(ValidationFailed) as raised:
        SchemaRef.parse(text, pointer="/template")
    assert raised.value.slug is ProblemType.VALIDATION
    assert errors_of(raised.value)[0][0] == "/template"


def test_a_reference_to_a_kind_the_registry_does_not_have_is_an_unknown_version() -> None:
    with pytest.raises(ValidationFailed) as raised:
        SchemaRef.parse("org:widget/thing@1", pointer="/kind_ref")
    assert raised.value.slug is ProblemType.SCHEMA_VERSION_UNKNOWN
    assert errors_of(raised.value)[0][0] == "/kind_ref"


def test_only_definition_kinds_name_a_meta_schema() -> None:
    assert str(SchemaKind.RESULT_KIND.meta_ref) == "baton:meta/result-kind@1"
    assert SchemaKind.MCP_TOOL.meta_ref is None
    assert SchemaKind.META.meta_ref is None


# -- safety rules ----------------------------------------------------------------------------------------------------


def nested(depth: int) -> dict[str, Any]:
    schema: dict[str, Any] = {"type": "string"}
    for _ in range(depth):
        schema = {"type": "object", "properties": {"a": schema}}
    return schema


def test_a_plain_schema_is_safe() -> None:
    assert schema_problems({"type": "object", "properties": {"n": {"type": "integer", "pattern": "^[a-z]+$"}}}) == []


def test_a_schema_over_64_kib_is_refused() -> None:
    big = {"type": "object", "description": "x" * (64 * 1024)}
    assert [pointer for pointer, _ in schema_problems(big)] == [""]


def test_a_schema_nested_deeper_than_32_is_refused() -> None:
    assert schema_problems(nested(15)) == []
    problems = schema_problems(nested(16))
    assert problems
    assert "deeper than 32" in problems[0][1]


def test_a_schema_with_more_than_1000_subschemas_is_refused() -> None:
    wide = {"type": "object", "properties": {f"p{i}": {"type": "string"} for i in range(1000)}}
    assert schema_problems(wide) == []
    wider = {"type": "object", "properties": {f"p{i}": {"type": "string"} for i in range(1001)}}
    assert any("1000 subschemas" in message for _, message in schema_problems(wider))


@pytest.mark.parametrize(
    "ref", ["https://example.org/evil.json", "file:///etc/passwd", "other.json#/x", "urn:baton:something"]
)
def test_a_remote_or_relative_ref_is_refused(ref: str) -> None:
    problems = schema_problems({"properties": {"x": {"$ref": ref}}})
    assert problems == [("/properties/x/$ref", "$ref is neither local (#…) nor a registry reference")]


def test_local_and_registry_refs_are_allowed() -> None:
    schema = {"$defs": {"a": {"type": "string"}}, "properties": {"x": {"$ref": "#/$defs/a"}}}
    assert schema_problems(schema) == []
    assert schema_problems({"$ref": "baton:result-kind/finding@1"}) == []


@pytest.mark.parametrize(
    ("pattern", "message"),
    [
        ("(a+)+$", "quantifies a group that holds a quantifier"),
        ("^(\\w*)*x", "quantifies a group that holds a quantifier"),
        ("(a)\\1", "has a backreference"),
        ("(?P<x>a)(?P=x)", "has a backreference"),
        ("a" * 201, "longer than 200 characters"),
    ],
)
def test_unsafe_patterns_are_refused_in_pattern_and_pattern_properties(pattern: str, message: str) -> None:
    assert [m for _, m in schema_problems({"pattern": pattern})] == [f"pattern {message}"]
    assert [m for _, m in schema_problems({"patternProperties": {pattern: {}}})] == [f"pattern {message}"]


# -- RFC 8785 --------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("number", "written"),
    [
        (0.0, "0"),
        (-0.0, "0"),
        (4.5, "4.5"),
        (0.002, "0.002"),
        (0.000001, "0.000001"),
        (1e-7, "1e-7"),
        (1.5e-7, "1.5e-7"),
        (123.0, "123"),
        (1e21, "1e+21"),
        (1e30, "1e+30"),
        (5e-324, "5e-324"),
        (1.2345678901234568e20, "123456789012345680000"),
        (-1.7976931348623157e308, "-1.7976931348623157e+308"),
        (333333333.3333333, "333333333.3333333"),
    ],
)
def test_numbers_are_written_as_ecmascript_writes_a_double(number: float, written: str) -> None:
    assert jcs(number) == written.encode()


def test_members_sort_by_utf16_code_units_and_strings_keep_minimal_escapes() -> None:
    # RFC 8785, section 3.2.3: UTF-16 order puts U+1F600 (a surrogate pair) before U+FB33.
    value = {
        "\u20ac": 1,
        "\r": 2,
        "\ufb33": 3,
        "1": 4,
        "\U0001f600": 5,
        "\u0080": 6,
        "\u00f6": 7,
        "$ref": 'a\u001fb\n"é',
    }
    assert jcs(value) == (
        '{"\\r":2,"$ref":"a\\u001fb\\n\\"é","1":4,"\u0080":6,"\u00f6":7,"\u20ac":1,"\U0001f600":5,"\ufb33":3}'.encode()
    )


def test_values_json_cannot_carry_are_refused() -> None:
    for value in (float("nan"), float("inf"), {1: "x"}, {"a": object()}):
        with pytest.raises(NotCanonicalError):
            jcs(value)


# -- documents -------------------------------------------------------------------------------------------------------

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
MEMBER = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-000000000001")
NOW = dt.datetime(2026, 12, 21, 10, 0, tzinfo=dt.UTC)
REASON = TextField("reason", "The vendor review needs a security step.", MEMBER)


def playbook(name: str = "vendor-review", version: int = 1) -> SchemaDocument:
    document, _ = SchemaDocument.publish(
        org_id=ORG,
        ref=SchemaRef(Namespace.ORG, SchemaKind.PLAYBOOK, name, version),
        title="Vendor review",
        document={"name": name, "steps": [{"key": "a"}], "weight": 0.5},
        published_by_member_id=MEMBER,
        reason=REASON,
        now=NOW,
    )
    return document


def test_publishing_stores_the_sha256_of_the_rfc_8785_form_and_journals_it() -> None:
    document, events = SchemaDocument.publish(
        org_id=ORG,
        ref=SchemaRef.parse("org:playbook/vendor-review@2"),
        title="Vendor review",
        document={"steps": [], "name": "vendor-review"},
        published_by_member_id=MEMBER,
        reason=REASON,
        now=NOW,
        based_on=SchemaRef.parse("org:playbook/vendor-review@1"),
    )
    assert document.digest == hashlib.sha256(b'{"name":"vendor-review","steps":[]}').digest()
    assert document.meta_ref == SchemaRef.parse("baton:meta/playbook@1")
    [event] = events
    assert (event.type, event.subject_type, str(event.subject_id)) == (
        "schema.published",
        "schema",
        "org:playbook/vendor-review@2",
    )
    assert event.payload == {
        "ref": "org:playbook/vendor-review@2",
        "kind": "playbook",
        "digest": document.digest.hex(),
        "project": None,
        "based_on": "org:playbook/vendor-review@1",
    }
    assert event.texts == (REASON,)


def test_only_a_playbook_belongs_to_a_project_and_only_definitions_are_published() -> None:
    with pytest.raises(ValidationFailed) as raised:
        SchemaDocument.publish(
            org_id=ORG,
            ref=SchemaRef.parse("org:result-kind/memo@1"),
            title="Memo",
            document={},
            published_by_member_id=MEMBER,
            reason=REASON,
            now=NOW,
            project_id=uuid.uuid4(),
        )
    assert errors_of(raised.value) == [("/project", "only a playbook belongs to a project")]
    with pytest.raises(ValidationFailed) as raised:
        SchemaDocument.publish(
            org_id=ORG,
            ref=SchemaRef.parse("org:mcp-tool/x@1"),
            title="X",
            document={},
            published_by_member_id=MEMBER,
            reason=REASON,
            now=NOW,
        )
    assert errors_of(raised.value) == [("/kind", "only baton publishes mcp-tool documents")]


def test_withdrawing_names_the_fix_and_journals_it_once() -> None:
    wrong, fixed = playbook(version=1), playbook(version=2)
    events = wrong.withdraw(fixed_by=fixed, reason=REASON, now=NOW)
    assert (wrong.withdrawn_at, wrong.withdrawn_by, wrong.withdraw_reason) == (NOW, fixed.ref, REASON)
    assert [(event.type, dict(event.payload)) for event in events] == [
        ("schema.withdrawn", {"ref": "org:playbook/vendor-review@1", "fixed_by": "org:playbook/vendor-review@2"})
    ]
    with pytest.raises(TransitionNotAllowed):
        wrong.withdraw(fixed_by=fixed, reason=REASON, now=NOW)


@pytest.mark.parametrize(
    ("fix", "message"),
    [
        (lambda: playbook(version=1), "the fix is a later version of the same name"),
        (lambda: playbook(name="other-review", version=2), "the fix is a later version of the same name"),
    ],
)
def test_the_fix_is_a_later_version_of_the_same_name(fix: Any, message: str) -> None:
    with pytest.raises(ValidationFailed) as raised:
        playbook(version=1).withdraw(fixed_by=fix(), reason=REASON, now=NOW)
    assert errors_of(raised.value) == [("/fixed_by", message)]


def test_a_withdrawn_fix_cannot_fix_another_version() -> None:
    first, second, third = playbook(version=1), playbook(version=2), playbook(version=3)
    second.withdraw(fixed_by=third, reason=REASON, now=NOW)
    with pytest.raises(ValidationFailed) as raised:
        first.withdraw(fixed_by=second, reason=REASON, now=NOW)
    assert raised.value.slug is ProblemType.SCHEMA_WITHDRAWN
    assert raised.value.extensions["fixed_by"] == "org:playbook/vendor-review@3"


def test_a_new_write_on_a_withdrawn_version_answers_schema_withdrawn_with_the_fix() -> None:
    wrong, fixed = playbook(version=1), playbook(version=2)
    wrong.require_current("/playbook")
    wrong.withdraw(fixed_by=fixed, reason=REASON, now=NOW)
    with pytest.raises(ValidationFailed) as raised:
        wrong.require_current("/playbook")
    assert raised.value.slug is ProblemType.SCHEMA_WITHDRAWN
    assert raised.value.extensions["fixed_by"] == "org:playbook/vendor-review@2"
    assert errors_of(raised.value) == [("/playbook", "org:playbook/vendor-review@1 is withdrawn")]


def test_built_in_documents_are_never_withdrawn_by_an_organization() -> None:
    built_in = SchemaDocument.built_in(
        org_id=ORG, ref=SchemaRef.parse("baton:playbook/single-step@1"), title="Single step", document={}, now=NOW
    )
    later = SchemaDocument.built_in(
        org_id=ORG, ref=SchemaRef.parse("baton:playbook/single-step@2"), title="Single step", document={}, now=NOW
    )
    with pytest.raises(Forbidden):
        built_in.withdraw(fixed_by=later, reason=REASON, now=NOW)


# -- item types ------------------------------------------------------------------------------------------------------

TEMPLATE = SchemaRef.parse("org:item-type/market-brief@1")


def market_brief() -> ItemType:
    item_type, _ = ItemType.create(
        org_id=ORG, key="market-brief", name="Market brief", prefix="MB", template_ref=TEMPLATE, now=NOW
    )
    return item_type


def test_creating_a_type_journals_its_key_prefix_and_template() -> None:
    item_type, events = ItemType.create(
        org_id=ORG, key="market-brief", name=" Market brief ", prefix="MB", template_ref=TEMPLATE, now=NOW
    )
    assert (item_type.name, item_type.built_in, item_type.hidden, item_type.version) == (
        "Market brief",
        False,
        False,
        1,
    )
    assert [(event.type, event.subject_type, event.subject_id, dict(event.payload)) for event in events] == [
        (
            "item_type.created",
            "item_type",
            "market-brief",
            {"key": "market-brief", "prefix": "MB", "template": str(TEMPLATE), "changed": None, "hidden": None},
        )
    ]


@pytest.mark.parametrize("prefix", sorted(RESERVED_PREFIXES))
def test_a_reserved_prefix_is_taken(prefix: str) -> None:
    with pytest.raises(Conflict) as raised:
        ItemType.create(org_id=ORG, key="x", name="X", prefix=prefix, template_ref=TEMPLATE, now=NOW)
    assert raised.value.slug is ProblemType.ITEM_TYPE_TAKEN


@pytest.mark.parametrize(
    ("key", "prefix", "pointer"),
    [("Market", "MB", "/key"), ("m" * 41, "MB", "/key"), ("brief", "mb", "/prefix"), ("brief", "ABCD", "/prefix")],
)
def test_keys_and_prefixes_follow_their_patterns(key: str, prefix: str, pointer: str) -> None:
    with pytest.raises(ValidationFailed) as raised:
        ItemType.create(org_id=ORG, key=key, name="X", prefix=prefix, template_ref=TEMPLATE, now=NOW)
    assert errors_of(raised.value)[0][0] == pointer


def test_a_change_renames_hides_and_moves_the_template_with_the_version() -> None:
    item_type = market_brief()
    newer = SchemaRef.parse("org:item-type/market-brief@2")
    events = item_type.change(name="Brief", hidden=True, template_ref=newer, based_on=1)
    assert (item_type.name, item_type.hidden, item_type.template_ref, item_type.version) == ("Brief", True, newer, 2)
    assert [dict(event.payload) for event in events] == [
        {
            "key": "market-brief",
            "prefix": "MB",
            "template": str(newer),
            "changed": ["hidden", "name", "template"],
            "hidden": True,
        }
    ]


def test_a_change_on_an_older_version_is_stale() -> None:
    item_type = market_brief()
    item_type.change(name="Brief", based_on=1)
    with pytest.raises(StaleVersion) as raised:
        item_type.change(hidden=True, based_on=1)
    assert raised.value.current_version == 2


def test_a_change_that_changes_nothing_writes_nothing() -> None:
    item_type = market_brief()
    assert item_type.change(name="Market brief", hidden=False, based_on=1) == []
    assert item_type.version == 1


def test_a_new_template_stays_on_the_types_own_name() -> None:
    with pytest.raises(ValidationFailed) as raised:
        market_brief().change(template_ref=SchemaRef.parse("org:item-type/other@2"), based_on=1)
    assert errors_of(raised.value) == [("/template", "a template of market-brief")]


# -- templates -------------------------------------------------------------------------------------------------------

BRIEF: dict[str, Any] = {
    "key": "market-brief",
    "prefix": "MB",
    "fields": [
        {"name": "market", "label": "Market", "value_kind": "text", "required": True, "max_length": 40},
        {"name": "size", "label": "Size", "value_kind": "number", "required": False},
        {"name": "due", "label": "Due", "value_kind": "date", "required": False},
        {"name": "stage", "label": "Stage", "value_kind": "choice", "required": False, "choices": ["draft", "final"]},
        {"name": "owner", "label": "Owner", "value_kind": "member", "required": False},
        {"name": "link", "label": "Link", "value_kind": "uri", "required": False},
        {"name": "public", "label": "Public", "value_kind": "boolean", "required": False},
        {"name": "notes", "label": "Notes", "value_kind": "long_text", "required": False},
    ],
    "sections": [{"name": "question", "label": "Question", "required": True}],
    "done_when": ["A brief is approved."],
    "required_checks": [{"kind": "fact_check", "on": "finding", "min": 1}],
    "required_approvals": [{"count": 1, "role": "maintainer"}],
    "result_kinds": ["report"],
    "procedure": "baton:playbook/single-step@1",
}


def test_a_template_reads_its_fields_sections_requirements_and_procedure() -> None:
    template = ItemTemplate.of(BRIEF)
    assert [field.name for field in template.fields][:3] == ["market", "size", "due"]
    assert template.required_sections == ("question",)
    assert template.required_checks == (RequiredCheck("fact_check", "finding", 1),)
    assert template.required_approvals == (RequiredApproval(1, "maintainer"),)
    assert template.result_kinds == ("report",)
    assert str(template.procedure) == "baton:playbook/single-step@1"


def test_the_fields_schema_requires_the_required_fields_and_types_each_value() -> None:
    schema = ItemTemplate.of(BRIEF).fields_schema()
    assert schema["required"] == ["market"]
    assert schema["additionalProperties"] is False
    properties = schema["properties"]
    assert properties["market"] == {"type": "string", "minLength": 1, "maxLength": 40}
    assert properties["size"] == {"type": ["number", "null"]}
    assert properties["stage"] == {"enum": ["draft", "final", None]}
    assert properties["public"] == {"type": ["boolean", "null"]}
    assert properties["owner"]["pattern"] == "^mbr_[0-9a-hjkmnp-tv-z]{26}$"
    assert properties["due"]["pattern"] == "^[0-9]{4}-[0-9]{2}-[0-9]{2}$"
    assert properties["notes"]["maxLength"] == 10_000
    assert schema_problems(schema) == []


def test_the_required_fields_a_newer_template_adds_are_those_an_item_lacks() -> None:
    older = ItemTemplate.of({**BRIEF, "fields": BRIEF["fields"][1:]})
    newer = ItemTemplate.of(BRIEF)
    assert newer.missing_required({"size": 3}) == ["market"]
    assert newer.missing_required({"market": "EU"}) == []
    assert older.missing_required({}) == []


# -- playbooks -------------------------------------------------------------------------------------------------------


def test_a_playbook_summary_counts_steps_and_sorts_the_capabilities_it_names() -> None:
    document = {
        "title": "Market research",
        "description": "Frame, collect, synthesize.",
        "item_type": "research",
        "steps": [
            {"key": "frame", "performer": {"role": "requester"}},
            {"key": "collect", "performer": {"capability": "research"}},
            {"key": "write", "performer": {"capability": "writing"}},
            {"key": "check", "performer": {"capability": "research"}},
        ],
    }
    summary = PlaybookOutline.of(document)
    assert (summary.title, summary.description, summary.item_type, summary.steps) == (
        "Market research",
        "Frame, collect, synthesize.",
        "research",
        4,
    )
    assert summary.capabilities == ("research", "writing")
