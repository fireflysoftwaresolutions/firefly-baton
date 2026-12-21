"""Execution rules: session timers and leases, lanes, activities, runs and steps with evidence, decisions."""

import datetime as dt
import uuid

import pytest

from baton_server.execution.domain.sessions import (
    EndReason,
    Lane,
    LaneOutcome,
    Liveness,
    Session,
    SessionState,
    SessionTimers,
)
from baton_server.execution.domain.work import (
    Activity,
    ActivityState,
    Decision,
    ProgressRun,
    RunMode,
    RunState,
    Step,
    StepState,
)
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import Conflict, Forbidden, TransitionNotAllowed, ValidationFailed
from baton_server.shared.kernel.events import TextField
from packages.server.tests.unit.shared.clock import START

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")
TIMERS = SessionTimers(
    lease_time=dt.timedelta(minutes=10), idle_after=dt.timedelta(minutes=15), stale_end=dt.timedelta(minutes=60)
)


def session(liveness: Liveness = Liveness.HEARTBEAT) -> Session:
    created, events = Session.start(
        org_id=ORG,
        session_id=uuid.uuid4(),
        agent_id=uuid.uuid4(),
        host_kind="claude-code",
        liveness=liveness,
        trust=TrustLevel.DEVICE_HOOK,
        now=START,
        lease_time=TIMERS.lease_time,
        member_id=ANA,
        branch="main",
    )
    assert events[0].type == "session.started"
    return created


def at(**delta: float) -> dt.datetime:
    return START + dt.timedelta(**delta)


def test_a_heartbeat_pushes_the_lease_and_never_shortens_it() -> None:
    live = session()
    live.heartbeat(now=at(minutes=5), activity=False, lease_time=dt.timedelta(minutes=10))
    assert live.lease_end == at(minutes=15)
    live.heartbeat(now=at(minutes=6), activity=False, lease_time=dt.timedelta(minutes=2))
    assert live.lease_end == at(minutes=15)


def test_a_session_goes_idle_then_stale_then_ends() -> None:
    live = session()
    live.heartbeat(now=at(minutes=14), activity=False, lease_time=TIMERS.lease_time)
    assert live.tick(now=at(minutes=14, seconds=30), timers=TIMERS) == []
    (idle,) = live.tick(now=at(minutes=15), timers=TIMERS)
    assert idle.payload == {"from": "active", "to": "idle", "reason": "timeout"}
    (stale,) = live.tick(now=at(minutes=15, seconds=30), timers=TIMERS)
    assert stale.payload["to"] == "stale"
    assert not live.stale_timeout_reached(now=at(minutes=75), timers=TIMERS)
    assert live.stale_timeout_reached(now=at(minutes=75, seconds=30), timers=TIMERS)


def test_only_activity_wakes_an_idle_session() -> None:
    live = session()
    live.heartbeat(now=at(minutes=14, seconds=50), activity=False, lease_time=TIMERS.lease_time)
    live.tick(now=at(minutes=15), timers=TIMERS)
    assert live.state is SessionState.IDLE
    assert live.heartbeat(now=at(minutes=15, seconds=10), activity=False, lease_time=TIMERS.lease_time) == []
    assert live.state is SessionState.IDLE
    (woke,) = live.heartbeat(now=at(minutes=16), activity=True, lease_time=TIMERS.lease_time)
    assert woke.payload == {"from": "idle", "to": "active", "reason": "activity"}


def test_a_connector_session_goes_stale_after_the_lease_time_without_calls() -> None:
    live = session(Liveness.CALLS)
    assert live.tick(now=at(minutes=9), timers=TIMERS) == []
    (stale,) = live.tick(now=at(minutes=10), timers=TIMERS)
    assert stale.payload["to"] == "stale"


def test_ending_caps_the_lease_and_is_final() -> None:
    live = session()
    live.end(now=at(minutes=2), reason=EndReason.HOST_END)
    assert live.lease_end == at(minutes=2)
    assert live.state is SessionState.ENDED
    with pytest.raises(TransitionNotAllowed):
        live.heartbeat(now=at(minutes=3), activity=True, lease_time=TIMERS.lease_time)
    assert live.end(now=at(minutes=4), reason=EndReason.CLI) == []


def test_a_branch_change_is_a_fact() -> None:
    live = session()
    (changed,) = live.change_branch("feat/refunds")
    assert changed.payload == {"from": "main", "to": "feat/refunds"}
    assert live.change_branch("feat/refunds") == []


def test_a_lane_ends_once() -> None:
    lane, started = Lane.start(
        org_id=ORG, lane_id=uuid.uuid4(), session_id=uuid.uuid4(), label="  reviewer ", now=START
    )
    assert lane.label == "reviewer"
    assert started.type == "lane.started"
    assert lane.end(now=at(minutes=1), outcome=LaneOutcome.DONE).payload["outcome"] == "done"
    with pytest.raises(TransitionNotAllowed):
        lane.end(now=at(minutes=2), outcome=LaneOutcome.LOST)


def test_an_activity_counts_its_running_time_only() -> None:
    activity, _ = Activity.start(
        org_id=ORG, activity_id=uuid.uuid4(), session_id=uuid.uuid4(), item_id=uuid.uuid4(), title="refunds", now=START
    )
    activity.transition("pause", at(minutes=10))
    activity.transition("resume", at(minutes=30))
    ended = activity.transition("succeed", at(minutes=35))
    assert activity.state is ActivityState.SUCCEEDED
    assert ended.payload["active_ms"] == 15 * 60 * 1000
    assert ended.payload["outcome"] == "succeeded"
    with pytest.raises(TransitionNotAllowed) as refused:
        activity.transition("resume", at(minutes=36))
    assert refused.value.allowed == ()


def run_with_steps() -> ProgressRun:
    run, _ = ProgressRun.start(
        org_id=ORG, run_id=uuid.uuid4(), session_id=uuid.uuid4(), owner_member_id=ANA, goal="ship refunds", now=START
    )
    run.add_steps(
        [
            Step(uuid.uuid4(), 0, "design"),
            Step(uuid.uuid4(), 0, "api", depends_on=(1,)),
            Step(uuid.uuid4(), 0, "docs", depends_on=(2,)),
        ]
    )
    return run


def evidence(text: str = "12 tests pass") -> TextField:
    return TextField("evidence", text, ANA)


def test_steps_are_numbered_and_depend_only_on_earlier_steps() -> None:
    run = run_with_steps()
    assert [step.number for step in run.steps] == [1, 2, 3]
    with pytest.raises(ValidationFailed):
        run.add_steps([Step(uuid.uuid4(), 0, "later", depends_on=(9,))])


def test_a_step_closes_only_with_evidence_and_after_its_dependencies() -> None:
    run = run_with_steps()
    design, api, _ = run.steps
    with pytest.raises(Conflict):
        run.transition_step(api.id, "start", now=START)
    run.transition_step(design.id, "start", now=START)
    with pytest.raises(ValidationFailed):
        run.transition_step(design.id, "close", now=START, glyph="✓")
    run.transition_step(design.id, "close", now=START, glyph="✓", text=evidence())
    assert design.state is StepState.DONE
    run.transition_step(api.id, "start", now=START)
    assert run.headline() == "1 of 3 steps · now 2. api"


def test_reopening_a_step_flags_its_closed_dependents() -> None:
    run = run_with_steps()
    design, api, docs = run.steps
    for step in (design, api, docs):
        run.transition_step(step.id, "start", now=START)
        run.transition_step(step.id, "close", now=START, glyph="✓", text=evidence())
    events = run.transition_step(design.id, "reopen", now=START, reason=TextField("reason", "the schema changed", ANA))
    assert set(events[0].payload["flagged_for_recheck"]) == {api.id, docs.id}
    assert api.needs_recheck
    assert docs.needs_recheck


def test_skip_and_reopen_need_a_reason() -> None:
    run = run_with_steps()
    with pytest.raises(ValidationFailed) as refused:
        run.transition_step(run.steps[0].id, "skip", now=START)
    assert refused.value.slug == "reason-required"


def test_a_blocked_step_blocks_the_run() -> None:
    run = run_with_steps()
    run.transition_step(run.steps[0].id, "start", now=START)
    events = run.transition_step(run.steps[0].id, "block", now=START)
    assert run.state is RunState.BLOCKED
    assert events[-1].type == "run.state_changed"


def test_a_run_ends_done_only_when_finished_or_with_a_reason() -> None:
    run = run_with_steps()
    with pytest.raises(Conflict):
        run.end(now=START, waiting_decisions=0, reason=None, active_minutes=5)
    (ended,) = run.end(
        now=START, waiting_decisions=1, reason=TextField("reason", "out of scope now", ANA), active_minutes=12.34
    )
    assert ended.payload == {"outcome": "done", "forced": True, "active_minutes_x10": 123, "estimate_minutes": None}


def test_skipped_steps_count_in_neither_number() -> None:
    run = run_with_steps()
    run.transition_step(run.steps[2].id, "skip", now=START, reason=TextField("reason", "not needed", ANA))
    assert run.progress() == (0, 2, 1, [])
    assert run.headline() == "0 of 2 steps · 1 skipped"


def test_an_orphaned_run_can_be_carried_by_another_session() -> None:
    run = run_with_steps()
    assert run.orphan()[0].payload["to"] == "orphaned"
    target = uuid.uuid4()
    events = run.carry(to_session=target, via="session")
    assert run.session_id == target
    assert run.state is RunState.RUNNING
    assert events[0].type == "run.carried"


def options() -> list[tuple[str, str]]:
    return [("A", "Skip the empty lines"), ("B", "Keep them")]


def test_an_auto_decision_takes_the_recommendation_at_once() -> None:
    decision, events = Decision.open(
        org_id=ORG,
        decision_id=uuid.uuid4(),
        question="Empty lines?",
        options=options(),
        recommended="A",
        mode=RunMode.AUTO,
        now=START,
        author_member_id=ANA,
    )
    assert [event.type for event in events] == ["decision.opened", "decision.taken"]
    assert decision.chosen == "A"
    assert decision.automatic
    (changed,) = decision.decide(letter="B", by=ANA, now=START)
    assert changed.payload == {"from": "A", "to": "B"}


def test_a_guided_decision_waits_for_its_person_only() -> None:
    ben = uuid.uuid4()
    decision, events = Decision.open(
        org_id=ORG,
        decision_id=uuid.uuid4(),
        question="Empty lines?",
        options=options(),
        recommended="A",
        mode=RunMode.GUIDED,
        now=START,
        author_member_id=ANA,
        addressee_member_id=ben,
    )
    assert len(events) == 1
    assert decision.waiting
    with pytest.raises(Forbidden):
        decision.decide(letter="A", by=ANA, now=START)
    decision.decide(letter="B", by=ben, now=START)
    assert (decision.chosen, decision.automatic) == ("B", False)


@pytest.mark.parametrize(
    ("letters", "recommended"),
    [(["A"], "A"), (["A", "C"], "A"), (["A", "B", "C", "D", "E"], "A"), (["A", "B"], "C")],
)
def test_decisions_need_two_to_four_lettered_options_and_a_valid_recommendation(
    letters: list[str], recommended: str
) -> None:
    with pytest.raises(ValidationFailed):
        Decision.open(
            org_id=ORG,
            decision_id=uuid.uuid4(),
            question="q",
            options=[(letter, "x") for letter in letters],
            recommended=recommended,
            mode=RunMode.AUTO,
            now=START,
            author_member_id=ANA,
        )
