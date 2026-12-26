"""Playbook runs through execution's services on in-memory ports and the built-in playbooks: starting a market study
pinned to its version with its steps routed by capability, the evidence gate on start and close, a step that waits
for its approvals and closes on the last one, outcomes that send the work back, checkpoints, a session's end and a
resume, and the facts the inbox reads of a step's approvals (ADR 0034, ADR 0037, ADR 0043)."""

import dataclasses
import datetime as dt
import json
import uuid
from typing import Any

import pytest

from baton_protocol.problems import ProblemType
from baton_server.execution.application.assignments import AssigneeSpec, RoleChange
from baton_server.execution.application.playbooks import PlaybookStart
from baton_server.execution.application.procedures import approvals_given
from baton_server.execution.domain.sessions import EndReason
from baton_server.execution.domain.work import ProgressRun, RunState, StepState
from baton_server.identity.application.api import Agent
from baton_server.inbox.application.api import RoleApprovals
from baton_server.ledger.application.api import EvidenceApproval, EvidenceCheck, EvidenceResult, StepEvidence
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.errors import Conflict, DomainError, Forbidden, ValidationFailed
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import Principal
from packages.server.tests.unit.execution.world import (
    ANA,
    BEN,
    ORG,
    PROJECT,
    World,
    device_principal,
    session_principal,
)
from packages.server.tests.unit.shared.clock import START

QUESTION = "How do small merchants react to a fee on instant payouts?"


def agent(world: World, member: uuid.UUID, label: str, *capabilities: str) -> uuid.UUID:
    found = Agent(
        org_id=ORG,
        id=uuid.uuid4(),
        host_kind="claude-code",
        label=label,
        created_at=START,
        member_id=member,
        capabilities=capabilities,
    )
    world.identity.known_agents[(member, "claude-code", label)] = found
    world.identity.member_agents.setdefault(member, []).append(found.id)
    return found.id


async def session_of(world: World, host: str = "host-1") -> Principal:
    return session_principal((await world.start(host)).session.id)


async def started(world: World, name: str = "market-research", **changes: Any) -> tuple[Principal, ProgressRun]:
    world.identity.names.update({ANA: "Ana", BEN: "Ben"})
    principal = changes.pop("principal", None) or await session_of(world)
    inputs = changes.pop("inputs", {"question": QUESTION} if name == "market-research" else {})
    start = PlaybookStart(namespace="baton", name=name, project_id=PROJECT.project_id, inputs=inputs, **changes)
    return principal, await world.playbooks.start(principal, start)


def step_of(run: ProgressRun, key: str) -> Any:
    return next(step for step in run.steps if step.definition_key == key)


def journal(world: World, kind: str) -> list[dict[str, Any]]:
    return [
        dict(entry.payload)
        for entries in world.journal_store.entries_by_chain.values()
        for entry in entries
        if entry.type == kind
    ]


async def refused(slug: ProblemType, call: Any) -> DomainError:
    with pytest.raises(DomainError) as caught:
        await call
    assert caught.value.slug is slug
    return caught.value


def results(world: World, step_id: uuid.UUID, *kinds: str) -> None:
    world.ledger.evidence[step_id] = StepEvidence(
        results=tuple(EvidenceResult(uuid.uuid4(), kind, "recorded") for kind in kinds)
    )


async def close(world: World, principal: Principal, run: ProgressRun, key: str, **changes: Any) -> Any:
    step = step_of(run, key)
    if step.state is StepState.PENDING:
        await world.runs.transition_step(principal, run.id, step.id, "start")
    _, closed = await world.runs.transition_step(
        principal, run.id, step.id, "close", glyph="✓", text=changes.pop("text", "Checked and written"), **changes
    )
    return closed


async def test_a_market_study_starts_pinned_to_its_version_with_its_steps_routed_by_capability() -> None:
    world = World()
    research = agent(world, ANA, "research", "research")
    principal, run = await started(world)
    assert run.playbook_ref == "baton:playbook/market-research@1"
    assert len(run.steps) == 8
    assert run.kind_of_work == "market-research"
    assert step_of(run, "frame").assignee_member_id == ANA
    assert step_of(run, "collect").assignee_agent_id == research
    assert step_of(run, "synthesize").responsible is None
    (entry,) = journal(world, "run.started")
    assert entry["playbook"] == "baton:playbook/market-research@1"
    assert entry["unassigned_steps"] == ["fact-check", "synthesize"]
    (question,) = run.inputs
    assert question.text is not None
    assert question.text.text == QUESTION
    assert principal.member_id == ANA


async def test_an_agent_without_a_session_token_routes_the_steps_of_the_session_it_names() -> None:
    world = World()
    research = agent(world, ANA, "research", "research")
    chat = agent(world, ANA, "chat")
    session = (await world.start("host-1")).session.id
    caller = dataclasses.replace(device_principal(ANA), agent_id=chat, trust=TrustLevel.MCP_DEVICE)  # as at /mcp
    _, run = await started(world, principal=caller, session_id=session)
    assert run.session_id == session
    assert step_of(run, "frame").assignee_member_id == ANA
    assert step_of(run, "collect").assignee_agent_id == research


async def test_a_step_goes_to_another_contributors_agent_when_the_starter_has_none_with_the_capability() -> None:
    world = World()
    world.projects.members = {ANA, BEN}
    writer = agent(world, BEN, "writer", "writing")
    _, run = await started(world)
    assert step_of(run, "synthesize").assignee_agent_id == writer
    assert "assignment" in {kind for member, kind, _, _ in world.inbox.told if member == BEN}


async def test_a_colleague_given_a_step_by_the_starters_agent_hears_whose_agent_it_was() -> None:
    """An agent may give the steps of its own new run to colleagues without its person (R28.12), so the notice says
    the run owner's agent made the assignment; a person's own start keeps the plain notice."""
    world = World()
    world.projects.members = {ANA, BEN}
    agent(world, BEN, "writer", "writing")
    chat = agent(world, ANA, "chat")
    session = (await world.start("host-1")).session.id
    caller = dataclasses.replace(device_principal(ANA), agent_id=chat, trust=TrustLevel.MCP_DEVICE)
    await started(world, principal=caller, session_id=session)
    own = (await world.start("host-2")).session.id
    await started(world, principal=device_principal(ANA), session_id=own)
    told = [summary for member, kind, _, summary in world.inbox.told if member == BEN and kind == "assignment"]
    assert told == ["baton: Ana's agent gave you a step of Ana's run", "baton: a run step was assigned to you"]


async def test_an_agent_named_for_a_step_needs_its_capability() -> None:
    """AC-217: a step whose playbook names a capability is refused, naming it, to an agent that does not list it."""
    world = World()
    coder = agent(world, ANA, "coder", "code")
    error = await refused(
        ProblemType.CAPABILITY_MISSING, started(world, assignments={"collect": AssigneeSpec(agent_id=coder)})
    )
    assert error.extensions["capability"] == "research"


async def test_a_start_names_the_playbooks_required_inputs_by_their_kinds() -> None:
    world = World()
    with pytest.raises(ValidationFailed) as missing:
        await started(world, inputs={"scope": "Europe", "corpus": "not-a-source"})
    assert {e["pointer"] for e in missing.value.extensions["errors"]} == {"/inputs/question", "/inputs/corpus"}


async def test_a_session_starts_one_live_run() -> None:
    world = World()
    principal, _ = await started(world)
    await refused(ProblemType.TRANSITION_NOT_ALLOWED, started(world, principal=principal))


async def test_a_start_with_a_title_creates_the_item_the_run_serves_from_the_playbooks_item_type() -> None:
    world = World()
    _, run = await started(world, title="EU heat pumps")
    (created,) = world.items.created
    assert created == ("research", "EU heat pumps", PROJECT.project_id, None)
    assert run.item_id == world.items.by_human[world.items.created_ids[0]]
    assert run.goal.text == "EU heat pumps"
    (entry,) = journal(world, "run.started")
    assert entry["item"] == str(run.item_id)


async def test_a_start_in_a_plan_joins_the_plan_and_a_new_item_joins_it_too() -> None:
    world = World()
    plan = world.items.plan("P-ii8hy6i0cnzb")
    _, run = await started(world, plan="P-ii8hy6i0cnzb")
    assert (run.plan_id, run.item_id, world.items.created) == (plan, None, [])
    (entry,) = journal(world, "run.started")
    assert entry["plan"] == str(plan)
    _, titled = await started(
        world, principal=await session_of(world, "host-2"), title="EU heat pumps", plan="P-ii8hy6i0cnzb"
    )
    assert titled.plan_id == plan
    assert world.items.created == [("research", "EU heat pumps", PROJECT.project_id, "P-ii8hy6i0cnzb")]


async def test_a_run_started_in_a_plan_answers_to_the_plans_default_accountable() -> None:
    world = World()
    world.items.plan("P-ii8hy6i0cnzb", default_accountable=BEN)
    _, run = await started(world, plan="P-ii8hy6i0cnzb")
    assert {run.accountable_of(found) for found in run.steps} == {BEN}


async def test_a_start_refuses_a_plan_beside_an_existing_item_and_a_title_without_an_item_type() -> None:
    world = World()
    world.items.plan("P-ii8hy6i0cnzb")
    world.items.add("RS-ihu5cyodam75", PROJECT.project_id)
    for name, changes, pointer in (
        ("market-research", {"item": "RS-ihu5cyodam75", "plan": "P-ii8hy6i0cnzb"}, "/plan"),
        ("single-step", {"title": "Answer the auditor's letter"}, "/title"),
    ):
        with pytest.raises(ValidationFailed) as invalid:
            await started(world, name, **changes)
        assert [error["pointer"] for error in invalid.value.extensions["errors"]] == [pointer]
    assert (world.items.created, journal(world, "run.started")) == ([], [])


async def test_a_step_starts_once_its_entry_criteria_hold() -> None:
    """AC-227 (in part: step stays pending): A step does not start before its entry criteria hold."""
    world = World()
    principal, run = await started(world)
    error = await refused(
        ProblemType.ENTRY_CRITERIA_UNMET,
        world.runs.transition_step(principal, run.id, step_of(run, "plan-sources").id, "start"),
    )
    assert error.extensions["criterion"] == {"type": "step_closed", "step": "frame"}


async def test_a_step_started_while_the_step_it_waits_for_runs_is_refused_naming_it_and_stays_pending() -> None:
    """AC-227 (R49.3, R49.1): the step "plan-sources" requires "frame" closed. Ana's agent starts it while "frame" is
    running: it is refused naming the criterion "frame" closed, and the step stays pending."""
    world = World()
    principal, run = await started(world)
    frame, sources = step_of(run, "frame"), step_of(run, "plan-sources")
    await world.runs.transition_step(principal, run.id, frame.id, "start")

    error = await refused(
        ProblemType.ENTRY_CRITERIA_UNMET, world.runs.transition_step(principal, run.id, sources.id, "start")
    )

    after = await world.runs.run(principal, run.id)
    assert error.extensions["criterion"] == {"type": "step_closed", "step": "frame"}
    assert (after.step(frame.id).state, after.step(sources.id).state) == (StepState.RUNNING, StepState.PENDING)


async def test_an_unverified_close_holds_a_later_step_until_it_is_confirmed() -> None:
    world = World()
    principal, run = await started(world)
    frame, sources = step_of(run, "frame"), step_of(run, "plan-sources")
    await world.runs.transition_step(principal, run.id, frame.id, "start")
    await world.runs.transition_step(principal, run.id, frame.id, "unverify", glyph="⚠", text="Framed, not reviewed")
    error = await refused(
        ProblemType.ENTRY_CRITERIA_UNMET, world.runs.transition_step(principal, run.id, sources.id, "start")
    )
    assert error.extensions["criterion"] == {"type": "step_closed", "step": "frame"}
    assert "unverified" in str(error)
    await world.runs.transition_step(principal, run.id, frame.id, "review_pass")
    _, started_step = await world.runs.transition_step(principal, run.id, sources.id, "start")
    assert started_step.state is StepState.RUNNING


async def test_a_playbook_step_closes_only_once_it_runs() -> None:
    world = World()
    principal, run = await started(world, "single-step")
    work = step_of(run, "work")
    error = await refused(
        ProblemType.TRANSITION_NOT_ALLOWED,
        world.runs.transition_step(principal, run.id, work.id, "close", glyph="✓", text="Done without starting"),
    )
    assert error.extensions["allowed_transitions"] == ["start"]
    assert work.state is StepState.PENDING


async def test_a_step_closes_once_its_required_results_are_recorded() -> None:
    world = World()
    principal, run = await started(
        world, "document-analysis", inputs={"documents": "Q3 contracts", "questions": "Fees?"}
    )
    intake = step_of(run, "intake")
    error = await refused(ProblemType.EXIT_CRITERIA_UNMET, close(world, principal, run, "intake"))
    assert error.extensions["missing"] == ["1 document_version result"]
    results(world, intake.id, "document_version")
    closed = await close(world, principal, run, "intake")
    assert (closed.state, closed.outcome) == (StepState.DONE, "done")
    (transitioned,) = [e for e in journal(world, "step.transitioned") if e.get("outcome")]
    assert transitioned["transition_to"] == "extraction-plan"


async def test_a_step_that_needs_an_approval_waits_for_it_and_closes_on_it() -> None:
    world = World()
    world.projects.maintainers.add(BEN)
    principal, run = await started(world)
    frame = await close(world, principal, run, "frame", text="The question and its scope are written")
    assert frame.state is StepState.RUNNING
    assert frame.awaiting_approvals
    assert world.inbox.opened == [frame.id]
    state = await world.playbooks.approval_state(ORG, frame.id)
    assert state is not None
    assert (state.roles, state.running, state.label) == (
        (RoleApprovals("maintainer", 1),),
        True,
        "1. Frame the question",
    )
    await world.runs.approve_step(
        device_principal(BEN), run.id, frame.id, evidence=(), reason=None, covers_version=None, session_id=None
    )
    approved = (await world.runs.run(principal, run.id)).step(frame.id)
    assert (approved.state, approved.outcome) == (StepState.DONE, "done")
    assert (frame.id, "step_approved") in world.inbox.withdrawn
    later = await world.playbooks.approval_state(ORG, frame.id)
    assert later is not None
    assert not later.running


async def test_a_running_step_is_approved_only_once_it_waits_for_its_approvals() -> None:
    world = World()
    principal, run = await started(world)
    frame = step_of(run, "frame")
    await world.runs.transition_step(principal, run.id, frame.id, "start")
    await refused(
        ProblemType.TRANSITION_NOT_ALLOWED,
        world.runs.approve_step(
            device_principal(BEN), run.id, frame.id, evidence=(), reason=None, covers_version=None, session_id=None
        ),
    )


async def test_a_rejection_sends_a_review_back_and_a_leaving_step_withdraws_its_requests() -> None:
    """AC-277 (in part: assignee sees reason, short reason refused): A rejection sends the run back with its reason."""
    world = World()
    principal, run = await started(world)
    for key in ("frame", "plan-sources", "collect", "screen", "extract", "fact-check", "synthesize"):
        step = step_of(run, key)
        step.state = StepState.DONE
        step.outcome = "done"
    review = step_of(run, "review")
    review.state, review.started_at = StepState.RUNNING, START
    review.evidence = None
    results(world, review.id, "report")
    world.ledger.evidence[review.id] = StepEvidence(results=world.ledger.evidence[review.id].results)
    world.state.runs[run.id] = run
    with pytest.raises(Conflict) as unchecked:
        await world.runs.transition_step(principal, run.id, review.id, "close", glyph="✓", text="Reads well")
    assert unchecked.value.extensions["missing"][0].startswith("1 passed peer_review check")
    _, back = await world.runs.transition_step(
        principal,
        run.id,
        review.id,
        "close",
        glyph="✗",
        text="The synthesis misses Europe",
        outcome="changes_requested",
    )
    assert (back.state, back.outcome) == (StepState.DONE, "changes_requested")
    assert step_of(run, "synthesize").state is StepState.PENDING
    assert (review.id, "step_left_running") in world.inbox.withdrawn


async def test_an_answered_rejection_closes_the_step_with_its_rejection_outcome() -> None:
    world = World()
    principal, run = await started(world)
    for key in ("frame", "plan-sources", "collect", "screen", "extract", "fact-check", "synthesize"):
        step = step_of(run, key)
        step.state, step.outcome = StepState.DONE, "done"
    review = step_of(run, "review")
    run.transition_step(review.id, "start", now=START, session_id=principal.session_id)
    run.hold_for_approvals(review.id, glyph="✓", text=None, results=(uuid.uuid4(),))
    world.state.runs[run.id] = run
    approver = Attribution(ORG, TrustLevel.CONSOLE, member_id=ANA)
    await world.runs.on_step_approval_answered(ORG, run.id, review.id, approved=False, approver=approver)
    assert (review.state, review.outcome) == (StepState.DONE, "changes_requested")
    assert step_of(run, "synthesize").state is StepState.PENDING


async def test_the_last_step_ends_the_run_skipping_the_steps_it_never_reached() -> None:
    world = World()
    principal, run = await started(world, "single-step")
    closed = await close(world, principal, run, "work")
    assert closed.state is StepState.DONE
    assert (await world.runs.run(principal, run.id)).state is RunState.DONE


async def test_a_running_step_records_a_checkpoint_with_its_results_and_claims() -> None:
    world = World()
    principal, run = await started(world)
    frame = step_of(run, "frame")
    await refused(
        ProblemType.TRANSITION_NOT_ALLOWED,
        world.playbooks.post_checkpoint(principal, run.id, frame.id, note="Read the brief first"),
    )
    await world.runs.transition_step(principal, run.id, frame.id, "start")
    results(world, frame.id, "report")
    claim = uuid.uuid4()
    assert principal.session_id is not None
    world.coordination.claims[principal.session_id] = [(claim, "doc_part")]
    checkpoint = await world.playbooks.post_checkpoint(principal, run.id, frame.id, note="Read the brief first")
    assert checkpoint.claim_ids == (claim,)
    assert len(checkpoint.result_ids) == 1
    assert checkpoint.note is not None
    assert checkpoint.note.text == "Read the brief first"
    (entry,) = journal(world, "step.checkpointed")
    assert entry["cause"] == "resume_note"
    assert entry["claims"] == [str(claim)]
    page = await world.playbooks.checkpoints(principal, run.id, frame.id, PageRequest.of(10, None))
    assert [found.id for found in page.items] == [checkpoint.id]
    with pytest.raises(Forbidden):
        await world.playbooks.post_checkpoint(device_principal(BEN), run.id, frame.id, note="Not my step")


async def test_a_sessions_end_leaves_its_step_unverified_and_the_assignee_resumes_it_in_a_new_session() -> None:
    world = World()
    principal, run = await started(world, "code-change", assignments={"plan": AssigneeSpec(member_id=ANA)})
    plan = step_of(run, "plan")
    await world.runs.transition_step(principal, run.id, plan.id, "start")
    session_id = principal.session_id
    assert session_id is not None
    claim = uuid.uuid4()
    world.coordination.claims[session_id] = [(claim, "doc_part")]  # the end releases it
    ended = world.state.sessions[session_id]
    await world.sessions.end_session(ended, reason=EndReason.HOST_END, attribution=principal.attribution())
    stopped = (await world.runs.run(device_principal(), run.id)).step(plan.id)
    assert stopped.state is StepState.UNVERIFIED
    (checkpoint,) = world.state.checkpoints
    assert checkpoint.cause.value == "session_ended"
    assert (checkpoint.session_id, checkpoint.claim_ids) == (session_id, (claim,))
    assert journal(world, "step.unverified")[0]["checkpoint"] == str(checkpoint.id)
    fresh = await session_of(world, "host-2")
    await world.runs.carry_run(fresh, run.id, fresh.session_id or session_id)
    assert fresh.session_id is not None
    with pytest.raises(Forbidden):
        await world.playbooks.resume(device_principal(BEN), run.id, plan.id, session_id=fresh.session_id)
    _, resumed = await world.playbooks.resume(fresh, run.id, plan.id, session_id=fresh.session_id)
    assert (resumed.state, resumed.session_id) == (StepState.RUNNING, fresh.session_id)
    assert journal(world, "step.resumed")[0]["checkpoint"] == str(checkpoint.id)


async def test_a_step_without_a_checkpoint_is_not_resumed() -> None:
    world = World()
    principal, run = await started(world, "code-change", assignments={"plan": AssigneeSpec(member_id=ANA)})
    plan = step_of(run, "plan")
    await world.runs.transition_step(principal, run.id, plan.id, "start")
    await world.runs.transition_step(principal, run.id, plan.id, "unverify", glyph="⚠", text="Not checked yet")
    assert principal.session_id is not None
    await refused(
        ProblemType.TRANSITION_NOT_ALLOWED,
        world.playbooks.resume(principal, run.id, plan.id, session_id=principal.session_id),
    )


async def test_a_step_that_is_not_a_playbooks_has_no_approval_facts() -> None:
    world = World()
    principal, run = await started(world, "code-change")
    assert await world.playbooks.approval_state(ORG, step_of(run, "plan").id) is None
    assert await world.playbooks.approval_state(ORG, uuid.uuid4()) is None
    assert principal.member_id == ANA


async def test_a_plans_steps_are_read_as_of_the_moment_asked() -> None:
    world = World()
    moment: Any = object()
    await world.api.plan_steps(device_principal(), uuid.uuid4(), moment=moment)
    assert world.state.plan_moments == [moment]


async def test_a_host_confirmed_step_assignment_counts_only_from_the_persons_own_chat() -> None:
    world = World()
    principal, run = await started(world, "code-change")
    await refused(
        ProblemType.SESSION_NOT_ELIGIBLE,
        world.runs.assign_step(
            principal,
            run.id,
            step_of(run, "plan").id,
            RoleChange(responsible=AssigneeSpec(member_id=BEN)),
            base_version=None,
            confirmed_tool=True,
            session_is_own_chat=False,
        ),
    )


async def test_a_run_reads_its_playbook_once_per_version() -> None:
    world = World()
    principal, run = await started(world)
    frame = step_of(run, "frame").id
    await world.runs.transition_step(principal, run.id, frame, "start")
    for _ in range(3):
        await world.runs.transition_step(principal, run.id, frame, "block")
        await world.runs.transition_step(principal, run.id, frame, "unblock")
    assert world.playbooks_registry.reads == ["baton:playbook/market-research@1"]


def test_approvals_count_by_member_since_the_step_started_and_after_the_newest_rejection() -> None:
    def given(*approvals: tuple[str, uuid.UUID | None, int]) -> frozenset[uuid.UUID]:
        found = tuple(
            EvidenceApproval(uuid.uuid4(), verdict, member, START + dt.timedelta(minutes=minute))
            for verdict, member, minute in approvals
        )
        return approvals_given(found, START + dt.timedelta(minutes=10))

    assert given(("approved", BEN, 30), ("approved", BEN, 20), ("approved", ANA, 15)) == {BEN, ANA}
    assert given(("approved", BEN, 30), ("rejected", ANA, 20), ("approved", ANA, 15)) == {BEN}
    assert given(("approved", BEN, 30), ("approved", ANA, 5)) == {BEN}
    assert given(("approved", None, 30), ("approved", ANA, 15)) == {ANA}  # no member gave it: it holds no role


# -- the item template's requirements, one instance per part, an approval nobody can give ------------------------------

RESEARCH_ITEM = "RS-ihu5cyodam50"
REPORT_BY_CHAPTER: dict[str, Any] = {
    "ref": "baton:playbook/report-by-chapter@1",
    "name": "report-by-chapter",
    "title": "A report written chapter by chapter",
    "start": "outline",
    "steps": [
        {
            "key": "outline",
            "name": "Outline the report",
            "performer": {"role": "contributor"},
            "checks": [],
            "transitions": [{"on": "done", "to": "chapters"}],
        },
        {
            "key": "chapters",
            "name": "Write a chapter",
            "performer": {"role": "contributor"},
            "instances": "many",
            "checks": [],
            "entry_criteria": [{"type": "step_closed", "step": "outline"}],
            "transitions": [{"on": "done", "to": "end"}],
        },
    ],
}


async def by_chapter(world: World, *parts: str) -> tuple[Principal, ProgressRun]:
    world.playbooks_registry.documents[REPORT_BY_CHAPTER["ref"]] = REPORT_BY_CHAPTER
    principal, run = await started(world, "report-by-chapter")
    await close(world, principal, run, "outline", text="Three chapters agreed")
    first = step_of(run, "chapters")
    await world.runs.transition_step(principal, run.id, first.id, "start", parts=parts)
    return principal, await world.runs.run(principal, run.id)


async def test_a_run_of_an_item_holds_its_step_to_the_item_templates_requirements() -> None:
    world = World()
    world.items.add(RESEARCH_ITEM, PROJECT.project_id, template="baton:item-type/research@1")
    principal, run = await started(world, "single-step", item=RESEARCH_ITEM)
    work = step_of(run, "work")
    finding = EvidenceResult(uuid.uuid4(), "finding", "recorded")
    world.ledger.evidence[work.id] = StepEvidence(results=(finding,))
    error = await refused(ProblemType.EXIT_CRITERIA_UNMET, close(world, principal, run, "work"))
    assert error.extensions["missing"] == ["1 passed fact_check check on finding by someone independent"]
    checked = EvidenceCheck(uuid.uuid4(), "fact_check", finding.id, passed=True, independent=True)
    world.ledger.evidence[work.id] = StepEvidence(results=(finding,), checks=(checked,))
    assert (await close(world, principal, run, "work")).state is StepState.DONE
    assert (await world.runs.run(principal, run.id)).state is RunState.DONE


DELIVERABLE_ITEM = "DL-ihu5cyodam51"
CARL = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000ca71")


async def deliverable_review(world: World) -> tuple[Principal, ProgressRun, Any]:
    """A data analysis Ana started for a deliverable, done but its last step, which waits for its approvals: its
    playbook asks the requester, the deliverable's template a maintainer (D848)."""
    world.items.add(DELIVERABLE_ITEM, PROJECT.project_id, template="baton:item-type/deliverable@1")
    inputs = {"question": QUESTION, "success_criterion": "Churn of merchants who pay the fee, by size"}
    principal, run = await started(world, "data-analysis", item=DELIVERABLE_ITEM, inputs=inputs)
    for step in run.steps[:-1]:
        step.state, step.outcome = StepState.DONE, "done"
    approve = await close(world, principal, run, "approve", text="The report is final")
    assert approve.awaiting_approvals
    return principal, run, approve


async def approved_by(world: World, run: ProgressRun, step: Any, member: uuid.UUID) -> tuple[int, ...]:
    """``member`` approves the step through ``approveStep``; answers how many approvals each role still misses."""
    await world.runs.approve_step(
        device_principal(member), run.id, step.id, evidence=(), reason=None, covers_version=None, session_id=None
    )
    state = await world.playbooks.approval_state(ORG, step.id)
    assert state is not None
    return tuple(need.missing for need in state.roles)


async def test_a_step_whose_playbook_and_item_template_name_two_roles_closes_on_an_approval_by_each() -> None:
    """Each role is a need of its own (D848). Carl, a contributor, holds neither role, so his approval is refused
    before the ledger records it, naming what the step still needs (D858)."""
    world = World()
    world.projects.maintainers.add(BEN)
    principal, run, approve = await deliverable_review(world)
    needs = (await world.playbooks.step_details(principal, run, [approve]))[approve.id].needs or ()
    assert [need for need in needs if need["type"] == "approval"] == [
        {"type": "approval", "detail": "1 approval by requester"},
        {"type": "approval", "detail": "1 approval by maintainer"},
    ]

    error = await refused(ProblemType.FORBIDDEN, approved_by(world, run, approve, CARL))
    assert isinstance(error, Forbidden)
    assert error.extensions["missing"] == ["1 approval by requester", "1 approval by maintainer"]
    assert world.ledger.approvals == []
    assert await approved_by(world, run, approve, BEN) == (1, 0)
    assert (await world.runs.run(principal, run.id)).step(approve.id).awaiting_approvals
    assert await approved_by(world, run, approve, ANA) == (0, 0)
    closed = (await world.runs.run(principal, run.id)).step(approve.id)
    assert (closed.state, closed.outcome) == (StepState.DONE, "approved")


async def test_an_owner_who_maintains_the_project_meets_one_role_so_a_second_person_approves() -> None:
    """An approval meets one role only (D859). Ana started the run and maintains the project: her approval counts
    toward the requester, so the step still waits for a maintainer's. A second approval of hers would count for
    nothing and is refused (D861); Ben's closes the step."""
    world = World()
    world.projects.maintainers.update({ANA, BEN})
    principal, run, approve = await deliverable_review(world)

    assert await approved_by(world, run, approve, ANA) == (0, 1)
    assert (await world.runs.run(principal, run.id)).step(approve.id).awaiting_approvals
    waiting = await world.playbooks.approval_state(ORG, approve.id)
    assert waiting is not None
    assert waiting.given_by == {ANA}  # the inbox no longer counts her among who may give the maintainer's
    again = await refused(ProblemType.FORBIDDEN, approved_by(world, run, approve, ANA))
    assert again.extensions["missing"] == ["1 approval by maintainer"]
    assert len(world.ledger.approvals) == 1
    assert await approved_by(world, run, approve, BEN) == (0, 0)
    closed = (await world.runs.run(principal, run.id)).step(approve.id)
    assert (closed.state, closed.outcome) == (StepState.DONE, "approved")


async def test_a_step_started_with_parts_runs_one_instance_per_part_and_the_run_ends_after_the_last() -> None:
    world = World()
    principal, run = await by_chapter(world, "Market size", "Pricing")
    first, second = (step for step in run.steps if step.definition_key == "chapters")
    assert first.part is not None
    assert (first.instance, first.state, first.part.text) == (1, StepState.RUNNING, "Market size")
    assert (second.number, second.instance, second.state) == (3, 2, StepState.PENDING)
    assert second.part is not None
    assert second.part.text == "Pricing"
    assert second.assignee_member_id == first.assignee_member_id == ANA
    (added,) = [entry for entry in journal(world, "step.added") if entry.get("part_text")]
    assert (added["number"], added["instance"], added["part_text"]) == (3, 2, str(second.part.text_id))
    await close(world, principal, run, "chapters", text="Market size written")
    run = await world.runs.run(principal, run.id)
    assert (run.state, run.step(second.id).state) == (RunState.RUNNING, StepState.PENDING)
    await world.runs.transition_step(principal, run.id, second.id, "start")
    await world.runs.transition_step(principal, run.id, second.id, "close", glyph="✓", text="Pricing written")
    assert (await world.runs.run(principal, run.id)).state is RunState.DONE


async def test_the_start_that_names_the_parts_journals_the_part_of_the_first_instance() -> None:
    """``step.transitioned`` of that start carries ``part_text``, the texts id of the part the first instance works
    on, never the text; the ``step.added`` entries name the other instances' parts (D849)."""
    world = World()
    _, run = await by_chapter(world, "Market size", "Pricing")
    first = step_of(run, "chapters")
    assert first.part is not None

    def starts_of(step_id: uuid.UUID) -> list[Any]:
        return [
            entry
            for entries in world.journal_store.entries_by_chain.values()
            for entry in entries
            if entry.type == "step.transitioned"
            and entry.subject_id == str(step_id)
            and entry.payload["to"] == "running"
        ]

    (start,) = starts_of(first.id)
    assert start.payload["part_text"] == str(first.part.text_id)
    assert first.part.text_id in {text_id for _, text_id, _ in start.text_refs}
    assert "Market size" not in json.dumps(dict(start.payload), default=str)
    (outline,) = starts_of(step_of(run, "outline").id)
    assert "part_text" not in outline.payload  # a start that names no parts carries none


async def test_parts_are_named_only_by_the_start_of_a_step_of_instances_many() -> None:
    world = World()
    world.playbooks_registry.documents[REPORT_BY_CHAPTER["ref"]] = REPORT_BY_CHAPTER
    principal, run = await started(world, "report-by-chapter")
    outline = step_of(run, "outline")
    with pytest.raises(ValidationFailed) as one:
        await world.runs.transition_step(principal, run.id, outline.id, "start", parts=("Intro",))
    assert one.value.extensions["errors"] == [{"pointer": "/parts", "message": "a step of instances one"}]
    assert outline.state is StepState.PENDING
    await world.runs.transition_step(principal, run.id, outline.id, "start")
    with pytest.raises(ValidationFailed) as closing:
        await world.runs.transition_step(
            principal, run.id, outline.id, "close", glyph="✓", text="Outline agreed", parts=("Intro",)
        )
    assert closing.value.extensions["errors"] == [{"pointer": "/parts", "message": "start only"}]


async def test_a_step_body_names_the_part_its_instance_works_on() -> None:
    world = World()
    _, run = await by_chapter(world, "Market size", "Pricing")
    bodies = await world.views.steps(ORG, run, run.steps, START)
    assert [body["part"] for body in bodies] == [None, "Market size", "Pricing"]


async def test_an_approval_no_member_can_give_now_says_so_in_the_steps_needs() -> None:
    world = World()
    principal, run = await started(world)
    frame = step_of(run, "frame")
    await world.runs.transition_step(principal, run.id, frame.id, "start")
    world.inbox.approvers[frame.id] = {"maintainer": frozenset({BEN})}
    asked = (await world.playbooks.step_details(principal, run, [frame]))[frame.id]
    assert {"type": "approval", "detail": "1 approval by maintainer"} in (asked.needs or ())
    world.inbox.approvers[frame.id] = {"maintainer": frozenset()}
    nobody = (await world.playbooks.step_details(principal, run, [frame]))[frame.id]
    assert {"type": "approval", "detail": "1 approval by maintainer: no member can give it now"} in (nobody.needs or ())


async def test_a_step_whose_playbook_definition_is_not_found_still_answers_its_last_checkpoint() -> None:
    """R52.8 resumes any step from its last checkpoint, so a step whose definition its pinned version no longer has
    still answers it; it needs what a step outside a playbook needs, an approval a decision asked for among them."""
    world = World()
    principal, run = await started(world)
    frame = step_of(run, "frame")
    await world.runs.transition_step(principal, run.id, frame.id, "start")
    checkpoint = await world.playbooks.post_checkpoint(principal, run.id, frame.id, note="Read the brief first")
    stored = world.state.runs[run.id]
    stored.step(frame.id).definition_key = "retired-step"
    stored.step(frame.id).needs_approval = True

    details = await world.playbooks.step_details(principal, stored, [stored.step(frame.id)])
    (body,) = await world.views.steps(principal.org_id, stored, [stored.step(frame.id)], START, details)

    assert details[frame.id].last_checkpoint == checkpoint
    assert body["needs"] == [{"type": "approval", "detail": "an approval is missing"}]
