"""Playbook procedures as a run follows them, on the built-in documents of contracts/playbooks: the steps a version
plans, what a step needs to start and to close, outcomes, the transitions they take, waiting for approvals, a
session's end and a resume, and checkpoints (ADR 0034, ADR 0037, ADR 0043 decision 9)."""

import datetime as dt
import json
import uuid
from pathlib import Path
from typing import Any

import pytest

from baton_server.execution.domain.procedures import (
    CheckFact,
    Procedure,
    RequiredApproval,
    ResultFact,
    StepFacts,
    approvals_counted,
    entry_needs,
    exit_needs,
    first_criterion,
    needs_of,
    past_skipped,
)
from baton_server.execution.domain.work import (
    CheckpointCause,
    PinnedProcedure,
    ProgressRun,
    RunInput,
    RunState,
    StepCheckpoint,
    StepState,
)
from baton_server.shared.kernel.errors import TransitionNotAllowed, ValidationFailed
from baton_server.shared.kernel.events import TextField
from packages.server.tests.unit.shared.clock import START

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")
SESSION = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000005e5")
PLAYBOOKS = Path(__file__).resolve().parents[5] / "contracts" / "playbooks"


def procedure(name: str) -> Procedure:
    document: dict[str, Any] = json.loads((PLAYBOOKS / f"{name}.v1.json").read_text())
    return Procedure.of(document["ref"], "ab" * 32, document)


def started(
    name: str, *, inputs: tuple[RunInput, ...] = (), skip: tuple[str, ...] = ()
) -> tuple[Procedure, ProgressRun]:
    found = procedure(name)
    run, _ = ProgressRun.start(
        org_id=ORG,
        run_id=uuid.uuid4(),
        session_id=SESSION,
        owner_member_id=ANA,
        goal=TextField("goal", "Size the market for fee pricing"),
        now=START,
        steps=found.plan(skip=skip),
        playbook=PinnedProcedure(found.ref, found.digest, inputs=inputs),
    )
    return found, run


def note(text: str = "Five sources read") -> TextField:
    return TextField("evidence", text, ANA)


def key(run: ProgressRun, definition_key: str) -> uuid.UUID:
    return next(step.id for step in run.steps if step.definition_key == definition_key)


def close(
    found: Procedure, run: ProgressRun, definition_key: str, outcome: str | None = None, **kwargs: Any
) -> list[Any]:
    step_id = key(run, definition_key)
    definition = found.step(definition_key)
    assert definition is not None
    if run.step(step_id).state is StepState.PENDING:
        run.transition_step(step_id, "start", now=START, session_id=SESSION)
    return run.transition_step(
        step_id, "close", now=START, glyph="✓", text=note(), outcome=outcome, outcomes=definition.outcomes, **kwargs
    )


QUESTION = RunInput("question", "long_text", text=TextField("input", "How do customers react to fees?"))


def test_a_version_plans_one_step_per_playbook_step_with_its_definition_in_order() -> None:
    found, run = started("market-research", inputs=(QUESTION,))
    assert [step.definition_key for step in run.steps] == [
        "frame", "plan-sources", "collect", "screen", "extract", "fact-check", "synthesize", "review",
    ]  # fmt: skip
    assert [step.number for step in run.steps] == list(range(1, 9))
    frame, plan_sources, extract = run.steps[0], run.steps[1], run.steps[4]
    assert frame.performer is not None
    assert frame.performer.role == "requester"
    assert plan_sources.performer is not None
    assert plan_sources.performer.capability == "research"
    assert (plan_sources.optional, frame.optional) == (True, False)
    assert (extract.instance, frame.instance) == (1, None)
    assert plan_sources.depends_on == (1,)
    assert run.playbook_ref == found.ref
    assert run.playbook_digest == found.digest


def test_two_runs_of_a_version_plan_the_same_steps() -> None:
    def shape(run: ProgressRun) -> list[tuple[Any, ...]]:
        return [
            (s.number, s.name, s.kind_of_work, s.depends_on, s.definition_key, s.performer, s.optional)
            for s in run.steps
        ]

    assert shape(started("code-change")[1]) == shape(started("code-change")[1])


def test_only_an_optional_step_is_skipped_at_the_start() -> None:
    found = procedure("market-research")
    with pytest.raises(ValidationFailed) as refused:
        found.plan(skip=("plan-sources", "collect"))
    assert refused.value.extensions["errors"] == [{"pointer": "/skip/1", "message": "collect"}]


def test_a_step_needs_the_steps_its_entry_criteria_name_closed_and_its_inputs() -> None:
    found, run = started("market-research")
    frame = found.step("frame")
    assert frame is not None
    assert [need.body() for need in entry_needs(run, frame, StepFacts())] == [
        {"type": "input_present", "detail": "input question"},
    ]
    plan_sources = found.step("plan-sources")
    assert plan_sources is not None
    assert [need.body() for need in entry_needs(run, plan_sources, StepFacts())] == [
        {"type": "step_closed", "detail": "step 1. Frame the question closed"}
    ]
    assert first_criterion(plan_sources, entry_needs(run, plan_sources, StepFacts()), entry=True) == {
        "type": "step_closed",
        "step": "frame",
    }


def test_a_step_closed_with_another_outcome_does_not_meet_an_outcome_criterion() -> None:
    found, run = started("code-change")
    for definition_key in ("plan", "implement"):
        close(found, run, definition_key)
    close(found, run, "tests-and-ci", "failed")
    review = found.step("code-review")
    assert review is not None
    assert [need.type for need in entry_needs(run, review, StepFacts())] == ["step_closed"]


def test_results_present_counts_the_named_steps_live_results_only() -> None:
    found, run = started("market-research")
    fact_check = found.step("fact-check")
    assert fact_check is not None
    finding = ResultFact(uuid.uuid4(), "finding", "recorded")
    superseded = ResultFact(uuid.uuid4(), "finding", "superseded")
    without = StepFacts(earlier=(("extract", (superseded,)),))
    assert [need.type for need in entry_needs(run, fact_check, without)] == ["step_closed", "results_present"]
    with_one = StepFacts(earlier=(("extract", (finding,)),))
    assert [need.type for need in entry_needs(run, fact_check, with_one)] == ["step_closed"]


def test_a_required_check_counts_only_when_it_passed_independently_on_the_kind_it_names() -> None:
    found, run = started("market-research")
    fact_check = found.step("fact-check")
    assert fact_check is not None
    finding, report = ResultFact(uuid.uuid4(), "finding", "recorded"), ResultFact(uuid.uuid4(), "report", "recorded")

    def needs(*checks: CheckFact) -> list[str]:
        facts = StepFacts(results=(finding, report), checks=checks)
        return [need.detail for need in exit_needs(run, fact_check, facts, attested=True)]

    missing = ["1 passed fact_check check on finding by someone independent"]
    assert needs(CheckFact(uuid.uuid4(), "fact_check", finding.id, passed=True, independent=False)) == missing
    assert needs(CheckFact(uuid.uuid4(), "fact_check", report.id, passed=True, independent=True)) == missing
    assert needs(CheckFact(uuid.uuid4(), "fact_check", finding.id, passed=False, independent=True)) == missing
    assert needs(CheckFact(uuid.uuid4(), "fact_check", finding.id, passed=True, independent=True)) == []


def test_closing_needs_the_required_results_approvals_and_the_criteria_a_person_states() -> None:
    found, run = started("document-analysis")
    intake = found.step("intake")
    assert intake is not None
    assert [need.body() for need in exit_needs(run, intake, StepFacts(), attested=True)] == [
        {"type": "result", "detail": "1 document_version result"}
    ]
    plan = found.step("extraction-plan")
    assert plan is not None
    assert [need.type for need in exit_needs(run, plan, StepFacts(), attested=False)] == ["criterion"]
    assert exit_needs(run, plan, StepFacts(), attested=True) == []
    frame = procedure("market-research").step("frame")
    assert frame is not None
    assert [need.body() for need in exit_needs(run, frame, StepFacts(), attested=True)] == [
        {"type": "approval", "detail": "1 approval by maintainer"}
    ]
    assert exit_needs(run, frame, StepFacts(approvals=(("maintainer", 1),)), attested=True) == []


def test_an_approval_meets_one_role_the_most_exclusive_its_member_holds() -> None:
    """D859: the run's owner, who maintains the project, meets the requester; the other maintainer the maintainer's;
    the contributor's approval stays open until a third member gives it, whatever order they approved in."""
    owner, lead, writer = (uuid.UUID(int=n) for n in (3, 1, 2))
    required = (RequiredApproval(1, "contributor"), RequiredApproval(1, "maintainer"), RequiredApproval(1, "requester"))
    held: dict[uuid.UUID, frozenset[str]] = {
        owner: frozenset({"requester", "maintainer", "contributor"}),
        lead: frozenset({"maintainer", "contributor"}),
    }
    assert approvals_counted(required, {owner: held[owner]}) == (
        ("contributor", 0),
        ("maintainer", 0),
        ("requester", 1),
    )
    assert approvals_counted(required, held) == (("contributor", 0), ("maintainer", 1), ("requester", 1))
    held[writer] = frozenset({"contributor"})
    assert approvals_counted(required, held) == (("contributor", 1), ("maintainer", 1), ("requester", 1))
    two_leads = {lead: held[lead], owner: frozenset({"maintainer", "contributor"})}  # the second one meets the other
    assert approvals_counted(required[:2], two_leads) == (("contributor", 1), ("maintainer", 1))
    a_lead = {owner: frozenset({"lead", "maintainer"})}  # a team lead maintains its projects, and leads first
    assert approvals_counted((RequiredApproval(1, "maintainer"), RequiredApproval(1, "lead")), a_lead) == (
        ("maintainer", 0),
        ("lead", 1),
    )


def test_a_step_cannot_close_while_its_session_holds_claims_of_the_kinds_it_names() -> None:
    found, run = started("code-change")
    merge = found.step("merge-and-release")
    assert merge is not None
    merged = (ResultFact(uuid.uuid4(), "pull_request", "recorded"),)
    held = StepFacts(results=merged, open_claim_kinds=frozenset({"path", "named"}))
    assert [need.body() for need in exit_needs(run, merge, held, attested=True)] == [
        {"type": "no_open_claims", "detail": "no open path claims"}
    ]
    released = StepFacts(results=merged, open_claim_kinds=frozenset({"named"}))
    assert exit_needs(run, merge, released, attested=True) == []


def test_needs_read_entry_criteria_before_a_step_starts_and_exit_criteria_while_it_runs() -> None:
    found, run = started("document-analysis")
    intake = found.step("intake")
    assert intake is not None
    step = run.step(key(run, "intake"))
    assert [need.type for need in needs_of(run, step, intake, StepFacts())] == ["input_present"]
    step.state = StepState.RUNNING
    assert [need.type for need in needs_of(run, step, intake, StepFacts())] == ["result"]
    step.state = StepState.DONE
    assert needs_of(run, step, intake, StepFacts()) == []


def test_a_review_step_moves_on_when_approved_and_sends_the_work_back_on_a_rejection() -> None:
    review = procedure("market-research").step("review")
    assert review is not None
    assert (review.forward, review.approved, review.rejected) == ("approved", "approved", "changes_requested")
    assert (review.target("approved"), review.target("changes_requested")) == ("end", "synthesize")
    frame = procedure("market-research").step("frame")
    assert frame is not None
    assert (frame.approved, frame.rejected) == ("done", None)


def test_a_close_names_one_of_the_steps_outcomes_and_records_it_with_its_transition() -> None:
    found, run = started("code-change")
    close(found, run, "plan")
    step_id = key(run, "implement")
    run.transition_step(step_id, "start", now=START, session_id=SESSION)
    with pytest.raises(ValidationFailed) as refused:
        run.transition_step(step_id, "close", now=START, glyph="✓", text=note(), outcome="approved")
    assert refused.value.extensions["errors"][0]["pointer"] == "/outcome"
    (entry,) = run.transition_step(step_id, "close", now=START, glyph="✓", text=note(), transition_to="tests-and-ci")
    assert run.step(step_id).outcome == "done"
    assert (entry.payload["outcome"], entry.payload["transition_to"]) == ("done", "tests-and-ci")
    assert entry.payload["after"]["outcome"] == "done"
    assert entry.payload["after"]["definition_key"] == "implement"


def test_a_step_without_a_playbook_records_no_outcome_unless_it_names_one() -> None:
    run, _ = ProgressRun.start(
        org_id=ORG,
        run_id=uuid.uuid4(),
        session_id=SESSION,
        owner_member_id=ANA,
        goal=TextField("goal", "Write the brief"),
        now=START,
        steps=procedure("single-step").plan(),
    )
    run.steps[0].definition_key = None
    (entry,) = run.transition_step(run.steps[0].id, "close", now=START, glyph="✓", text=note())
    assert run.steps[0].outcome is None
    assert "outcome" not in entry.payload


def test_a_transition_back_reopens_the_closed_step_and_flags_the_steps_that_used_it() -> None:
    found, run = started("market-research", inputs=(QUESTION,))
    for definition_key in ("frame", "plan-sources", "collect", "screen", "extract"):
        close(found, run, definition_key)
    close(found, run, "fact-check", "changes_requested", transition_to="extract")
    events = run.follow("extract")
    extract, fact_check = run.step(key(run, "extract")), run.step(key(run, "fact-check"))
    assert (extract.state, extract.outcome, extract.evidence) == (StepState.PENDING, None, None)
    assert fact_check.needs_recheck is True
    (reopened,) = events
    assert (reopened.subject_id, reopened.payload["from"], reopened.payload["to"]) == (extract.id, "done", "pending")
    assert reopened.payload["flagged_for_recheck"] == [fact_check.id]


def test_following_end_skips_the_steps_never_reached_and_ends_the_run_once_nothing_runs() -> None:
    found, run = started("document-generation")
    run.transition_step(key(run, "outline"), "start", now=START, session_id=SESSION)
    reached = TextField("reason", "Not reached: the run followed its end.")
    assert run.end_by_transition(now=START, waiting_decisions=0, not_reached=reached) == []
    assert run.state is RunState.RUNNING
    close(found, run, "outline")
    assert run.end_by_transition(now=START, waiting_decisions=1, not_reached=reached) == []
    events = run.end_by_transition(now=START, waiting_decisions=0, not_reached=reached)
    assert run.state is RunState.DONE
    assert {step.state for step in run.steps[1:]} == {StepState.SKIPPED}
    assert events[-1].type == "run.ended"
    assert events[-1].payload["forced"] is False


def test_a_step_waits_for_its_approvals_with_its_evidence_and_a_rejection_releases_it() -> None:
    _, run = started("market-research", inputs=(QUESTION,))
    step_id = key(run, "frame")
    run.transition_step(step_id, "start", now=START, session_id=SESSION)
    (held,) = run.hold_for_approvals(step_id, glyph="✓", text=note("The question is framed"), results=())
    step = run.step(step_id)
    assert step.state is StepState.RUNNING
    assert step.awaiting_approvals
    assert held.type == "step.changed"
    assert held.payload["changed"] == ["evidence"]
    run.release_hold(step_id)
    assert not step.awaiting_approvals
    assert step.evidence is None
    with pytest.raises(ValidationFailed):
        run.hold_for_approvals(step_id, glyph="✓", text=None, results=())


def test_a_sessions_end_leaves_its_running_step_unverified_and_a_new_session_resumes_it() -> None:
    _, run = started("code-change")
    step_id = key(run, "plan")
    run.transition_step(step_id, "start", now=START, session_id=SESSION)
    checkpoint = uuid.uuid4()
    later = START + dt.timedelta(minutes=30)
    assert run.unverify_on_session_end(step_id, session_id=uuid.uuid4(), checkpoint_id=checkpoint, now=later) == []
    (stopped,) = run.unverify_on_session_end(step_id, session_id=SESSION, checkpoint_id=checkpoint, now=later)
    step = run.step(step_id)
    assert (step.state, step.active_minutes) == (StepState.UNVERIFIED, 30.0)
    assert stopped.type == "step.unverified"
    assert stopped.payload["checkpoint"] == checkpoint
    new_session = uuid.uuid4()
    (resumed,) = run.resume_step(step_id, session_id=new_session, checkpoint_id=checkpoint, now=later)
    assert (step.state, step.session_id, step.started_at) == (StepState.RUNNING, new_session, later)
    assert resumed.type == "step.resumed"
    assert resumed.payload["session"] == new_session
    with pytest.raises(TransitionNotAllowed):
        run.resume_step(step_id, session_id=new_session, checkpoint_id=checkpoint, now=later)


def test_a_checkpoint_is_of_a_running_step_with_a_note_of_at_most_2000_characters() -> None:
    _, run = started("code-change")
    step = run.step(key(run, "plan"))

    def record(text: str | None = "Read the handler first") -> tuple[StepCheckpoint, Any]:
        return StepCheckpoint.record(
            org_id=ORG,
            checkpoint_id=uuid.uuid4(),
            run=run,
            step=step,
            cause=CheckpointCause.RESUME_NOTE,
            now=START,
            note=TextField("note", text, ANA) if text is not None else None,
            result_ids=[uuid.UUID(int=1), uuid.UUID(int=1)],
            session_id=SESSION,
        )

    with pytest.raises(TransitionNotAllowed):
        record()
    run.transition_step(step.id, "start", now=START, session_id=SESSION)
    checkpoint, entry = record()
    assert checkpoint.result_ids == (uuid.UUID(int=1),)
    assert entry.type == "step.checkpointed"
    assert entry.payload == {
        "cause": "resume_note",
        "results": [uuid.UUID(int=1)],
        "claims": [],
    }
    with pytest.raises(ValidationFailed):
        record("x" * 2001)


def test_a_playbook_run_names_its_version_item_and_unassigned_steps_when_it_starts() -> None:
    found = procedure("market-research")
    item = uuid.uuid4()
    _, events = ProgressRun.start(
        org_id=ORG,
        run_id=uuid.uuid4(),
        session_id=SESSION,
        owner_member_id=ANA,
        goal=TextField("goal", "Size the market"),
        now=START,
        steps=found.plan(),
        playbook=PinnedProcedure(
            found.ref, found.digest, item_id=item, inputs=(QUESTION,), unassigned_steps=("collect",)
        ),
    )
    started_entry = events[0]
    assert started_entry.payload["playbook"] == found.ref
    assert started_entry.payload["item"] == item
    assert started_entry.payload["unassigned_steps"] == ["collect"]
    assert QUESTION.text in started_entry.texts


# -- a transition past a skipped step (ADR 0034 decision 5) -----------------------------------------------------------

SKIPPED_WHY = TextField("reason", "One-page note: no fact check, no print layout")


def skipped(found: Procedure, run: ProgressRun, *keys: str) -> None:
    """The steps skipped at the start, as ``_skip_at_start`` skips them."""
    for definition_key in keys:
        run.transition_step(key(run, definition_key), "skip", now=START, reason=SKIPPED_WHY)


def close_and_follow(found: Procedure, run: ProgressRun, definition_key: str, outcome: str | None = None) -> None:
    """Close the step and follow its outcome's transition, past the steps the run skipped, as ``_follow`` does."""
    close(found, run, definition_key, outcome)
    definition = found.step(definition_key)
    assert definition is not None
    target = definition.target(run.step(key(run, definition_key)).outcome or definition.forward)
    if target is not None:
        run.follow(past_skipped(found, run, target))


def test_a_transition_passes_a_step_the_run_skipped_and_lands_on_the_next_it_takes() -> None:
    found, run = started("data-analysis", skip=("preparation",))
    skipped(found, run, "preparation")
    for definition_key in ("business-understanding", "data-understanding", "validate"):
        close_and_follow(found, run, definition_key)

    assert run.step(key(run, "preparation")).state is StepState.SKIPPED
    assert past_skipped(found, run, "preparation") == "analysis"
    analysis = found.step("analysis")
    assert analysis is not None
    assert entry_needs(run, analysis, StepFacts()) == []


def test_after_a_revision_the_transition_past_a_skipped_fact_check_reopens_the_copyedit() -> None:
    found, run = started("document-generation", skip=("fact-check",))
    skipped(found, run, "fact-check")
    for definition_key, outcome in (
        ("outline", None),
        ("draft", None),
        ("developmental-review", "approved"),
        ("copyedit", None),
        ("proof", None),
        ("approve", "changes_requested"),
        ("revise", None),
        ("developmental-review", "approved"),
    ):
        close_and_follow(found, run, definition_key, outcome)

    states = (run.step(key(run, "fact-check")).state, run.step(key(run, "copyedit")).state)
    assert states == (StepState.SKIPPED, StepState.PENDING)
    approve = found.step("approve")
    assert approve is not None
    assert [need.body() for need in entry_needs(run, approve, StepFacts())] == [
        {"type": "step_closed", "detail": "step 6. Copyedit closed"}
    ]


def brief_step(definition_key: str, to: str, *, optional: bool = True) -> dict[str, Any]:
    """A step of a small playbook of the test's own, done moving on to ``to``."""
    return {
        "key": definition_key,
        "name": definition_key.title(),
        "performer": {"role": "contributor"},
        "optional": optional,
        "checks": [],
        "outcomes": ["done"],
        "transitions": [{"on": "done", "to": to}],
    }


def test_past_skipped_stops_at_end_and_at_a_loop_of_skipped_steps() -> None:
    document = {
        "ref": "org:playbook/brief@1",
        "start": "write",
        "steps": [
            brief_step("write", "check", optional=False),
            brief_step("check", "end"),
            brief_step("a", "b"),
            brief_step("b", "a"),
        ],
    }
    found = Procedure.of(document["ref"], "cd" * 32, document)
    run, _ = ProgressRun.start(
        org_id=ORG,
        run_id=uuid.uuid4(),
        session_id=SESSION,
        owner_member_id=ANA,
        goal=TextField("goal", "Brief the board on the fee change"),
        now=START,
        steps=found.plan(skip=("check", "a", "b")),
        playbook=PinnedProcedure(found.ref, found.digest),
    )
    skipped(found, run, "check", "a", "b")

    assert past_skipped(found, run, "check") == "end"
    assert past_skipped(found, run, "a") in ("a", "b")  # a loop of skipped steps ends where it started over
    assert run.follow("check") == []  # a skipped step is never reopened by a transition
    assert run.step(key(run, "check")).state is StepState.SKIPPED
