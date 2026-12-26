"""A playbook step's requirements joined with the item template's where they can hold (D760), and a step of instances
many started with its parts: one instance per part, the run moving on once every instance closed (D761, ADR 0034)."""

import json
import uuid
from pathlib import Path
from typing import Any

import pytest

from baton_server.execution.domain.procedures import (
    CheckFact,
    Procedure,
    RequiredApproval,
    RequiredCheck,
    ResultFact,
    StepDefinition,
    StepFacts,
    TemplateRequirements,
    exit_needs,
    joined_outcome,
    without_approvers,
)
from baton_server.execution.domain.work import PinnedProcedure, ProgressRun, StepState
from baton_server.shared.kernel.assignment import Holder
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.events import TextField
from packages.server.tests.unit.shared.clock import START

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")
AGENT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000a6e07")
SESSION = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000005e5")
CONTRACTS = Path(__file__).resolve().parents[5] / "contracts"


def procedure(name: str) -> Procedure:
    document: dict[str, Any] = json.loads((CONTRACTS / "playbooks" / f"{name}.v1.json").read_text())
    return Procedure.of(document["ref"], "ab" * 32, document)


def template(name: str) -> TemplateRequirements:
    """An item type's requirements, read from its built-in document as the registry reads it."""
    document: dict[str, Any] = json.loads((CONTRACTS / "schemas" / "item-types" / f"{name}.v1.json").read_text())
    return TemplateRequirements(
        checks=tuple(RequiredCheck(c["kind"], c.get("on"), c.get("min", 1)) for c in document["required_checks"]),
        approvals=tuple(RequiredApproval(a["count"], a["role"]) for a in document["required_approvals"]),
        done_when=tuple(document["done_when"]),
    )


def criteria_texts(found: Procedure, key: str) -> list[str]:
    definition = found.step(key)
    assert definition is not None
    return [str(c.get("text")) for c in definition.exit if c.type == "criterion"]


def checks(found: Procedure, key: str) -> set[RequiredCheck]:
    definition = found.step(key)
    assert definition is not None
    return set(definition.checks)


def step_document(key: str, to: str, **fields: Any) -> dict[str, Any]:
    return {
        "key": key,
        "name": key.replace("-", " ").capitalize(),
        "performer": {"role": "contributor"},
        "checks": [],
        "transitions": [{"on": outcome, "to": to} for outcome in fields.get("outcomes", ["done"])],
        **fields,
    }


def chapters(*, outcomes: tuple[str, ...] = ("done",), to: str = "end") -> Procedure:
    """A report written one chapter per part: an outline, then the chapters (instances many)."""
    many = step_document(
        "chapters",
        to,
        instances="many",
        outcomes=list(outcomes),
        entry_criteria=[{"type": "step_closed", "step": "outline"}],
    )
    if to != "end":
        many["transitions"] = [{"on": outcomes[0], "to": "end"}, *({"on": o, "to": to} for o in outcomes[1:])]
    document = {
        "ref": "acme:playbook/report-by-chapter@1",
        "name": "report-by-chapter",
        "start": "outline",
        "steps": [step_document("outline", "chapters"), many],
    }
    return Procedure.of(document["ref"], "cd" * 32, document)


def run_of(found: Procedure) -> ProgressRun:
    run, _ = ProgressRun.start(
        org_id=ORG,
        run_id=uuid.uuid4(),
        session_id=SESSION,
        owner_member_id=ANA,
        goal=TextField("goal", "Write the payments report"),
        now=START,
        steps=found.plan(),
        playbook=PinnedProcedure(found.ref, found.digest),
    )
    return run


def part(name: str) -> TextField:
    return TextField("part", name, ANA, text_id=uuid.uuid4())


def started_chapters(found: Procedure, *names: str) -> tuple[ProgressRun, list[Any]]:
    run = run_of(found)
    outline, first = run.steps
    run.transition_step(outline.id, "start", now=START, session_id=SESSION)
    run.transition_step(outline.id, "close", now=START, glyph="✓", text=TextField("evidence", "Outline agreed"))
    first.hold(Holder.agent(AGENT, person=ANA))
    events = run.name_parts(first.id, [part(name) for name in names])
    run.transition_step(first.id, "start", now=START, session_id=SESSION)
    return run, events


def close(found: Procedure, run: ProgressRun, number: int, outcome: str = "done") -> None:
    step = next(step for step in run.steps if step.number == number)
    definition = found.step(step.definition_key)
    assert definition is not None
    if step.state is StepState.PENDING:
        run.transition_step(step.id, "start", now=START, session_id=SESSION)
    evidence = TextField("evidence", "Chapter written")
    run.transition_step(
        step.id, "close", now=START, glyph="✓", text=evidence, outcome=outcome, outcomes=definition.outcomes
    )


# -- the item template's requirements, step by step -----------------------------------------------------------------


def test_a_template_check_on_a_kind_joins_the_steps_whose_results_include_that_kind() -> None:
    found = procedure("market-research").joined(template("research"))
    assert RequiredCheck("fact_check", "finding", 1) in checks(found, "extract")
    assert checks(found, "frame") == set()
    assert checks(found, "synthesize") == set()
    done_when = list(template("research").done_when)
    assert criteria_texts(found, "review")[-1:] == done_when
    assert not set(done_when) & set(criteria_texts(found, "extract"))


def test_extract_cannot_close_on_its_findings_until_a_fact_check_passed_on_them() -> None:
    """AC-215 (in part: the refusal naming the finding): A step closes only with its required evidence."""
    found = procedure("market-research").joined(template("research"))
    run = run_of(found)
    extract = found.step("extract")
    assert extract is not None
    finding = ResultFact(uuid.uuid4(), "finding", "recorded")
    needs = exit_needs(run, extract, StepFacts(results=(finding,)), attested=True)
    assert [need.detail for need in needs] == ["1 passed fact_check check on finding by someone independent"]
    checked = CheckFact(uuid.uuid4(), "fact_check", finding.id, passed=True, independent=True)
    assert exit_needs(run, extract, StepFacts(results=(finding,), checks=(checked,)), attested=True) == []


def test_the_templates_approvals_and_done_when_join_only_the_steps_that_lead_to_the_end() -> None:
    found = procedure("document-generation").joined(template("document"))
    publish, draft, outline = found.step("publish"), found.step("draft"), found.step("outline")
    assert publish is not None
    assert draft is not None
    assert outline is not None
    assert publish.approvals == (RequiredApproval(1, "contributor"),)
    assert criteria_texts(found, "publish") == list(template("document").done_when)
    assert RequiredCheck("peer_review", "document_version", 1) in draft.checks
    assert draft.approvals == ()
    assert criteria_texts(found, "draft") == []
    assert (outline.checks, outline.approvals) == ((), ())


def test_a_template_check_without_a_kind_or_on_a_kind_no_step_requires_joins_the_steps_that_end_the_run() -> None:
    analysis = procedure("document-analysis").joined(template("analysis"))
    assert RequiredCheck("peer_review", None, 1) in checks(analysis, "approve")
    assert checks(analysis, "extract") == set()
    data = procedure("document-analysis").joined(template("data"))
    assert RequiredCheck("data_validation", "dataset_version", 1) in checks(data, "approve")
    assert checks(data, "intake") == set()


def test_a_from_template_step_takes_every_requirement_of_the_template() -> None:
    found = procedure("single-step").joined(template("document"))
    work = found.step("work")
    assert work is not None
    assert work.checks == (RequiredCheck("peer_review", "document_version", 1),)
    assert work.approvals == (RequiredApproval(1, "contributor"),)
    assert criteria_texts(found, "work") == list(template("document").done_when)


def test_the_union_keeps_the_stricter_of_a_requirement_both_name_and_never_drops_the_playbooks() -> None:
    document = {
        "ref": "acme:playbook/one-check@1",
        "name": "one-check",
        "start": "extract",
        "steps": [
            step_document(
                "extract",
                "end",
                results=[{"kind": "finding", "min": 1}],
                checks=[{"kind": "fact_check", "on": "finding", "min": 2}],
                approvals=[{"count": 1, "role": "maintainer"}],
                exit_criteria=[{"type": "criterion", "text": "Every claim is sourced."}],
            )
        ],
    }
    found = Procedure.of(document["ref"], "ef" * 32, document)
    weaker = TemplateRequirements(
        checks=(RequiredCheck("fact_check", "finding", 1),),
        approvals=(RequiredApproval(1, "maintainer"),),
        done_when=("Every claim is sourced.",),
    )
    stricter = TemplateRequirements(
        checks=(RequiredCheck("fact_check", "finding", 3),),
        approvals=(RequiredApproval(2, "maintainer"), RequiredApproval(1, "requester")),
    )
    kept = found.joined(weaker).step("extract")
    raised = found.joined(stricter).step("extract")
    assert kept is not None
    assert raised is not None
    assert kept.checks == (RequiredCheck("fact_check", "finding", 2),)
    assert kept.approvals == (RequiredApproval(1, "maintainer"),)
    assert criteria_texts(found.joined(weaker), "extract") == ["Every claim is sourced."]
    assert raised.checks == (RequiredCheck("fact_check", "finding", 3),)
    assert raised.approvals == (RequiredApproval(2, "maintainer"), RequiredApproval(1, "requester"))
    # each role is approved on its own: two by maintainers and one by the requester, never three by either
    run = run_of(found.joined(stricter))
    assert approval_details(run, raised, StepFacts()) == ["2 approvals by maintainer", "1 approval by requester"]
    by_maintainers = StepFacts(approvals=(("maintainer", 2),))
    assert approval_details(run, raised, by_maintainers) == ["1 approval by requester"]


def approval_details(run: ProgressRun, definition: StepDefinition, facts: StepFacts) -> list[str]:
    return [need.detail for need in exit_needs(run, definition, facts, attested=True) if need.type == "approval"]


@pytest.mark.parametrize(
    ("playbook", "item_type", "roles"),
    [
        ("data-analysis", "deliverable", ("requester", "maintainer")),
        ("data-analysis", "document", ("requester", "contributor")),
        ("document-analysis", "document", ("maintainer", "contributor")),
        ("market-research", "deliverable", ("requester", "maintainer")),
        ("market-research", "document", ("requester", "contributor")),
    ],
)
def test_a_built_in_pair_whose_roles_differ_needs_an_approval_by_each_role_and_closes_on_both(
    playbook: str, item_type: str, roles: tuple[str, str]
) -> None:
    """The playbook's last step names one role and the item's template another (D848): one need per role."""
    found = procedure(playbook).joined(template(item_type))
    last = next(step for step in found.steps if step.ends)
    run = run_of(found)
    first, second = roles
    assert approval_details(run, last, StepFacts()) == [f"1 approval by {first}", f"1 approval by {second}"]
    assert approval_details(run, last, StepFacts(approvals=((first, 1),))) == [f"1 approval by {second}"]
    assert approval_details(run, last, StepFacts(approvals=((first, 1), (second, 1)))) == []


def test_only_the_approval_of_a_role_nobody_may_give_says_so_in_the_needs() -> None:
    found = procedure("data-analysis").joined(template("deliverable"))
    last = next(step for step in found.steps if step.ends)
    marked = without_approvers(exit_needs(run_of(found), last, StepFacts(), attested=True), {"maintainer"})
    assert [need.detail for need in marked if need.type == "approval"] == [
        "1 approval by requester",
        "1 approval by maintainer: no member can give it now",
    ]


# -- one instance per part ------------------------------------------------------------------------------------------


def test_starting_a_many_step_with_parts_adds_one_pending_instance_per_part_beside_it() -> None:
    run, events = started_chapters(chapters(), "Market size", "Pricing", "Risks")
    first = run.steps[1]
    assert first.part is not None
    assert first.part.text == "Market size"
    added = run.steps[2:]
    assert [(s.number, s.instance, s.definition_key, s.state) for s in added] == [
        (3, 2, "chapters", StepState.PENDING),
        (4, 3, "chapters", StepState.PENDING),
    ]
    assert [s.part.text if s.part else None for s in added] == ["Pricing", "Risks"]
    assert all(s.assignee_agent_id == AGENT and s.assignee_member_id == ANA for s in added)
    assert all(s.depends_on == first.depends_on == (1,) for s in added)
    assert all(s.name == first.name and s.performer == first.performer for s in added)
    assert [entry.type for entry in events] == ["step.added", "step.added"]
    for entry, step in zip(events, added, strict=True):
        assert entry.payload["definition_key"] == "chapters"
        assert entry.payload["instance"] == step.instance
        assert step.part is not None
        assert entry.payload["part_text"] == step.part.text_id
        assert entry.texts == (step.part,)
        assert "Pricing" not in json.dumps(entry.payload, default=str)


def test_parts_name_only_a_running_many_step_that_has_no_other_instance_yet() -> None:
    found = chapters()
    run = run_of(found)
    outline = run.steps[0]
    run.transition_step(outline.id, "start", now=START, session_id=SESSION)
    with pytest.raises(ValidationFailed) as one:
        run.name_parts(outline.id, [part("Intro")])
    assert one.value.extensions["errors"] == [{"pointer": "/parts", "message": "a step of instances one"}]
    run, _ = started_chapters(found, "Market size", "Pricing")
    with pytest.raises(ValidationFailed) as again:
        run.name_parts(run.steps[1].id, [part("Risks")])
    assert again.value.extensions["errors"] == [{"pointer": "/parts", "message": "the step has other instances"}]


def test_two_equal_parts_are_refused_at_parts_and_add_no_instance() -> None:
    run = run_of(chapters())
    outline, first = run.steps
    run.transition_step(outline.id, "start", now=START, session_id=SESSION)
    run.transition_step(outline.id, "close", now=START, glyph="✓", text=TextField("evidence", "Outline agreed"))
    with pytest.raises(ValidationFailed) as twice:
        run.name_parts(first.id, [part("Pricing"), part("Market size"), part("Pricing")])
    assert twice.value.extensions["errors"] == [{"pointer": "/parts", "message": "1 to 100 different names"}]
    assert (len(run.steps), first.part) == (2, None)


def test_the_added_instances_keep_who_is_consulted_and_informed_the_parts_scope_and_the_estimate() -> None:
    run = run_of(chapters())
    outline, first = run.steps
    run.transition_step(outline.id, "start", now=START, session_id=SESSION)
    run.transition_step(outline.id, "close", now=START, glyph="✓", text=TextField("evidence", "Outline agreed"))
    reviewer, team = Holder.person(uuid.uuid4()), Holder.team(uuid.uuid4())
    first.consulted, first.informed = frozenset({reviewer}), frozenset({team})
    first.scope_patterns, first.estimate_minutes = ("reports/payments/**",), 90
    run.name_parts(first.id, [part("Market size"), part("Pricing"), part("Risks")])
    added = run.steps[2:]
    assert [(s.consulted, s.informed) for s in added] == [(frozenset({reviewer}), frozenset({team}))] * 2
    assert [(s.scope_patterns, s.estimate_minutes) for s in added] == [(("reports/payments/**",), 90)] * 2


def test_a_many_step_moves_on_once_every_instance_closed_on_the_outcome_they_all_chose() -> None:
    found = chapters()
    definition = found.step("chapters")
    assert definition is not None
    run, _ = started_chapters(found, "Market size", "Pricing")
    close(found, run, 2)
    assert joined_outcome(run, definition) is None
    close(found, run, 3)
    assert joined_outcome(run, definition) == "done"


def test_instances_that_closed_differently_move_on_the_first_declared_outcome_any_of_them_chose() -> None:
    """Declared order decides, not the forward outcome nor the names: rework comes before changes_requested."""
    found = chapters(outcomes=("approved", "rework", "changes_requested"), to="outline")
    definition = found.step("chapters")
    assert definition is not None
    run, _ = started_chapters(found, "Market size", "Pricing", "Risks")
    close(found, run, 2, "changes_requested")
    close(found, run, 3, "rework")
    skipped = run.steps[3]
    run.transition_step(skipped.id, "skip", now=START, reason=TextField("reason", "Covered in pricing"))
    assert joined_outcome(run, definition) == "rework"


def test_skipped_instances_count_as_closed_and_all_skipped_move_on_the_forward_outcome() -> None:
    found = chapters(outcomes=("approved", "changes_requested"), to="outline")
    definition = found.step("chapters")
    assert definition is not None
    run, _ = started_chapters(found, "Market size", "Pricing")
    close(found, run, 2, "changes_requested")
    run.transition_step(run.steps[2].id, "skip", now=START, reason=TextField("reason", "Merged into market size"))
    assert joined_outcome(run, definition) == "changes_requested"
    run, _ = started_chapters(found, "Market size", "Pricing")
    for step in run.steps[1:]:
        run.transition_step(step.id, "skip", now=START, reason=TextField("reason", "Dropped from the report"))
    assert joined_outcome(run, definition) == "approved"
