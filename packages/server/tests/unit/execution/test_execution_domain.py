"""Execution rules: session timers and leases, lanes, activities, runs and steps with evidence, decisions."""

import datetime as dt
import uuid

import pytest

from baton_server.execution.domain.calibration import CalibrationSample, calibrate
from baton_server.execution.domain.sessions import (
    EndReason,
    Lane,
    LaneOutcome,
    Liveness,
    Session,
    SessionEnded,
    SessionState,
    SessionTimers,
    StatusBlock,
)
from baton_server.execution.domain.work import (
    Activity,
    ActivityState,
    CheckpointCause,
    Decision,
    Evidence,
    ProgressRun,
    RunMode,
    RunState,
    Step,
    StepCheckpoint,
    StepState,
)
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import (
    Conflict,
    Forbidden,
    PersonRequired,
    TransitionNotAllowed,
    ValidationFailed,
)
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


def born_offline(buffered_start: dt.datetime) -> Session:
    """A session a replay creates at ``START`` from the start its device buffered at ``buffered_start``."""
    born, _ = Session.start(
        org_id=ORG,
        session_id=uuid.uuid4(),
        agent_id=uuid.uuid4(),
        host_kind="claude-code",
        liveness=Liveness.HEARTBEAT,
        trust=TrustLevel.DEVICE_HOOK,
        now=START,
        lease_time=TIMERS.lease_time,
        member_id=ANA,
        outage_from=buffered_start,
    )
    return born


def test_a_session_born_offline_never_counts_its_outage_from_after_its_own_start() -> None:
    """A device clock ahead of baton's buffers a start later than the session's start in database time, which
    ``sessions_outage_from_ck`` refuses: the outage then counts from the session's start."""
    born = born_offline(at(minutes=3))
    assert born.outage_from == born.started_at


def test_a_session_born_offline_counts_its_outage_from_no_earlier_than_the_buffers_seven_days() -> None:
    """The device's outage buffer keeps 7 days of events (hooks.md): a start buffered 30 days ago, which no buffered
    event can follow, would make every claim granted in the 23 days before a conflict after the outage."""
    assert born_offline(START - dt.timedelta(days=30)).outage_from == START - dt.timedelta(days=7)


def test_a_session_born_offline_keeps_a_buffered_start_inside_the_buffers_seven_days() -> None:
    assert born_offline(START - dt.timedelta(days=2)).outage_from == START - dt.timedelta(days=2)


def test_a_heartbeat_pushes_the_lease_and_never_shortens_it() -> None:
    """AC-472 (in part: no 15-minute hold): A session keeps sending heartbeats while its agent thinks."""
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


def test_ending_raises_one_session_ended_fact_for_other_contexts() -> None:
    live = session()
    live.end(now=at(minutes=2), reason=EndReason.STALE_TIMEOUT)
    live.end(now=at(minutes=3), reason=EndReason.CLI)
    (fact,) = live.clear_events()
    assert isinstance(fact, SessionEnded)
    assert (fact.org_id, fact.session_id, fact.member_id, fact.reason) == (ORG, live.id, ANA, "stale_timeout")


def test_a_connector_sessions_stale_timeout_counts_from_its_latest_connector_claim_lease() -> None:
    live = session(Liveness.CALLS)
    live.tick(now=at(minutes=10), timers=TIMERS)
    assert live.state is SessionState.STALE
    assert live.stale_timeout_reached(now=at(minutes=70), timers=TIMERS)
    held_until = at(minutes=40)
    assert not live.stale_timeout_reached(now=at(minutes=99), timers=TIMERS, connector_lease_end=held_until)
    assert live.stale_timeout_reached(now=at(minutes=100), timers=TIMERS, connector_lease_end=held_until)


def test_a_coding_session_ignores_connector_claim_leases_for_its_stale_timeout() -> None:
    live = session()
    live.tick(now=at(seconds=90), timers=TIMERS)
    assert live.stale_timeout_reached(now=at(minutes=61, seconds=30), timers=TIMERS, connector_lease_end=at(hours=5))


def test_last_seen_is_the_latest_heartbeat_or_activity() -> None:
    live = session()
    live.heartbeat(now=at(minutes=3), activity=True, lease_time=TIMERS.lease_time)
    live.heartbeat(now=at(minutes=4), activity=False, lease_time=TIMERS.lease_time)
    assert live.last_seen_at == at(minutes=4)


@pytest.mark.parametrize(
    ("text", "done"),
    [
        (
            "**[Firefly> DevKit]** baton · `main` · refunds\n- **Done:** refund rounding fixed\n- **Check:** ✓",
            "refund rounding fixed",
        ),
        ("Done: shipped the export", "shipped the export"),
        ("- Done:   trimmed  ", "trimmed"),
        ("- **Check:** ✓ 12 tests\n- **Next:** review", None),
        ("Not done: nothing", None),
    ],
)
def test_the_done_line_of_a_status_block_is_its_sessions_outcome(text: str, done: str | None) -> None:
    block, _ = StatusBlock.post(
        org_id=ORG,
        status_id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        project_id=None,
        text=TextField("status", text, ANA),
        now=START,
    )
    assert block.done_line() == done


def test_a_sessions_changes_leave_its_version_to_the_repository_that_writes_it() -> None:
    """The session repository writes over the version read and moves it on; a change here would double it."""
    live = session()
    live.change_branch("feat/x")
    live.change_hooks_state("active")
    live.tick(now=at(seconds=90), timers=TIMERS)
    live.end(now=at(minutes=1), reason=EndReason.CLI)
    assert live.version == 1


def test_a_branch_change_is_a_fact() -> None:
    live = session()
    changed, placed = live.change_branch("feat/refunds")
    assert changed.payload == {"from": "main", "to": "feat/refunds"}
    assert (placed.type, placed.payload["part_kind"], placed.payload["part"]) == (
        "session.place_changed",
        "branch",
        "feat/refunds",
    )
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


def test_an_activity_keeps_when_it_last_started_or_resumed() -> None:
    """Started at 9:00, paused at 9:10, resumed at 9:30, done at 9:35: running since 9:00, then since 9:30, through
    the pause and the end."""
    activity, _ = Activity.start(
        org_id=ORG, activity_id=uuid.uuid4(), session_id=uuid.uuid4(), item_id=uuid.uuid4(), title="refunds", now=START
    )
    seen = [activity.running_since]
    for event, minutes in (("pause", 10), ("resume", 30), ("succeed", 35)):
        activity.transition(event, at(minutes=minutes))
        seen.append(activity.running_since)

    assert seen == [START, START, at(minutes=30), at(minutes=30)]


def test_an_activity_runs_at_a_time_only_from_its_last_start_or_resume() -> None:
    """A session event counts to the activity that ran at its time: started at 9:00, paused at 9:10 and resumed at
    9:30, the activity runs at 9:05 no more, since it resumed later, nor at 9:20, in its pause; it runs from 9:30."""
    activity, _ = Activity.start(
        org_id=ORG, activity_id=uuid.uuid4(), session_id=uuid.uuid4(), item_id=uuid.uuid4(), title="refunds", now=START
    )
    activity.transition("pause", at(minutes=10))
    activity.transition("resume", at(minutes=30))

    assert [activity.runs_at(at(minutes=minutes)) for minutes in (5, 20, 30, 31)] == [False, False, True, True]


def test_a_running_activity_records_a_checkpoint_of_its_own() -> None:
    activity, _ = Activity.start(
        org_id=ORG, activity_id=uuid.uuid4(), session_id=uuid.uuid4(), item_id=uuid.uuid4(), title="survey", now=START
    )
    result, claim = uuid.uuid4(), uuid.uuid4()
    checkpoint, entry = StepCheckpoint.of_activity(
        org_id=ORG,
        checkpoint_id=uuid.uuid4(),
        activity=activity,
        cause=CheckpointCause.RESULT,
        now=at(minutes=5),
        result_ids=[result, result],
        claim_ids=[claim],
        session_id=activity.session_id,
    )
    assert (checkpoint.activity_id, checkpoint.run_id, checkpoint.step_id) == (activity.id, None, None)
    assert (entry.type, entry.subject_type, entry.subject_id) == ("step.checkpointed", "activity", activity.id)
    assert entry.payload == {"cause": "result", "results": [result], "claims": [claim]}
    activity.transition("pause", at(minutes=6))
    with pytest.raises(TransitionNotAllowed):
        StepCheckpoint.of_activity(
            org_id=ORG, checkpoint_id=uuid.uuid4(), activity=activity, cause=CheckpointCause.CLAIM, now=at(minutes=7)
        )


def run_with_steps() -> ProgressRun:
    run, _ = ProgressRun.start(
        org_id=ORG,
        run_id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        owner_member_id=ANA,
        goal=TextField("goal", "ship refunds", ANA),
        now=START,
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
    """AC-106: A step closes only with evidence and after its dependencies."""
    run = run_with_steps()
    design, api, _ = run.steps
    with pytest.raises(Conflict):
        run.transition_step(api.id, "start", now=START)
    run.transition_step(design.id, "start", now=START)
    with pytest.raises(Conflict) as waiting:  # the api, closed with evidence while the design it depends on runs
        run.transition_step(api.id, "close", now=START, glyph="✓", text=evidence())
    assert waiting.value.detail == "Steps 1 are not closed yet."
    with pytest.raises(ValidationFailed) as bare:
        run.transition_step(design.id, "close", now=START, glyph="✓")
    assert bare.value.extensions["errors"] == [{"pointer": "/glyph", "message": "evidence required"}]
    assert (api.state, api.evidence) == (StepState.PENDING, None)
    run.transition_step(design.id, "close", now=START, glyph="✓", text=evidence())
    assert design.state is StepState.DONE
    run.transition_step(api.id, "start", now=START)
    assert run.headline() == "1 of 3 steps · now 2. api"


def test_a_pending_step_waits_for_its_first_open_dependency_by_number_until_it_closes() -> None:
    """Only a pending step waits, and only for a dependency still open: the api, running while the design it depends
    on is open again, waits for nothing, and once the api closes the release waits for the docs alone."""
    run = run_with_steps()
    run.add_steps([Step(uuid.uuid4(), 0, "release", depends_on=(3, 2))])
    design, api, docs, release = run.steps
    before = [run.waits_for(step) for step in run.steps]
    run.transition_step(design.id, "start", now=START)
    run.transition_step(design.id, "close", now=START, glyph="✓", text=evidence())
    run.transition_step(api.id, "start", now=START)
    run.transition_step(design.id, "reopen", now=START, reason=TextField("reason", "the schema changed", ANA))
    reopened = [run.waits_for(step) for step in (api, docs, release)]
    for step in (design, api):
        run.transition_step(step.id, "close", now=START, glyph="✓", text=evidence())

    assert before == [None, (1, "design"), (2, "api"), (2, "api")]
    assert reopened == [None, (2, "api"), (2, "api")]
    assert [run.waits_for(step) for step in (docs, release)] == [None, (3, "docs")]


def test_reopening_a_step_flags_its_closed_dependents() -> None:
    """AC-110: Reopening a step flags its dependents."""
    run = run_with_steps()
    design, api, docs = run.steps
    for step in (design, api, docs):
        run.transition_step(step.id, "start", now=START)
        run.transition_step(step.id, "close", now=START, glyph="✓", text=evidence())
    events = run.transition_step(design.id, "reopen", now=START, reason=TextField("reason", "the schema changed", ANA))
    assert set(events[0].payload["flagged_for_recheck"]) == {api.id, docs.id}
    assert api.needs_recheck
    assert docs.needs_recheck


def test_a_reopened_step_keeps_its_first_close_through_every_later_close() -> None:
    """C-SN-07: the design closed on day 1 is reopened on day 3 and closed on day 4, then reopened and closed again on
    day 5; it closed last on day 5 and first on day 1, the close the accounting counts it in."""
    run = run_with_steps()
    design = run.steps[0]
    run.transition_step(design.id, "start", now=START)
    run.transition_step(design.id, "close", now=at(days=1), glyph="✓", text=evidence())
    for reopened, closed in ((at(days=3), at(days=4)), (at(days=5), at(days=5, hours=2))):
        run.transition_step(design.id, "reopen", now=reopened, reason=TextField("reason", "a source was missing", ANA))
        assert (design.closed_at, design.first_closed_at) == (None, at(days=1))
        run.transition_step(design.id, "close", now=closed, glyph="✓", text=evidence())

    assert (design.closed_at, design.first_closed_at) == (at(days=5, hours=2), at(days=1))


def test_a_step_closed_before_its_first_close_was_kept_keeps_that_close_when_reopened() -> None:
    """A step stored with only ``closed_at`` (closed before the first close was kept) is reopened: that close becomes
    its first close, and a later close does not replace it."""
    run = run_with_steps()
    design = run.steps[0]
    design.state, design.evidence, design.closed_at = StepState.DONE, Evidence("✓", evidence(), ()), at(days=1)
    run.transition_step(design.id, "reopen", now=at(days=3), reason=TextField("reason", "a source was missing", ANA))
    run.transition_step(design.id, "close", now=at(days=4), glyph="✓", text=evidence())

    assert (design.closed_at, design.first_closed_at) == (at(days=4), at(days=1))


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


def test_a_run_ends_done_only_when_finished_and_otherwise_ends_ended_with_a_reason() -> None:
    run = run_with_steps()
    with pytest.raises(Conflict):
        run.end(now=at(minutes=5), waiting_decisions=0, reason=None, by=ANA)
    (ended,) = run.end(
        now=at(minutes=12, seconds=20), waiting_decisions=1, reason=TextField("reason", "out of scope", ANA), by=ANA
    )
    assert ended.payload["outcome"] == "ended"
    assert ended.payload["forced"] is True
    assert ended.payload["active_minutes_x10"] == 123
    assert run.state is RunState.ENDED


def test_a_steps_active_minutes_run_from_its_start_to_its_close_and_the_run_sums_them() -> None:
    run = run_with_steps()
    design, api, docs = run.steps
    run.transition_step(design.id, "start", now=at(minutes=1))
    run.transition_step(design.id, "close", now=at(minutes=31), glyph="✓", text=evidence())
    run.transition_step(api.id, "start", now=at(minutes=40))
    run.transition_step(api.id, "close", now=at(minutes=52, seconds=30), glyph="⚠", text=evidence())
    run.transition_step(docs.id, "skip", now=at(minutes=53), reason=TextField("reason", "not needed", ANA))
    assert (design.active_minutes, api.active_minutes, docs.active_minutes) == (30.0, 12.5, None)
    (ended,) = run.end(now=at(minutes=90), waiting_decisions=0, reason=None, by=ANA)
    assert run.actual_active_minutes == 42.5
    assert ended.payload["active_minutes_x10"] == 425


def test_a_run_whose_steps_never_started_counts_its_wall_time() -> None:
    run, _ = ProgressRun.start(
        org_id=ORG,
        run_id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        owner_member_id=ANA,
        goal=TextField("goal", "ship", ANA),
        now=START,
    )
    run.end(now=at(minutes=20), waiting_decisions=0, reason=None, by=ANA)
    assert run.actual_active_minutes == 20.0


def test_run_and_step_entries_carry_their_verified_state() -> None:
    run, (started,) = ProgressRun.start(
        org_id=ORG,
        run_id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        owner_member_id=ANA,
        goal=TextField("goal", "ship", ANA),
        now=START,
    )
    assert started.payload["after"] == {
        "state": "running",
        "owner": ANA,
        "session": run.session_id,
        "playbook": None,
        "item": None,
        "version": 1,
    }
    (added,) = run.add_steps([Step(uuid.uuid4(), 0, "design", assignee_member_id=ANA)])
    step = run.steps[0]
    assert added.payload["after"] == {
        "run": run.id,
        "number": 1,
        "state": "pending",
        "outcome": None,
        "assignee_member": ANA,
        "assignee_agent": None,
        "definition_key": None,
        "instance": None,
        "version": 1,
    }
    (moved,) = run.transition_step(step.id, "start", now=START)
    assert moved.payload["after"]["state"] == "running"
    assert moved.payload["after"]["version"] == 2


def test_a_steps_changes_move_the_steps_version_and_journal_only_the_step() -> None:
    run = run_with_steps()
    design = run.steps[0]
    session_id = uuid.uuid4()
    entries = [
        *run.add_steps([Step(uuid.uuid4(), 0, "review")]),
        *run.update_step(design.id, estimate_minutes=30),
        *run.transition_step(design.id, "start", now=START, session_id=session_id),
        *run.hold_for_approvals(design.id, glyph="✓", text=evidence(), results=()),
    ]
    design.needs_approval = True
    entries += run.release_hold(design.id)
    entries += run.unverify_on_session_end(design.id, session_id=session_id, checkpoint_id=uuid.uuid4(), now=START)
    entries += run.resume_step(design.id, session_id=session_id, checkpoint_id=uuid.uuid4(), now=START)
    assert [entry.subject_type for entry in entries] == ["step"] * 7
    assert run.version == 1
    assert design.version == 7
    assert entries[-1].payload["after"]["version"] == design.version


def test_a_block_that_blocks_the_run_moves_and_journals_both() -> None:
    run = run_with_steps()
    design = run.steps[0]
    run.transition_step(design.id, "start", now=START)
    blocked, changed = run.transition_step(design.id, "block", now=START)
    assert (blocked.subject_type, blocked.payload["after"]["version"]) == ("step", 3)
    assert (changed.type, changed.payload["after"]["version"]) == ("run.state_changed", 2)
    unblocked, running = run.transition_step(design.id, "unblock", now=START)
    assert (unblocked.payload["after"]["version"], running.payload["after"]["version"]) == (4, 3)
    assert run.version == 3


def test_a_runs_revision_moves_with_every_change_of_the_run_or_a_step() -> None:
    run = run_with_steps()
    revisions = [run.revision]
    run.transition_step(run.steps[0].id, "start", now=START)
    revisions.append(run.revision)
    run.add_steps([Step(uuid.uuid4(), 0, "review")])
    revisions.append(run.revision)
    run.orphan()
    revisions.append(run.revision)
    assert revisions == sorted(set(revisions))


def test_updating_a_step_changes_its_plan_and_bumps_its_version() -> None:
    run = run_with_steps()
    design = run.steps[0]
    (changed,) = run.update_step(design.id, name="  design  the schema ", estimate_minutes=45)
    assert (design.name, design.estimate_minutes) == ("design the schema", 45)
    assert changed.type == "step.changed"
    assert changed.payload["changed"] == ["estimate_minutes", "name"]
    assert design.version == 2
    assert run.update_step(design.id, name="design the schema") == []


def test_a_closed_step_is_reopened_before_it_is_changed() -> None:
    run = run_with_steps()
    design = run.steps[0]
    run.transition_step(design.id, "start", now=START)
    run.transition_step(design.id, "close", now=START, glyph="✓", text=evidence())
    with pytest.raises(TransitionNotAllowed) as refused:
        run.update_step(design.id, estimate_minutes=10)
    assert refused.value.allowed == ("reopen",)


def test_the_eta_range_is_the_remaining_estimate_scaled_by_the_calibration() -> None:
    run, _ = ProgressRun.start(
        org_id=ORG,
        run_id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        owner_member_id=ANA,
        goal=TextField("goal", "ship", ANA),
        now=START,
    )
    run.add_steps(
        [Step(uuid.uuid4(), 0, "design", estimate_minutes=30), Step(uuid.uuid4(), 0, "api", estimate_minutes=60)]
    )
    design, api = run.steps
    run.transition_step(design.id, "start", now=START)
    run.transition_step(design.id, "close", now=at(minutes=20), glyph="✓", text=evidence())
    run.transition_step(api.id, "start", now=at(minutes=20))
    assert run.eta(now=at(minutes=30), ratio=1.4) == (50.0, 70.0)
    assert run.eta(now=at(minutes=30), ratio=0.8) == (40.0, 50.0)
    assert run.eta(now=at(minutes=30), ratio=None) == (50.0, 75.0)
    assert run.eta(now=at(minutes=100), ratio=1.4) == (0.0, 0.0)


def test_a_run_without_estimates_has_no_eta() -> None:
    run = run_with_steps()
    assert run.eta(now=START, ratio=1.2) == (None, None)


def test_steps_a_decision_names_need_an_approval_before_the_run_ends() -> None:
    run = run_with_steps()
    design = run.steps[0]
    run.require_approvals([design.id])
    for step in run.steps:
        run.transition_step(step.id, "start", now=START)
        run.transition_step(step.id, "close", now=START, glyph="✓", text=evidence())
    assert run.missing_approvals() == [design.id]
    with pytest.raises(Conflict):
        run.end(now=START, waiting_decisions=0, reason=None, by=ANA)
    design.approved = True  # the ledger recorded the approval; the run reads it as it loads (SqlRuns)
    assert run.missing_approvals() == []
    run.end(now=START, waiting_decisions=0, reason=None, by=ANA)
    assert run.state is RunState.DONE


def test_a_reason_of_white_space_only_is_no_reason_to_skip_or_to_end_early() -> None:
    run = run_with_steps()
    blank = TextField("reason", "   ", ANA)
    with pytest.raises(ValidationFailed) as refused:
        run.transition_step(run.steps[0].id, "skip", now=START, reason=blank)
    assert refused.value.slug == "reason-required"
    with pytest.raises(Conflict):
        run.end(now=START, waiting_decisions=0, reason=blank, by=ANA)
    assert run.steps[0].state is StepState.PENDING
    assert run.live


def test_a_run_that_follows_end_goes_on_while_an_approval_is_missing() -> None:
    run = run_with_steps()
    design = run.steps[0]
    run.require_approvals([design.id])
    for step in run.steps:
        run.transition_step(step.id, "start", now=START)
        run.transition_step(step.id, "close", now=START, glyph="✓", text=evidence())
    not_reached = TextField("reason", "the run followed end", ANA)
    assert run.end_by_transition(now=START, waiting_decisions=0, not_reached=not_reached, by=ANA) == []
    assert run.live
    design.approved = True
    assert run.end_by_transition(now=START, waiting_decisions=0, not_reached=not_reached, by=ANA)
    assert run.state is RunState.DONE


def test_releasing_a_hold_leaves_a_step_that_waits_for_no_approval_as_it_was() -> None:
    run = run_with_steps()
    design = run.steps[0]
    run.transition_step(design.id, "start", now=START)
    version = design.version
    assert run.release_hold(design.id) == []
    assert design.version == version
    run.hold_for_approvals(design.id, glyph="✓", text=evidence(), results=())
    assert [event.type for event in run.release_hold(design.id)] == ["step.changed"]
    assert design.evidence is None


def sample(ratio: float, owner: uuid.UUID, estimate: int = 60) -> CalibrationSample:
    return CalibrationSample(estimate, estimate * ratio, owner)


PEOPLE = [uuid.UUID(int=n) for n in range(1, 4)]


def block(ratios: list[float], owners: list[uuid.UUID] = PEOPLE) -> list[CalibrationSample]:
    """A block of finished runs with these ratios, their owners taken in turn."""
    return [sample(ratio, owners[n % len(owners)]) for n, ratio in enumerate(ratios)]


def test_calibration_is_the_median_ratio_of_a_block_of_twenty_and_suggests_an_estimate() -> None:
    found = calibrate(block([1.2] * 6 + [1.4] * 8 + [1.6] * 6), reader=ANA, estimate_minutes=60)
    assert (found.runs_counted, found.median_ratio, found.suggested_minutes, found.suppressed) == (20, 1.4, 84, None)


def test_calibration_counts_the_last_twenty_finished_runs_only() -> None:
    samples = [sample(1.0, PEOPLE[n % 3]) for n in range(20)] + [sample(9.0, PEOPLE[0]) for _ in range(30)]
    found = calibrate(samples, reader=ANA, estimate_minutes=30)
    assert (found.runs_counted, found.median_ratio, found.suggested_minutes) == (20, 1.0, 30)


def test_a_calibration_shows_nothing_before_its_first_block_of_twenty_runs_completes() -> None:
    """OQ-171: an incomplete block shows no number, so 19 finished runs over three people count none."""
    found = calibrate(block([1.4] * 19), reader=ANA, estimate_minutes=60)
    assert (found.runs_counted, found.median_ratio, found.suggested_minutes, found.suppressed) == (0, None, None, None)


def test_calibration_over_fewer_than_three_people_is_hidden_from_others_but_not_from_its_owner() -> None:
    hidden = calibrate(block([1.5] * 20, [ANA, PEOPLE[0]]), reader=PEOPLE[1], estimate_minutes=60)
    assert (hidden.runs_counted, hidden.median_ratio, hidden.suggested_minutes) == (20, None, None)
    assert hidden.suppressed == "fewer than 3 people"
    own = calibrate(block([1.5] * 10 + [1.25] * 10, [ANA]), reader=ANA, estimate_minutes=None)
    assert (own.median_ratio, own.suggested_minutes, own.suppressed) == (1.38, None, None)


def test_calibration_without_finished_runs_is_empty() -> None:
    found = calibrate([], reader=ANA, estimate_minutes=60)
    assert (found.runs_counted, found.median_ratio, found.suggested_minutes, found.suppressed) == (0, None, None, None)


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
    """AC-108: An auto decision is taken at once and marked."""
    decision, events = Decision.open(
        org_id=ORG,
        decision_id=uuid.uuid4(),
        question=TextField("question", "Empty lines?", ANA),
        options=options(),
        recommended="A",
        mode=RunMode.AUTO,
        now=START,
    )
    assert [event.type for event in events] == ["decision.opened", "decision.taken"]
    assert decision.chosen == "A"
    assert decision.automatic
    (changed,) = decision.decide(letter="B", by=ANA, as_person=False, now=START)  # an agent may change it
    assert changed.payload == {"from": "A", "to": "B"}


def test_a_decision_keeps_the_deadline_it_was_asked_with_and_journals_it() -> None:
    """AC-515 (R28.15): the decision keeps the deadline it was asked with, and ``decision.opened`` journals it."""
    due = START + dt.timedelta(days=3)
    decision, events = Decision.open(
        org_id=ORG,
        decision_id=uuid.uuid4(),
        question=TextField("question", "Which fee tier do we test first?", ANA),
        options=options(),
        recommended="A",
        mode=RunMode.GUIDED,
        now=START,
        addressee_member_id=ANA,
        due_at=due,
    )
    assert decision.due_at == due
    assert events[0].payload["due_at"] == due


@pytest.mark.parametrize(
    "due",
    [START, START - dt.timedelta(minutes=1), START + dt.timedelta(days=366, seconds=1)],
    ids=["now", "past", "past 366 days"],
)
def test_a_decision_deadline_is_after_now_and_within_366_days(due: dt.datetime) -> None:
    """AC-516 (R28.15): due now, a minute before, or 366 days and a second after, nothing opens."""
    with pytest.raises(ValidationFailed) as refused:
        Decision.open(
            org_id=ORG,
            decision_id=uuid.uuid4(),
            question=TextField("question", "Which fee tier do we test first?", ANA),
            options=options(),
            recommended="A",
            mode=RunMode.AUTO,
            now=START,
            due_at=due,
        )
    assert [error["pointer"] for error in refused.value.extensions["errors"]] == ["/due_at"]


def test_an_auto_decision_is_changed_only_by_its_askers_member() -> None:
    decision, _ = Decision.open(
        org_id=ORG,
        decision_id=uuid.uuid4(),
        question=TextField("question", "Empty lines?", ANA),
        options=options(),
        recommended="A",
        mode=RunMode.AUTO,
        now=START,
    )
    with pytest.raises(Forbidden):
        decision.decide(letter="B", by=uuid.uuid4(), as_person=True, now=START)
    assert (decision.chosen, decision.automatic, decision.version) == ("A", True, 1)


def test_a_guided_decision_waits_for_its_person_only() -> None:
    ben = uuid.uuid4()
    decision, events = Decision.open(
        org_id=ORG,
        decision_id=uuid.uuid4(),
        question=TextField("question", "Empty lines?", ANA),
        options=options(),
        recommended="A",
        mode=RunMode.GUIDED,
        now=START,
        addressee_member_id=ben,
    )
    assert len(events) == 1
    assert decision.waiting
    with pytest.raises(Forbidden):
        decision.decide(letter="A", by=ANA, as_person=True, now=START)
    with pytest.raises(PersonRequired):  # Ben's agent, never Ben himself (AC-134)
        decision.decide(letter="A", by=ben, as_person=False, now=START)
    assert decision.waiting
    decision.decide(letter="B", by=ben, as_person=True, now=START)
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
            question=TextField("question", "q", ANA),
            options=[(letter, "x") for letter in letters],
            recommended=recommended,
            mode=RunMode.AUTO,
            now=START,
        )
