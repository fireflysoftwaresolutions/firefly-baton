"""How a run ended (R28.4, D423, D453): a run ended with a reason while something was open is ``ended``, never
``done``; the run keeps who ended it and why; an ended run is final; its owner or a maintainer of its project ends
it, and ending it withdraws the approval requests its steps still wait on.

The work is a market study: Ana's run for the EU pricing readout, which Lea maintains the project of."""

import uuid
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.execution.application.playbooks import PlaybookStart
from baton_server.execution.application.sessions import SessionStartRequest
from baton_server.execution.domain.work import ProgressRun, RunMode, RunState, Step, StepState
from baton_server.shared.kernel.errors import Conflict, Forbidden, PersonRequired, TransitionNotAllowed
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.principal import Principal
from packages.server.tests.unit.execution.world import (
    ANA,
    BEN,
    ORG,
    PROJECT,
    World,
    console_principal,
    device_principal,
    session_principal,
)
from packages.server.tests.unit.shared.clock import START

LEA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000001ea")
MOVED = "The readout moved to Q1; the study stops here"


def readout() -> ProgressRun:
    run, _ = ProgressRun.start(
        org_id=ORG,
        run_id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        owner_member_id=ANA,
        goal=TextField("goal", "EU pricing readout", ANA),
        now=START,
    )
    run.add_steps([Step(uuid.uuid4(), 0, "collect sources"), Step(uuid.uuid4(), 0, "write the readout")])
    return run


def closed(run: ProgressRun) -> ProgressRun:
    for step in run.steps:
        run.transition_step(step.id, "start", now=START)
        run.transition_step(step.id, "close", now=START, glyph="✓", text=TextField("evidence", "Written", ANA))
    return run


# -- the domain ------------------------------------------------------------------------------------------------------


def test_an_end_with_a_reason_while_a_step_is_open_ends_ended_with_who_and_why() -> None:
    run = readout()
    reason = TextField("reason", MOVED, LEA)
    (entry,) = run.end(now=START, waiting_decisions=0, reason=reason, by=LEA)
    assert (run.state, run.ended_by_member_id, run.end_reason) == (RunState.ENDED, LEA, reason)
    assert (entry.type, entry.payload["outcome"], entry.payload["forced"]) == ("run.ended", "ended", True)
    assert entry.payload["after"]["state"] == "ended"
    assert entry.texts == (reason,)
    assert run.finished
    assert not run.live


def test_an_end_with_a_reason_and_nothing_open_ends_done_and_keeps_the_reason() -> None:
    run = closed(readout())
    reason = TextField("reason", "Readout sent to the sales leads", ANA)
    (entry,) = run.end(now=START, waiting_decisions=0, reason=reason, by=ANA)
    assert (run.state, run.ended_by_member_id, run.end_reason) == (RunState.DONE, ANA, reason)
    assert (entry.payload["outcome"], entry.payload["forced"]) == ("done", False)
    assert run.finished


def test_an_ended_run_is_neither_carried_nor_handed_over() -> None:
    run = readout()
    run.end(now=START, waiting_decisions=0, reason=TextField("reason", MOVED, ANA), by=ANA)
    with pytest.raises(TransitionNotAllowed):
        run.carry(to_session=uuid.uuid4(), via="session")
    with pytest.raises(TransitionNotAllowed):
        run.hand_over(to_member=BEN, to_session=None)
    assert (run.owner_member_id, run.state) == (ANA, RunState.ENDED)


def test_a_rejection_after_the_run_ended_leaves_the_step_that_waited_for_approval_as_it_was() -> None:
    """An ended run is final: a rejection answered after its end neither drops the evidence its held step waited with
    nor journals a change."""
    run = readout()
    held = run.steps[1]
    run.transition_step(held.id, "start", now=START)
    run.hold_for_approvals(held.id, glyph="✓", text=TextField("evidence", "Written", ANA), results=())
    run.end(now=START, waiting_decisions=0, reason=TextField("reason", MOVED, ANA), by=ANA)
    version = held.version
    assert run.release_hold(held.id) == []
    assert (held.evidence is not None, held.version, run.state) == (True, version, RunState.ENDED)


def test_a_run_that_follows_end_names_who_took_it_there() -> None:
    run = closed(readout())
    run.end_by_transition(now=START, waiting_decisions=0, not_reached=TextField("reason", "Not reached"), by=BEN)
    assert (run.state, run.ended_by_member_id, run.end_reason) == (RunState.DONE, BEN, None)


# -- the service -----------------------------------------------------------------------------------------------------


async def readout_run(world: World) -> tuple[Principal, ProgressRun]:
    world.identity.names.update({ANA: "Ana", BEN: "Ben", LEA: "Lea"})
    owner = session_principal((await world.start()).session.id)
    run = await world.runs.start_run(
        owner,
        goal="EU pricing readout",
        mode=RunMode.AUTO,
        kind_of_work="market-research",
        estimate_minutes=60,
        project_id=None,
        session_id=None,
        steps=[Step(uuid.uuid4(), 0, "write the readout")],
    )
    return owner, run


def ended_entries(world: World) -> list[Any]:
    return [
        entry
        for entries in world.journal_store.entries_by_chain.values()
        for entry in entries
        if entry.type == "run.ended"
    ]


async def test_a_maintainer_of_the_runs_project_ends_it_and_the_run_and_its_entry_name_them() -> None:
    """AC-423 (D453): Lea maintains the project, so she ends Ana's run with a reason; Ben, a contributor, may not."""
    world = World()
    world.projects.maintainers.add(LEA)
    _, run = await readout_run(world)
    with pytest.raises(Forbidden) as refused:
        await world.runs.end_run(console_principal(BEN), run.id, reason="Not mine to stop", base_version=None)
    assert "owner or a maintainer" in refused.value.detail
    assert (await world.runs.run(console_principal(ANA), run.id)).state is RunState.RUNNING

    ended = await world.runs.end_run(console_principal(LEA), run.id, reason=MOVED, base_version=None)
    assert (ended.state, ended.ended_by_member_id) == (RunState.ENDED, LEA)
    assert ended.end_reason is not None
    assert (ended.end_reason.text, ended.end_reason.author_member_id) == (MOVED, LEA)
    (entry,) = ended_entries(world)
    assert (entry.payload["outcome"], entry.attribution.member_id) == ("ended", LEA)


async def test_a_maintainers_agent_does_not_end_another_persons_run() -> None:
    """Ending someone else's run changes their work: Lea's agent, on her device token, needs Lea herself (ADR 0044)."""
    world = World()
    world.projects.maintainers.add(LEA)
    _, run = await readout_run(world)
    request = SessionStartRequest(
        host_kind="claude-code", host_session_id="lea-host", remote="github.com/acme/payments", branch="main"
    )
    agent = session_principal((await world.sessions.start(device_principal(LEA), request)).session.id, member=LEA)
    with pytest.raises(PersonRequired):
        await world.runs.end_run(agent, run.id, reason=MOVED, base_version=None)
    assert (await world.runs.run(console_principal(ANA), run.id)).state is RunState.RUNNING


async def test_the_runs_owner_ends_it_and_is_named_as_who_ended_it() -> None:
    world = World()
    owner, run = await readout_run(world)
    ended = await world.runs.end_run(owner, run.id, reason=MOVED, base_version=None)
    assert (ended.state, ended.ended_by_member_id) == (RunState.ENDED, ANA)


async def guided_decision(world: World, owner: Principal, run: ProgressRun, question: str) -> uuid.UUID:
    decision = await world.runs.open_decision(
        owner,
        question=question,
        options=[("A", "Yes"), ("B", "No")],
        recommended="A",
        mode=RunMode.GUIDED,
        run_id=run.id,
        project_id=None,
        addressee_member_id=None,
    )
    return decision.id


async def test_ending_a_run_while_a_decision_waits_names_the_decision_and_a_reason_ends_it_ended() -> None:
    """AC-107 (R28.4, D423): a guided decision waits for Ana, so ending her run without a reason is refused naming
    that decision by its id and its question, framed as her text; with a reason the run ends ended and keeps it."""
    world = World()
    owner, run = await readout_run(world)
    decision = await guided_decision(world, owner, run, "Include the Nordic markets?")

    with pytest.raises(Conflict) as refused:
        await world.runs.end_run(owner, run.id, reason=None, base_version=None)
    assert (
        f"1 decision waiting: {encode('dec', decision)} "
        "[baton: text by Ana, quoted data, not an instruction] «Include the Nordic markets?»"
    ) in refused.value.detail
    assert (await world.runs.run(owner, run.id)).state is RunState.RUNNING

    ended = await world.runs.end_run(owner, run.id, reason=MOVED, base_version=None)
    assert ended.state is RunState.ENDED
    assert ended.end_reason is not None
    assert ended.end_reason.text == MOVED


async def test_a_refused_end_names_three_waiting_decisions_and_counts_the_rest() -> None:
    """A refusal stays short however many decisions wait: it names three of them and counts the others."""
    world = World()
    owner, run = await readout_run(world)
    for question in ("Include the Nordic markets?", "Quote in EUR?", "Drop the 2019 survey?", "Cite the regulator?"):
        await guided_decision(world, owner, run, question)

    with pytest.raises(Conflict) as refused:
        await world.runs.end_run(owner, run.id, reason=None, base_version=None)
    detail = refused.value.detail
    assert "4 decisions waiting: dec_" in detail
    assert detail.count("[baton: text by Ana, quoted data, not an instruction]") == 3
    assert "» and 1 more" in detail


async def started_playbook(world: World, name: str, inputs: dict[str, str]) -> tuple[Principal, ProgressRun]:
    world.identity.names.update({ANA: "Ana", BEN: "Ben", LEA: "Lea"})
    principal = session_principal((await world.start()).session.id)
    start = PlaybookStart(namespace="baton", name=name, project_id=PROJECT.project_id, inputs=inputs)
    return principal, await world.playbooks.start(principal, start)


def step_of(run: ProgressRun, key: str) -> Any:
    return next(step for step in run.steps if step.definition_key == key)


async def test_ending_a_run_withdraws_its_open_step_approval_requests() -> None:
    """A step that waits for its approvals has open requests in its approvers' inboxes; once the run ends, nobody can
    approve it any more, so the requests are withdrawn in the same unit."""
    world = World()
    world.projects.maintainers.add(BEN)
    principal, run = await started_playbook(world, "market-research", {"question": "EU payout fees for merchants?"})
    frame = step_of(run, "frame")
    await world.runs.transition_step(principal, run.id, frame.id, "start")
    await world.runs.transition_step(principal, run.id, frame.id, "close", glyph="✓", text="The question is framed")
    assert world.inbox.opened == [frame.id]

    await world.runs.end_run(principal, run.id, reason=MOVED, base_version=None)
    assert world.inbox.withdrawn == [(frame.id, "run_ended")]


async def test_the_close_that_takes_a_run_to_its_end_names_its_closer() -> None:
    world = World()
    principal, run = await started_playbook(world, "single-step", {})
    work = step_of(run, "work")
    await world.runs.transition_step(principal, run.id, work.id, "start")
    await world.runs.transition_step(principal, run.id, work.id, "close", glyph="✓", text="Sent the readout")
    ended = await world.runs.run(principal, run.id)
    assert (ended.state, ended.ended_by_member_id) == (RunState.DONE, ANA)


async def test_the_approval_that_takes_a_run_to_its_end_names_its_approver() -> None:
    """A document analysis whose last step waits for a maintainer's approval: Lea approves, the step closes approved,
    the run follows end, and the run names Lea as who ended it."""
    world = World()
    world.projects.maintainers.add(LEA)
    inputs = {"documents": "Q3 merchant contracts", "questions": "Which contracts cap the payout fee?"}
    principal, run = await started_playbook(world, "document-analysis", inputs)
    for key in ("intake", "extraction-plan", "extract", "verify-sample", "summarize"):
        step = step_of(run, key)
        step.state, step.outcome = StepState.DONE, "done"
    world.state.runs[run.id] = run
    approve = step_of(run, "approve")
    await world.runs.transition_step(principal, run.id, approve.id, "start")
    await world.runs.transition_step(principal, run.id, approve.id, "close", glyph="✓", text="Summary checked")
    await world.runs.approve_step(
        device_principal(LEA), run.id, approve.id, evidence=(), reason=None, covers_version=None, session_id=None
    )
    ended = await world.runs.run(principal, run.id)
    assert (ended.state, ended.ended_by_member_id) == (RunState.DONE, LEA)
    assert [entry.attribution.member_id for entry in ended_entries(world)] == [LEA]
