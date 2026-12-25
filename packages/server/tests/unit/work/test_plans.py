"""Plans and specs (R26): revisions with a hash and a reason, approval and its reset, anchors, kind doc."""

import datetime as dt
import hashlib
import uuid

import pytest

from baton_protocol.problems import ProblemType
from baton_server.shared.kernel.errors import Forbidden, StaleVersion, TransitionNotAllowed, ValidationFailed
from baton_server.shared.kernel.events import TextField
from baton_server.work.domain.plans import Plan, PlanKind, PlanState, body_sha256, parse_anchors, template_body

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
PROJECT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-bbbbbbbbbbbb")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")
BEN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000b0b0")
NOW = dt.datetime(2026, 12, 21, 10, 0, tzinfo=dt.UTC)

SPEC = """# Invoice export

## Requirements

- **R1** (v1) Export a month of invoices.
- **R1.2** (v1) As CSV.

### AC-3 The file opens in a spreadsheet

```markdown
- **R9** inside a code block is not an anchor
```
"""


def body(text: str, member: uuid.UUID = ANA) -> TextField:
    return TextField("body", text, member, text_id=uuid.uuid4())


def reason(text: str = "first draft", member: uuid.UUID = ANA) -> TextField:
    return TextField("reason", text, member, text_id=uuid.uuid4())


def plan(kind: PlanKind = PlanKind.SPEC, text: str = SPEC) -> Plan:
    created, _, _ = Plan.create(
        id=uuid.uuid4(),
        org_id=ORG,
        human_id="P-i1jk00abcdef",
        kind=kind,
        project_id=PROJECT,
        initiative_id=None,
        title="Invoice export",
        body=body(text),
        reason=reason(),
        member_id=ANA,
        now=NOW,
    )
    return created


def test_anchors_are_requirement_ids_at_a_heading_or_a_bold_bullet_lead() -> None:
    """AC-103 (in part: the link stored): Requirement ids in a plan are addressable."""
    anchors = parse_anchors(SPEC)
    assert list(anchors) == ["R1", "R1.2", "AC-3"]
    assert anchors["AC-3"] == "The file opens in a spreadsheet"
    assert anchors["R1.2"] == "(v1) As CSV."


def test_a_table_row_whose_first_cell_is_an_id_is_an_anchor() -> None:
    """The row's id, plain or bold and with or without its outer pipes, takes the row's next non-empty cell."""
    table = (
        "| ID | Requirement | Priority |\n"
        "|:---|---|--:|\n"
        "| R1 | Refunds within 14 days | must |\n"
        "| **R2.1** | Partial refunds | should |\n"
        "| AC-7 |  | The refund is recorded |\n"
        "R3 | Refund in the original currency | must\n"
    )
    assert list(parse_anchors(table).items()) == [
        ("R1", "Refunds within 14 days"),
        ("R2.1", "Partial refunds"),
        ("AC-7", "The refund is recorded"),
        ("R3", "Refund in the original currency"),
    ]


def test_only_a_body_row_of_a_real_table_with_an_exact_id_is_an_anchor() -> None:
    """A header row, pipe lines with no delimiter row or one of another width, an id that is not the whole first
    cell, and tables in fenced code, a block quote or indented code make no anchor; a blank line ends a table."""
    body = """| R9 | R10 |
| --- | --- |

| R11 | no delimiter |

| ID | x |
| --- | --- | --- |
| R12 | x |

| ID | x |
| --- | --- |
| `R13` | code |
| R14 extra | x |
| *R15* | x |
| x | R16 |

```markdown
| ID | x |
| --- | --- |
| R19 | x |
```

> | ID | x |
> | --- | --- |
> | R17 | x |

    | ID | x |
    | --- | --- |
    | R20 | x |

| ID | x |
| --- | --- |
> a quote | ends the table
| R21 | x |

| ID | x |
| --- | --- |

| R18 | after |
"""
    assert parse_anchors(body) == {}


def test_a_table_inside_a_list_item_is_read_under_four_columns_and_outside_a_quote() -> None:
    """The console's Markdown spec reads the same text: a row at four columns ends the table, and a table whose header
    is four columns in, or in a quote, is not read."""
    body = (
        "- Requirements\n"
        "  | ID | Requirement |\n"
        "  | --- | --- |\n"
        "  | R4 | Refund in the original currency |\n"
        "    | R7 | Four columns in: the table ends |\n"
        "  | R8 | After its end |\n"
        "- Fees\n"
        "  - Per country\n"
        "    | ID | Fee |\n"
        "    | --- | --- |\n"
        "    | R5 | Four columns in |\n"
        "- Notes\n"
        "  > | ID | Note |\n"
        "  > | --- | --- |\n"
        "  > | R6 | A table in a quote |\n"
        "- Shifted\n"
        "    | ID | Note |\n"
        "    | --- | --- |\n"
        "  | R10 | Under a header four columns in |\n"
        "-\tTabbed\n"
        "    | ID | Step |\n"
        "    | --- | --- |\n"
        "    | R9 | A tab after the bullet |\n"
    )
    assert parse_anchors(body) == {"R4": "Refund in the original currency"}


def test_an_escaped_pipe_stays_in_its_cell_and_a_row_may_have_no_heading() -> None:
    table = "| ID | Requirement | Priority |\n| --- | --- | --- |\n| R1 | Refunds \\| returns | must |\n| R2 | |\n"
    table += "| R3 | A pipe at the end \\|\n"
    assert parse_anchors(table) == {"R1": "Refunds | returns", "R2": None, "R3": "A pipe at the end |"}


def test_the_first_place_an_id_appears_counts_across_headings_bullets_and_rows() -> None:
    assert parse_anchors("## R1 Scope\n\n| ID | Requirement |\n| --- | --- |\n| R1 | Other |\n") == {"R1": "Scope"}
    assert parse_anchors("| ID | Requirement |\n| --- | --- |\n| R2 | First |\n\n- **R2** Second\n") == {"R2": "First"}


def test_the_body_hash_is_sha256_of_its_utf8_bytes() -> None:
    assert body_sha256("café") == hashlib.sha256("café".encode()).hexdigest()


def test_creating_a_plan_records_version_one_in_draft_with_its_anchors() -> None:
    created, revision, events = Plan.create(
        id=uuid.uuid4(),
        org_id=ORG,
        human_id="P-i1jk00abcdef",
        kind=PlanKind.SPEC,
        project_id=PROJECT,
        initiative_id=None,
        title="Invoice export",
        body=body(SPEC),
        reason=reason(),
        member_id=ANA,
        now=NOW,
    )
    assert (created.state, created.version, revision.version) == (PlanState.DRAFT, 1, 1)
    assert sorted(created.anchors) == ["AC-3", "R1", "R1.2"]
    assert events[0].payload == {
        "human_id": "P-i1jk00abcdef",
        "kind": "spec",
        "version": 1,
        "sha256": body_sha256(SPEC),
    }


def test_a_doc_has_no_state_and_no_anchors() -> None:
    doc = plan(PlanKind.DOC)
    assert (doc.state, doc.anchors) == (None, {})
    with pytest.raises(TransitionNotAllowed):
        doc.approve(version=1, approver=BEN, approver_may_approve=True, reason=None, now=NOW)


def test_an_initiative_doc_takes_a_revision_with_its_hash_but_no_approval_and_no_anchor() -> None:
    """AC-150 (in part: the changelog line and the item link's answer): a doc plan, as the import makes MIGRATION.md,
    revises to version 2 with the hash of its new body; an approval is refused; its **R1** is no anchor to link."""
    doc = plan(PlanKind.DOC)
    revised = SPEC + "\n- **R1** (v1) Refunds move per currency.\n"

    revision, _ = doc.revise(
        body=body(revised), reason=reason("currencies"), title=None, based_on=1, member_id=ANA, now=NOW
    )

    assert (doc.version, revision.version, revision.sha256) == (2, 2, body_sha256(revised))
    with pytest.raises(TransitionNotAllowed):
        doc.approve(version=2, approver=BEN, approver_may_approve=True, reason=None, now=NOW)
    assert "R1" not in doc.anchors


def test_a_revision_needs_a_reason_and_the_version_it_revises() -> None:
    spec = plan()
    with pytest.raises(ValidationFailed) as raised:
        spec.revise(body=body(SPEC), reason=None, title=None, based_on=1, member_id=ANA, now=NOW)
    assert raised.value.slug is ProblemType.REASON_REQUIRED
    with pytest.raises(StaleVersion):
        spec.revise(body=body(SPEC), reason=reason("typo"), title=None, based_on=4, member_id=ANA, now=NOW)


def test_a_revision_ends_removed_anchors_and_adds_new_ones() -> None:
    spec = plan()
    changed = SPEC.replace("- **R1.2** (v1) As CSV.", "- **R2** (v1) As XLSX.")
    _, events = spec.revise(
        body=body(changed), reason=reason("XLSX too"), title=None, based_on=1, member_id=ANA, now=NOW
    )
    assert events[0].payload["anchors_added"] == ["R2"]
    assert events[0].payload["anchors_removed"] == ["R1.2"]
    assert spec.anchors["R1.2"].last_version == 1
    assert spec.anchors["R2"].first_version == 2


def test_the_last_revisers_member_cannot_approve() -> None:
    spec = plan()
    with pytest.raises(Forbidden) as raised:
        spec.approve(version=1, approver=ANA, approver_may_approve=True, reason=None, now=NOW)
    assert raised.value.slug is ProblemType.SELF_APPROVAL


def test_an_approval_names_the_version_it_covers_and_bumps_the_plan() -> None:
    spec = plan()
    revision, events = spec.approve(version=1, approver=BEN, approver_may_approve=True, reason=None, now=NOW)
    assert (spec.state, spec.approved_version, spec.version, revision.body_changed) == (PlanState.APPROVED, 1, 2, False)
    assert events[0].payload["version"] == 1


def test_an_approval_of_an_older_version_is_stale() -> None:
    spec = plan()
    spec.revise(body=body(SPEC + "\nmore"), reason=reason("more"), title=None, based_on=1, member_id=ANA, now=NOW)
    with pytest.raises(StaleVersion):
        spec.approve(version=1, approver=BEN, approver_may_approve=True, reason=None, now=NOW)


def test_a_changed_body_returns_an_approved_plan_to_draft_and_names_the_approval() -> None:
    spec = plan()
    spec.approve(version=1, approver=BEN, approver_may_approve=True, reason=None, now=NOW)
    revision, events = spec.revise(
        body=body(SPEC + "\nmore"), reason=reason("more"), title=None, based_on=2, member_id=ANA, now=NOW
    )
    assert (spec.state, spec.approved_version, revision.approval_covered_version) == (PlanState.DRAFT, None, 1)
    assert events[0].payload["approval_reset_from"] == 1


def test_the_same_body_keeps_the_approval() -> None:
    """AC-102: A revision with the same body keeps the approval."""
    spec = plan()
    spec.approve(version=1, approver=BEN, approver_may_approve=True, reason=None, now=NOW)
    _, events = spec.revise(
        body=body(SPEC), reason=reason("title only"), title="Export", based_on=2, member_id=ANA, now=NOW
    )
    assert (spec.state, spec.approved_version, spec.title) == (PlanState.APPROVED, 1, "Export")
    assert events[0].payload["body_changed"] is False


def test_an_approver_outside_the_policy_is_refused() -> None:
    with pytest.raises(Forbidden):
        plan().approve(version=1, approver=BEN, approver_may_approve=False, reason=None, now=NOW)


def test_a_superseded_plan_is_terminal() -> None:
    spec = plan()
    other = uuid.uuid4()
    events = spec.supersede(by_plan_id=other, reason=reason("replaced by the v2 spec"))
    assert (spec.state, spec.superseded_by_plan_id, events[0].payload) == (
        PlanState.SUPERSEDED,
        other,
        {"by": str(other), "moved_items": [], "moved_runs": []},
    )
    with pytest.raises(TransitionNotAllowed):
        spec.revise(body=body("x"), reason=reason("late"), title=None, based_on=spec.version, member_id=ANA, now=NOW)


def test_a_plan_cannot_supersede_itself() -> None:
    spec = plan()
    with pytest.raises(ValidationFailed):
        spec.supersede(by_plan_id=spec.id, reason=reason("replaced by itself"))


def test_a_body_hash_check_reports_drift() -> None:
    """AC-495: A body changed without a revision is reported."""
    spec = plan()
    assert spec.check_body(body_sha256(SPEC)) == []
    events = spec.check_body("0" * 64)
    assert events[0].type == "plan.body_drift_detected"
    assert events[0].payload == {"recorded_sha256": body_sha256(SPEC), "received_sha256": "0" * 64}
    assert spec.check_body(body_sha256(SPEC)) == [], "the plan keeps the hash of its own body"


def test_a_title_only_revision_does_not_make_its_member_the_bodys_author() -> None:
    spec = plan()
    spec.revise(body=body(SPEC, BEN), reason=reason("title", BEN), title="Export", based_on=1, member_id=BEN, now=NOW)
    spec.approve(version=2, approver=BEN, approver_may_approve=True, reason=None, now=NOW)
    assert spec.approved_by_member_id == BEN


def test_a_plan_belongs_to_exactly_one_project_or_one_initiative() -> None:
    initiative = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-cccccccccccc")
    for project_id, initiative_id in ((PROJECT, initiative), (None, None)):
        with pytest.raises(ValidationFailed, match="one project or one initiative"):
            Plan.create(
                id=uuid.uuid4(),
                org_id=ORG,
                human_id="P-i1jk00abcdeg",
                kind=PlanKind.SPEC,
                project_id=project_id,
                initiative_id=initiative_id,
                title="Invoice export",
                body=body(SPEC),
                reason=reason(),
                member_id=ANA,
                now=NOW,
            )


def test_only_an_imported_plan_takes_an_approval_recorded_outside_baton() -> None:
    draft = plan()
    with pytest.raises(TransitionNotAllowed):
        draft.record_imported_approval(approver=BEN, approval_id=uuid.uuid4(), now=NOW)
    assert (draft.state, draft.approved_version) == (PlanState.DRAFT, None)


def test_an_adr_holds_no_work() -> None:
    decision = plan(PlanKind.ADR)
    assert not decision.holds_work
    with pytest.raises(ValidationFailed, match="holds no work"):
        decision.require_work()
    plan(PlanKind.SPEC).require_work()


def test_each_kind_starts_with_the_sections_the_contract_lists_and_a_doc_with_none() -> None:
    """R26.1 as createPlan's description words it: each section a level-2 heading and one empty line, in order, and
    nothing else; an ADR's status is the plan's state, so it has no Status section."""
    assert {kind: template_body(kind) for kind in PlanKind} == {
        PlanKind.PLAN: "## Summary\n\n## Context\n\n## Goals\n\n## Non-goals\n\n## Approach\n\n## Steps\n\n"
        "## Verification\n\n## Risks\n\n## Open questions\n\n",
        PlanKind.SPEC: "## Summary\n\n## Problem\n\n## Who it is for\n\n## Requirements\n\n## Out of scope\n\n"
        "## Acceptance criteria\n\n## Risks\n\n## Open questions\n\n",
        PlanKind.SPIKE: "## Question\n\n## Timebox\n\n## Options\n\n## Method\n\n## Findings\n\n## Recommendation\n\n",
        PlanKind.BUGFIX: "## Symptom\n\n## How to reproduce\n\n## Expected and actual\n\n## Root cause\n\n## Fix\n\n"
        "## Verification\n\n## Prevention\n\n",
        PlanKind.ADR: "## Context\n\n## Decision\n\n## Options considered\n\n## Consequences\n\n",
        PlanKind.DOC: "",
    }
