"""What each part of the fixture handoff repository becomes, record by record."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from baton_import import plan_import
from baton_import.importer import LocalPlan

ANA = "ana@m-a1b2c3d4"
BEN = "ben@m-e5f6g7h8"


@pytest.fixture
def plan(handoff: Path) -> LocalPlan:
    return plan_import(handoff)


def record(plan: LocalPlan, source_id: str) -> Any:
    found = [r for r in plan.records if r.source_id == source_id]
    assert len(found) == 1, f"{source_id}: {len(found)} records"
    return found[0]


def test_every_part_of_the_repository_becomes_its_kind_of_record(plan: LocalPlan) -> None:
    assert plan.counts() == {
        "audit_record": 6,
        "delivery_policy": 1,
        "initiative": 1,
        "item": 4,
        "lesson": 3,
        "note": 3,
        "operation": 2,
        "plan": 5,
        "project": 3,
        "session_line": 4,
    }


def test_a_work_item_keeps_its_id_version_state_and_history_oldest_first(plan: LocalPlan) -> None:
    item = record(plan, "item:T-iabc00aaaaaa")
    payload = item.payload
    assert (item.source_version, payload["human_id"], payload["type"]) == (3, "T-iabc00aaaaaa", "task")
    assert payload["title"] == "[API] Refund endpoint"
    assert (payload["status"], payload["state"]) == ("doing", "in_progress")
    assert payload["scope"] == {"project": "globex/billing"}
    assert payload["links"] == ["I-checkout-revamp"]
    assert payload["created_by"] == BEN
    assert payload["lock"] == {
        "claimed_by": ANA,
        "claimed_at": "2026-11-20T09:00:00Z",
        "lock_expires": "2026-11-20T17:00:00Z",
    }
    assert [(e.version, e.actor, e.change, e.why) for e in item.changelog] == [
        (1, BEN, "create: task “Refund endpoint” in next", "customers ask for refunds"),
        (2, BEN, "edit: title", "name the API\nand say which one"),
        (3, ANA, "claim: branch feat/refunds", "picking it up"),
    ]


def test_a_changelog_heading_inside_fenced_code_stays_in_the_item_body(plan: LocalPlan) -> None:
    body = record(plan, "item:T-iabc00aaaaaa").payload["body"]
    assert "- v9 · this is an example inside a code block" in body
    assert body.startswith("## Done when")


def test_devkit_lock_expiry_and_hand_written_entries_are_kept(plan: LocalPlan) -> None:
    item = record(plan, "item:B-iabc00bbbbbb")
    assert item.payload["state"] == "canceled"
    first, *_, expiry, last = item.changelog
    assert (first.version, first.actor, first.change) == (
        None,
        "",
        "released in 26.11.3 (written by hand, not devkit's shape)",
    )
    assert first.at == "2026-11-12T08:00:00Z"  # the item's last update stands in for the missing time
    assert (expiry.version, expiry.actor) == (3, "devkit")
    assert expiry.change.startswith("lock of ana@m-a1b2c3d4 (codex) expired")
    assert (last.version, last.why) == (4, "duplicate of the idempotency work")


def test_devkit_states_map_to_batons_and_an_unknown_state_is_a_problem(plan: LocalPlan) -> None:
    states = {r.payload["human_id"]: r.payload["state"] for r in plan.records if r.kind == "item"}
    assert states == {
        "T-iabc00aaaaaa": "in_progress",
        "B-iabc00bbbbbb": "canceled",
        "F-iabc00cccccc": "ready",
        "T-fwkd0abcdef": "done",
    }
    assert [(p.file, p.message) for p in plan.problems] == [
        ("items/globex/billing/S-iabc00dddddd.md", "unknown status “paused”")
    ]


def test_an_initiative_item_is_scoped_to_its_initiative(plan: LocalPlan) -> None:
    assert record(plan, "item:F-iabc00cccccc").payload["scope"] == {"initiative": "checkout-revamp"}


def test_projects_come_from_the_registry_and_the_notes(plan: LocalPlan) -> None:
    payments = record(plan, "project:globex/billing").payload
    assert payments["remote_url"] == "https://github.com/globex/billing.git"
    assert payments["stack"] == ["python", "postgres"]
    assert payments["tags"] == ["payments", "backend"]
    ledger = record(plan, "project:globex/ledger").payload
    assert (ledger["name"], ledger["remote_url"]) == ("globex/ledger", None)


def test_a_note_keeps_its_sections_without_the_blocks_devkit_generates(plan: LocalPlan) -> None:
    note = record(plan, "note:globex/billing").payload
    assert note["front"] == {"status": "active", "priority": "high", "milestone": "Refunds v2", "due": "2026-12-31"}
    assert list(note["sections"]) == ["Purpose", "Current state", "Tasks", "Decisions and gotchas", "Links"]
    assert note["sections"]["Tasks"] == ""
    assert "## Not a section" in note["sections"]["Current state"]
    assert note["sections"]["Decisions and gotchas"] == "- Refunds are idempotent by the order id."


def test_an_initiative_brings_its_documents_as_plans_of_kind_doc(plan: LocalPlan) -> None:
    initiative = record(plan, "initiative:checkout-revamp").payload
    assert initiative["name"] == "Checkout revamp: one flow"
    assert initiative["projects"] == ["globex/billing", "globex/ledger"]
    assert initiative["sections"]["Risks and open questions"] == "- Bank refunds may need a new provider."
    docs = sorted(r.source_id for r in plan.records if r.kind == "plan" and r.payload["kind"] == "doc")
    assert docs == [
        "doc:initiatives/checkout-revamp/MIGRATION.md",
        "doc:initiatives/checkout-revamp/docs/flow.md",
        "doc:initiatives/checkout-revamp/source.md",
    ]
    assert record(plan, "doc:initiatives/checkout-revamp/docs/flow.md").payload["scope"] == {
        "initiative": "checkout-revamp"
    }


def test_a_devkit_plan_keeps_its_id_and_an_unversioned_plan_its_path(plan: LocalPlan) -> None:
    refunds = record(plan, "plan:P-iabc00eeeeee")
    assert refunds.source_version == 2
    assert (refunds.payload["title"], refunds.payload["kind"], refunds.payload["status"]) == (
        "Refunds: cards first",
        "spec",
        "approved",
    )
    assert refunds.payload["unrevised_edit"] is True  # its body_sha no longer matches the body
    assert [(e.version, e.change, e.why) for e in refunds.changelog] == [
        (1, "created from the spec template", None),
        (2, "approved", "reviewed with the team"),
    ]
    ideas = record(plan, "plan:plans/globex/billing/ideas.md").payload
    assert (ideas["human_id"], ideas["title"]) == (None, "Ideas")


def test_files_that_are_not_history_are_skipped_with_their_reason(plan: LocalPlan) -> None:
    reasons = {s.file: s.reason for s in plan.skipped}
    assert reasons["crew/crew.json"] == reasons["crew/README.md"] == "the crew roster is not imported (D14)"
    assert reasons["visual/"] == "visual captures are images, which baton does not store"
    assert reasons["presence/"] == "presence is each machine's live state, which baton keeps itself"
    assert reasons["plans/globex/billing/research/notes.md"].startswith("a file kept beside the plans")
    assert reasons["items/globex/billing/notes.txt"] == "not a work item file (items/<scope>/<id>.md)"
    assert reasons["initiatives/checkout-revamp/docs/data.csv"] == "not a Markdown document of the initiative"
    assert "PROJECTS.md" in reasons
    assert "plans/globex/billing/research/tool.ts" not in {r.source_file for r in plan.records}


def test_session_lines_carry_their_identity_branch_and_time(plan: LocalPlan) -> None:
    lines = sorted((r.payload for r in plan.records if r.kind == "session_line"), key=lambda p: p["local_time"])
    research, first, second, third = lines
    assert (research["scope"], research["agent"], research["identity"]) == (
        {"project": "_local/market-study"},
        "human",
        BEN,
    )
    assert (first["identity"], first["agent"], first["branch"]) == (BEN, "codex", "feat/refunds")
    assert first["text"] == "2 commit(s): add the refund model"
    assert first["original_time"] == "2026-11-19T10:15:00Z"
    assert (second["identity"], second["branch"], second["text"]) == (ANA, None, "refund API in review")
    assert third["scope"] == {"initiative": "checkout-revamp"}


def test_session_lines_have_stable_digests_as_ids(handoff: Path) -> None:
    first = sorted(r.source_id for r in plan_import(handoff).records if r.kind == "session_line")
    second = sorted(r.source_id for r in plan_import(handoff).records if r.kind == "session_line")
    assert first == second
    assert len(set(first)) == 4


def test_lessons_keep_their_sections_anchors_and_author(plan: LocalPlan) -> None:
    lesson = record(plan, "lesson:L-iabc00ffffff").payload
    assert (lesson["status"], lesson["occurrences"], lesson["archived"]) == ("open", 2, False)
    assert lesson["anchors"]["files"] == ["migrations/**"]
    assert lesson["anchors"]["errors"] == ["relation does not exist"]
    assert lesson["sections"]["Fix"] == ""
    assert "## Fix\nnot a section" in lesson["sections"]["Prevention"]
    assert (lesson["author_identity"], lesson["author_role"], lesson["agent_authored"]) == (
        ANA,
        "Senior engineer (Neo)",
        True,
    )


def test_a_person_s_lesson_is_not_agent_authored_and_global_and_archived_lessons_keep_their_place(
    plan: LocalPlan,
) -> None:
    global_lesson = record(plan, "lesson:L-iabc00gggggg").payload
    assert (global_lesson["scope"], global_lesson["agent_authored"], global_lesson["author_identity"]) == (
        {"global": "global"},
        False,
        BEN,
    )
    archived = record(plan, "lesson:L-iabc00hhhhhh").payload
    assert (archived["archived"], archived["status"], archived["scope"]) == (
        True,
        "retired",
        {"project": "globex/billing"},
    )


def test_a_delivery_policy_is_its_document_with_its_history_as_changelog(plan: LocalPlan) -> None:
    policy = record(plan, "policy:globex/billing")
    assert policy.source_version == 2
    assert policy.payload["document"] == {
        "versioning": "calver",
        "tag_format": "vYY.MM.PATCH",
        "release_flow": "tag-on-main",
        "test_gate": "full",
        "kind": "service",
    }
    assert [(e.version, e.why) for e in policy.changelog] == [(1, "first release policy"), (2, "refunds touch money")]


def test_operations_log_lines_carry_their_kind(plan: LocalPlan) -> None:
    kinds = sorted(r.payload["kind"] for r in plan.records if r.kind == "operation")
    assert kinds == ["gc", "sleep"]


def test_every_identity_the_repository_names_is_listed_for_the_map(plan: LocalPlan) -> None:
    assert plan.identities == frozenset({ANA, BEN})


def test_a_byte_order_mark_and_windows_line_ends_read_the_same(handoff: Path) -> None:
    rel = handoff / "items/globex/billing/T-iabc00aaaaaa.md"
    before = record(plan_import(handoff), "item:T-iabc00aaaaaa")
    rel.write_bytes(b"\xef\xbb\xbf" + rel.read_bytes().replace(b"\n", b"\r\n"))
    after = record(plan_import(handoff), "item:T-iabc00aaaaaa")
    assert after.payload == before.payload
    assert after.changelog == before.changelog
