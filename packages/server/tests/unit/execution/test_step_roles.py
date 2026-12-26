"""A run step's RACI roles (R28.10 to R28.12, R54.2): one responsible (a person, a team, an agent with its person or a
lane), exactly one accountable person, the consulted and the informed, each change journaled with both holders."""

import datetime as dt
import uuid

import pytest

from baton_server.execution.domain.work import ProgressRun, Step, StepState
from baton_server.shared.kernel.assignment import (
    Actor,
    Assignment,
    Candidate,
    Change,
    Channel,
    Holder,
    How,
    Unit,
    UnitKind,
    Via,
    decide,
)
from baton_server.shared.kernel.errors import TransitionNotAllowed
from baton_server.shared.kernel.events import TextField

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
OWNER = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")
BEN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000beef")
BEN_AGENT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000bee1")
RESEARCH = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000d0d0")
SESSION = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000e0e0")
NOW = dt.datetime(2026, 12, 21, 9, 0, tzinfo=dt.UTC)
REASON = "Ben's agent drafts the market section."


def run_with(*steps: Step) -> ProgressRun:
    run, _ = ProgressRun.start(
        org_id=ORG,
        run_id=uuid.uuid4(),
        session_id=SESSION,
        owner_member_id=OWNER,
        goal=TextField("goal", "Market brief for Germany"),
        now=NOW,
        steps=steps,
    )
    return run


def assignment(run: ProgressRun, step: Step, change: Change) -> Assignment:
    unit = Unit(
        UnitKind.STEP,
        How("/runs"),
        responsible=step.responsible,
        accountable=run.accountable_of(step),
        consulted=step.consulted,
        informed=step.informed,
        run_owner=run.owner_member_id,
    )
    return decide(Actor(member_id=OWNER, channel=Channel.PERSON), unit, change)


def test_a_new_step_answers_to_the_runs_owner() -> None:
    run = run_with(Step(uuid.uuid4(), 0, "desk research"))
    assert run.steps[0].accountable_member_id == OWNER


def test_a_step_from_before_the_roles_reads_as_accountable_to_its_runs_owner() -> None:
    run = run_with(Step(uuid.uuid4(), 0, "desk research"))
    run.steps[0].accountable_member_id = None
    assert run.accountable_of(run.steps[0]) == OWNER


def test_an_agent_responsible_keeps_its_person() -> None:
    run = run_with(Step(uuid.uuid4(), 0, "draft"))
    step = run.steps[0]
    change = Change(responsible=Candidate(Holder.agent(BEN_AGENT, person=BEN)))
    events = run.assign_step(step.id, assignment(run, step, change))
    assert (step.assignee_member_id, step.assignee_agent_id, step.assignee_team_id) == (BEN, BEN_AGENT, None)
    assert step.responsible == Holder.agent(BEN_AGENT, person=BEN)
    (assigned,) = events
    assert assigned.type == "step.assigned"
    assert (assigned.payload["to_member"], assigned.payload["to_agent"]) == (str(BEN), str(BEN_AGENT))
    assert assigned.payload["after"]["assignee_agent"] == BEN_AGENT


def test_a_team_responsible_replaces_a_person_and_the_reason_is_kept_apart() -> None:
    run = run_with(Step(uuid.uuid4(), 0, "review", assignee_member_id=BEN))
    step = run.steps[0]
    change = Change(responsible=Candidate(Holder.team(RESEARCH)), reason=REASON)
    reason = TextField("reason", REASON, OWNER)
    (assigned,) = run.assign_step(step.id, assignment(run, step, change), reason=reason)
    assert (step.assignee_member_id, step.assignee_team_id) == (None, RESEARCH)
    assert (assigned.payload["from_member"], assigned.payload["to_team"]) == (str(BEN), str(RESEARCH))
    assert assigned.texts == (reason,)
    assert REASON not in str(assigned.payload)


def test_roles_change_in_their_own_entry_and_move_only_the_steps_version() -> None:
    run = run_with(Step(uuid.uuid4(), 0, "analysis"))
    step = run.steps[0]
    before = (step.version, run.version)
    change = Change(
        accountable=Candidate(Holder.person(BEN)), consulted_add=(Candidate(Holder.team(RESEARCH)),), reason=REASON
    )
    (roles,) = run.assign_step(step.id, assignment(run, step, change))
    assert roles.type == "step.roles_changed"
    assert roles.payload["accountable"] == {"from": str(OWNER), "to": str(BEN)}
    assert roles.payload["consulted_added"] == [{"kind": "team", "id": str(RESEARCH)}]
    assert (step.accountable_member_id, step.consulted) == (BEN, frozenset({Holder.team(RESEARCH)}))
    assert (step.version, run.version) == (before[0] + 1, before[1])


def test_a_change_that_changes_nothing_records_nothing() -> None:
    run = run_with(Step(uuid.uuid4(), 0, "analysis", assignee_member_id=BEN))
    step = run.steps[0]
    version = step.version
    assert run.assign_step(step.id, assignment(run, step, Change(responsible=Candidate(Holder.person(BEN))))) == []
    assert step.version == version


def test_a_closed_step_is_reopened_before_it_changes_hands() -> None:
    run = run_with(Step(uuid.uuid4(), 0, "analysis"))
    step = run.steps[0]
    step.state = StepState.DONE
    with pytest.raises(TransitionNotAllowed):
        run.assign_step(step.id, assignment(run, step, Change(responsible=Candidate(Holder.person(BEN)))))


def test_a_lane_responsible_names_its_agent_and_person() -> None:
    lane = uuid.uuid4()
    run = run_with(Step(uuid.uuid4(), 0, "scout"))
    step = run.steps[0]
    holder = Holder.lane(lane, agent=BEN_AGENT, person=BEN)
    (assigned,) = run.assign_step(step.id, assignment(run, step, Change(responsible=Candidate(holder), via=Via.CREW)))
    assert step.responsible == holder
    assert (assigned.payload["to_lane"], assigned.payload["via"]) == (str(lane), "crew")
