"""Activities, progress runs with their steps, decisions, run messages and session notices (R28, R37.7)."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Final

from pyfly.domain import AggregateRoot, Entity, ValueObject

from baton_protocol.problems import ProblemType
from baton_server.shared.kernel.assignment import Assignment, Holder
from baton_server.shared.kernel.errors import (
    Conflict,
    Forbidden,
    NotFound,
    PersonRequired,
    TransitionNotAllowed,
    ValidationFailed,
)
from baton_server.shared.kernel.events import EntryDraft, TextField
from baton_server.shared.kernel.ids import uuid7

MAX_STEPS = 500
MAX_PARTS = 100
"""The parts a step of instances many may name as it starts (``StepTransition.parts``)."""
DECISION_DUE_WITHIN = dt.timedelta(days=366)
"""How far ahead a decision's deadline may be (``DecisionCreate.due_at``); it is shown, never enforced."""


class ActivityState(StrEnum):
    RUNNING = "running"
    PAUSED = "paused"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    ABANDONED = "abandoned"


_ACTIVITY_EVENTS: dict[str, tuple[tuple[ActivityState, ...], ActivityState, str]] = {
    "pause": ((ActivityState.RUNNING,), ActivityState.PAUSED, "activity.paused"),
    "resume": ((ActivityState.PAUSED,), ActivityState.RUNNING, "activity.resumed"),
    "succeed": ((ActivityState.RUNNING, ActivityState.PAUSED), ActivityState.SUCCEEDED, "activity.ended"),
    "fail": ((ActivityState.RUNNING, ActivityState.PAUSED), ActivityState.FAILED, "activity.ended"),
    "abandon": ((ActivityState.RUNNING, ActivityState.PAUSED), ActivityState.ABANDONED, "activity.ended"),
}


@dataclass(slots=True, eq=False)
class Activity(AggregateRoot[uuid.UUID]):
    """One session's work inside a work item; running or paused only while its session is live."""

    org_id: uuid.UUID
    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored aggregate has its id
    session_id: uuid.UUID
    item_id: uuid.UUID
    title: str
    started_at: dt.datetime
    lane_id: uuid.UUID | None = None
    step_id: uuid.UUID | None = None
    state: ActivityState = ActivityState.RUNNING
    paused_at: dt.datetime | None = None
    ended_at: dt.datetime | None = None
    active_ms: int = 0
    resumed_at: dt.datetime | None = None
    running_since: dt.datetime | None = None
    """When it last started or resumed, kept while it is paused or ended, and stored (``activities.running_since``):
    ``resumed_at`` is this run's own clock, None once read back, so its active time is only the ledger's intervals."""
    changed_at: dt.datetime | None = None
    """When its stored row last changed (``sys_from_at``), read back only. An activity stored before
    ``running_since`` was kept has none, and while it runs it has run at least since its row last changed, which comes
    no earlier than its last start or resume."""

    @classmethod
    def start(
        cls,
        *,
        org_id: uuid.UUID,
        activity_id: uuid.UUID,
        session_id: uuid.UUID,
        item_id: uuid.UUID,
        title: str,
        now: dt.datetime,
        lane_id: uuid.UUID | None = None,
        step_id: uuid.UUID | None = None,
    ) -> tuple[Activity, EntryDraft]:
        name = " ".join(title.split())
        if not 1 <= len(name) <= 200:
            raise ValidationFailed("An activity title is 1 to 200 characters.", errors=[("/title", "length")])
        activity = cls(
            org_id, activity_id, session_id, item_id, name, now, lane_id, step_id, resumed_at=now, running_since=now
        )
        return activity, activity._event("activity.started", None)

    def _event(self, type_: str, outcome: str | None) -> EntryDraft:
        return EntryDraft(
            type_,
            "activity",
            self.id,
            {
                "item": self.item_id,
                "step": self.step_id,
                "state": self.state.value,
                "outcome": outcome,
                "active_ms": self.active_ms,
            },
        )

    def transition(self, event: str, now: dt.datetime) -> EntryDraft:
        if event not in _ACTIVITY_EVENTS:
            raise ValidationFailed("Unknown activity event.", errors=[("/event", "unknown")])
        sources, target, type_ = _ACTIVITY_EVENTS[event]
        if self.state not in sources:
            allowed = [name for name, (froms, _, _) in _ACTIVITY_EVENTS.items() if self.state in froms]
            raise TransitionNotAllowed("activity", self.state.value, event, allowed)
        if self.state is ActivityState.RUNNING and self.resumed_at is not None:
            self.active_ms += int((now - self.resumed_at).total_seconds() * 1000)
        self.state = target
        if target is ActivityState.PAUSED:
            self.paused_at = now
        if target is ActivityState.RUNNING:
            self.resumed_at = now
            self.running_since = now
            self.paused_at = None
        if target in (ActivityState.SUCCEEDED, ActivityState.FAILED, ActivityState.ABANDONED):
            self.ended_at = now
        return self._event(type_, target.value if type_ == "activity.ended" else None)

    def runs_at(self, at: dt.datetime) -> bool:
        """Whether a session event at ``at`` counts to this activity (R36.1): it is running, and running since no
        later than ``at``, its last start or resume. A paused activity's time stops, as its own active time does, and
        a pause before its last resume stays stopped: a replayed event buffered then counts to the project. One that
        started or resumed after ``at`` did not run then: after a replayed event's buffered time, or in a unit that
        committed while a live event's was open, when its step's run may not have started either. An activity stored
        before its last resume was kept runs from its row's last change, so a pause it may have had never counts."""
        since = self.running_since if self.running_since is not None else self.changed_at
        return self.state is ActivityState.RUNNING and since is not None and since <= at


class StepState(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    BLOCKED = "blocked"
    DONE = "done"
    SKIPPED = "skipped"
    UNVERIFIED = "unverified"

    @property
    def closed(self) -> bool:
        return self in (StepState.DONE, StepState.SKIPPED, StepState.UNVERIFIED)


GLYPHS = ("✓", "⚠", "✗")
DONE_OUTCOME: Final = "done"
END: Final = "end"
# Without a calibration, the ETA's upper bound assumes the remaining estimate runs over by half.
UNCALIBRATED_OVERRUN: Final = 1.5


class Keep:
    """The value of an ``update_step`` argument that leaves its field as it is."""

    def __repr__(self) -> str:
        return "KEEP"


KEEP: Final = Keep()


def minutes_between(start: dt.datetime, end: dt.datetime) -> float:
    """Elapsed minutes, to one decimal (the precision of ``active_minutes`` columns)."""
    return round(max(0.0, (end - start).total_seconds()) / 60, 1)


@dataclass(frozen=True, slots=True)
class Evidence(ValueObject):
    glyph: str
    text: TextField | None
    results: tuple[uuid.UUID, ...]


@dataclass(frozen=True, slots=True)
class Performer(ValueObject):
    """Who a playbook step names to do it: a role (``requester`` or a project role) or a capability (ADR 0034)."""

    role: str | None = None
    capability: str | None = None

    def __post_init__(self) -> None:
        if (self.role is None) == (self.capability is None):
            raise ValueError("a performer names a role or a capability")

    def body(self) -> dict[str, str]:
        return {"role": self.role} if self.role is not None else {"capability": str(self.capability)}


@dataclass(frozen=True, slots=True)
class RunInput(ValueObject):
    """One value of a playbook's inputs as the run keeps it: free text (``text``, ``long_text``, ``uri``) as stored
    text, every other kind as its value (an id, a date or a number), never contents (data-model.md)."""

    name: str
    kind: str
    text: TextField | None = None
    value: str | int | float | None = None


class CheckpointCause(StrEnum):
    NOTE = "note"
    RESULT = "result"
    CLAIM = "claim"
    RESUME_NOTE = "resume_note"
    SESSION_ENDED = "session_ended"


@dataclass(frozen=True, slots=True)
class StepCheckpoint(ValueObject):
    """The state of a running step or activity at a moment, from which it resumes (R52.7, ADR 0037): its results and
    claims then, and the note. A step's checkpoint names its run and step, an activity's only the activity."""

    org_id: uuid.UUID
    id: uuid.UUID
    run_id: uuid.UUID | None
    step_id: uuid.UUID | None
    cause: CheckpointCause
    recorded_at: dt.datetime
    note: TextField | None = None
    result_ids: tuple[uuid.UUID, ...] = ()
    claim_ids: tuple[uuid.UUID, ...] = ()
    session_id: uuid.UUID | None = None
    activity_id: uuid.UUID | None = None

    @classmethod
    def record(
        cls,
        *,
        org_id: uuid.UUID,
        checkpoint_id: uuid.UUID,
        run: ProgressRun,
        step: Step,
        cause: CheckpointCause,
        now: dt.datetime,
        note: TextField | None = None,
        result_ids: Sequence[uuid.UUID] = (),
        claim_ids: Sequence[uuid.UUID] = (),
        session_id: uuid.UUID | None = None,
    ) -> tuple[StepCheckpoint, EntryDraft]:
        """A checkpoint of a running step, or of one its session's end stops; ``step.checkpointed`` names its cause,
        results and claims, the note in ``texts``."""
        if cause is not CheckpointCause.SESSION_ENDED and step.state is not StepState.RUNNING:
            raise TransitionNotAllowed("step", step.state.value, "checkpoint", ["start"])
        checkpoint = cls._checked(
            org_id=org_id,
            id=checkpoint_id,
            run_id=run.id,
            step_id=step.id,
            cause=cause,
            recorded_at=now,
            note=note,
            result_ids=tuple(dict.fromkeys(result_ids)),
            claim_ids=tuple(dict.fromkeys(claim_ids)),
            session_id=session_id,
        )
        return checkpoint, checkpoint._entry("step", step.id)

    @classmethod
    def of_activity(
        cls,
        *,
        org_id: uuid.UUID,
        checkpoint_id: uuid.UUID,
        activity: Activity,
        cause: CheckpointCause,
        now: dt.datetime,
        note: TextField | None = None,
        result_ids: Sequence[uuid.UUID] = (),
        claim_ids: Sequence[uuid.UUID] = (),
        session_id: uuid.UUID | None = None,
    ) -> tuple[StepCheckpoint, EntryDraft]:
        """A checkpoint of a running activity (R52.7): ``step.checkpointed`` with the activity as its subject."""
        if activity.state is not ActivityState.RUNNING:
            raise TransitionNotAllowed("activity", activity.state.value, "checkpoint", ["resume"])
        checkpoint = cls._checked(
            org_id=org_id,
            id=checkpoint_id,
            run_id=None,
            step_id=None,
            cause=cause,
            recorded_at=now,
            note=note,
            result_ids=tuple(dict.fromkeys(result_ids)),
            claim_ids=tuple(dict.fromkeys(claim_ids)),
            session_id=session_id,
            activity_id=activity.id,
        )
        return checkpoint, checkpoint._entry("activity", activity.id)

    @classmethod
    def _checked(cls, **values: Any) -> StepCheckpoint:
        checkpoint = cls(**values)
        if checkpoint.note is not None and not 1 <= len(checkpoint.note.text) <= CHECKPOINT_NOTE_LIMIT:
            raise ValidationFailed("A resume note is 1 to 2,000 characters.", errors=[("/note", "length")])
        if len(checkpoint.result_ids) > CHECKPOINT_RECORDS or len(checkpoint.claim_ids) > CHECKPOINT_RECORDS:
            raise ValidationFailed("A checkpoint names at most 200 results and claims.", errors=[("", "too many")])
        return checkpoint

    def _entry(self, subject_type: str, subject_id: uuid.UUID) -> EntryDraft:
        return EntryDraft(
            "step.checkpointed",
            subject_type,
            subject_id,
            {"cause": self.cause.value, "results": list(self.result_ids), "claims": list(self.claim_ids)},
            (self.note,) if self.note is not None else (),
        )


CHECKPOINT_NOTE_LIMIT: Final = 2000
CHECKPOINT_RECORDS: Final = 200


@dataclass(slots=True, eq=False)
class Step(Entity[uuid.UUID]):
    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored step has its id
    number: int
    name: str
    kind_of_work: str | None = None
    estimate_minutes: int | None = None
    depends_on: tuple[int, ...] = ()
    state: StepState = StepState.PENDING
    assignee_member_id: uuid.UUID | None = None
    assignee_agent_id: uuid.UUID | None = None
    assignee_lane_id: uuid.UUID | None = None
    assignee_team_id: uuid.UUID | None = None
    accountable_member_id: uuid.UUID | None = None
    consulted: frozenset[Holder] = field(default_factory=frozenset[Holder])
    informed: frozenset[Holder] = field(default_factory=frozenset[Holder])
    scope_patterns: tuple[str, ...] = ()
    evidence: Evidence | None = None
    skip_reason: TextField | None = None
    needs_recheck: bool = False
    needs_approval: bool = False
    approved: bool = False
    started_at: dt.datetime | None = None
    closed_at: dt.datetime | None = None
    first_closed_at: dt.datetime | None = None
    """When it first closed: a reopen, a resume or a transition back to it clears ``closed_at`` and keeps this, so the
    accounting counts the step in the month it first closed (C-SN-07). None until then, and for a step closed only
    before it was kept, whose ``closed_at`` is that close."""
    active_minutes: float | None = None
    version: int = 1
    definition_key: str | None = None
    """The playbook step it instantiates; None for a step of a run without a playbook."""
    instance: int | None = None
    performer: Performer | None = None
    optional: bool = False
    outcome: str | None = None
    """The outcome it closed with (done, skipped); None while open."""
    session_id: uuid.UUID | None = None
    """The session that runs it, for resumption when that session ends (ADR 0037)."""
    part: TextField | None = None
    """For an instance of a step of instances many started with parts: the part it works on (D761)."""

    @property
    def awaiting_approvals(self) -> bool:
        """A running step that has everything but its approvals keeps the closing evidence until they are given."""
        return self.state is StepState.RUNNING and self.evidence is not None

    @property
    def responsible(self) -> Holder | None:
        """The step's responsible (R28.10): a lane of a session, an agent with its person, a team or a person."""
        if self.assignee_lane_id is not None:
            return Holder.lane(self.assignee_lane_id, agent=self.assignee_agent_id, person=self.assignee_member_id)
        if self.assignee_agent_id is not None:
            return Holder.agent(self.assignee_agent_id, person=self.assignee_member_id)
        if self.assignee_team_id is not None:
            return Holder.team(self.assignee_team_id)
        if self.assignee_member_id is not None:
            return Holder.person(self.assignee_member_id)
        return None

    def hold(self, responsible: Holder | None) -> None:
        """Who is responsible now; an agent or a lane keeps its person beside it (R54.1)."""
        self.assignee_member_id = responsible.member_id if responsible is not None else None
        self.assignee_agent_id = responsible.agent_id if responsible is not None else None
        self.assignee_lane_id = responsible.lane_id if responsible is not None else None
        self.assignee_team_id = responsible.team_id if responsible is not None else None

    def close(self, now: dt.datetime) -> None:
        """Closed at ``now``; the first close is kept from the first one on."""
        self.closed_at = now
        if self.first_closed_at is None:
            self.first_closed_at = now

    def open_again(self) -> None:
        """Open again: no close now, and the first close kept, taken from the close it had when none was kept yet."""
        if self.first_closed_at is None:
            self.first_closed_at = self.closed_at
        self.closed_at = None

    def elapsed(self, now: dt.datetime) -> float:
        """Active minutes so far: the closed spells, plus the open one while running or blocked."""
        spent = self.active_minutes or 0.0
        if self.state in (StepState.RUNNING, StepState.BLOCKED) and self.started_at is not None:
            spent += minutes_between(self.started_at, now)
        return round(spent, 1)

    def remaining(self, now: dt.datetime) -> float | None:
        """The rest of the step's estimate; None without an estimate, 0 when closed or over it."""
        if self.estimate_minutes is None:
            return None
        if self.state.closed:
            return 0.0
        return max(0.0, self.estimate_minutes - self.elapsed(now))


_STEP_EVENTS: dict[str, tuple[tuple[StepState, ...], StepState]] = {
    "start": ((StepState.PENDING,), StepState.RUNNING),
    "block": ((StepState.RUNNING,), StepState.BLOCKED),
    "unblock": ((StepState.BLOCKED,), StepState.RUNNING),
    "close": ((StepState.RUNNING, StepState.PENDING), StepState.DONE),
    "unverify": ((StepState.RUNNING, StepState.PENDING), StepState.UNVERIFIED),
    "review_pass": ((StepState.UNVERIFIED,), StepState.DONE),
    "skip": ((StepState.PENDING, StepState.RUNNING, StepState.BLOCKED), StepState.SKIPPED),
    "reopen": ((StepState.DONE, StepState.SKIPPED, StepState.UNVERIFIED), StepState.RUNNING),
}
_REASSIGNABLE: Final = (StepState.PENDING, StepState.BLOCKED, StepState.UNVERIFIED)
"""The states ``reassignStep`` takes a step in (R52.8, R54.4); it keeps the state (D807)."""


class RunState(StrEnum):
    """``done``: ended with nothing open; ``ended``: ended with a reason while a step was open, a decision waited or
    an approval was missing (R28.4, D423). Both are final."""

    RUNNING = "running"
    BLOCKED = "blocked"
    DONE = "done"
    ENDED = "ended"
    ORPHANED = "orphaned"

    @property
    def finished(self) -> bool:
        return self in (RunState.DONE, RunState.ENDED)


class RunMode(StrEnum):
    AUTO = "auto"
    GUIDED = "guided"


@dataclass(frozen=True, slots=True)
class PinnedProcedure(ValueObject):
    """What a playbook run starts with (ADR 0034 decision 3): the version it pins and its digest, the item and plan
    it serves, its inputs and the keys of the steps nobody could take at the start (R45.2)."""

    ref: str
    digest: str
    item_id: uuid.UUID | None = None
    plan_id: uuid.UUID | None = None
    inputs: tuple[RunInput, ...] = ()
    unassigned_steps: tuple[str, ...] = ()


@dataclass(slots=True, eq=False)
class ProgressRun(AggregateRoot[uuid.UUID]):
    """A goal with its steps (R28): each step closes only with evidence and after its dependencies, and the run ends
    done only when nothing is open; an end with a reason while something is open leaves it ended (R28.4, D423). It
    keeps who ended it and the reason given. Every run and step entry carries ``after``, the verified state of its
    subject (events.md, ADR 0035)."""

    org_id: uuid.UUID
    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored aggregate has its id
    session_id: uuid.UUID | None
    """The session the run lives in, or lived in last; None once that session ended and the journal's retention
    removed it (D573): the run is then finished or orphaned, and a session of its owner may carry an orphaned one."""
    owner_member_id: uuid.UUID
    goal: TextField
    started_at: dt.datetime
    project_id: uuid.UUID | None = None
    mode: RunMode = RunMode.AUTO
    kind_of_work: str | None = None
    estimate_minutes: int | None = None
    state: RunState = RunState.RUNNING
    steps: list[Step] = field(default_factory=list[Step])
    ended_at: dt.datetime | None = None
    actual_active_minutes: float | None = None
    playbook_ref: str | None = None
    item_id: uuid.UUID | None = None
    plan_id: uuid.UUID | None = None
    version: int = 1
    playbook_digest: str | None = None
    """The hex SHA-256 of the pinned playbook version (R49.2)."""
    inputs: tuple[RunInput, ...] = ()
    ended_by_member_id: uuid.UUID | None = None
    """The member whose write ended it: the caller of the end, or the member whose close or approval took it to end
    (D453); None while it runs and for a run no member's write ended."""
    end_reason: TextField | None = None
    """The reason the end gave, with its author; always set on an ``ended`` run."""

    @classmethod
    def start(
        cls,
        *,
        org_id: uuid.UUID,
        run_id: uuid.UUID,
        session_id: uuid.UUID,
        owner_member_id: uuid.UUID,
        goal: TextField,
        now: dt.datetime,
        project_id: uuid.UUID | None = None,
        mode: RunMode = RunMode.AUTO,
        kind_of_work: str | None = None,
        estimate_minutes: int | None = None,
        steps: Sequence[Step] = (),
        calibration_ratio: float | None = None,
        playbook: PinnedProcedure | None = None,
        default_accountable: uuid.UUID | None = None,
        plan_id: uuid.UUID | None = None,
    ) -> tuple[ProgressRun, list[EntryDraft]]:
        """The run at version 1 with its first steps; ``run.started`` names how many and the calibration shown.
        ``goal`` is the stored text the run and its entry both reference. A playbook run names its pinned version,
        the item it serves, its inputs and the steps nobody could take at the start (R45.2, R49.2); a run of no
        playbook starts in ``plan_id`` when given (R26.9). A step nobody named an accountable for answers to
        ``default_accountable`` (its plan's, ADR 0044 decision 3), else to the owner."""
        if not 1 <= len(goal.text) <= 2000:
            raise ValidationFailed("A goal is 1 to 2,000 characters.", errors=[("/goal", "length")])
        run = cls(
            org_id=org_id,
            id=run_id,
            session_id=session_id,
            owner_member_id=owner_member_id,
            goal=goal,
            started_at=now,
            project_id=project_id,
            mode=mode,
            kind_of_work=kind_of_work,
            estimate_minutes=estimate_minutes,
            plan_id=plan_id,
        )
        payload: dict[str, Any] = {}
        if playbook is not None:
            run.playbook_ref = playbook.ref
            run.playbook_digest = playbook.digest
            run.item_id = playbook.item_id
            run.plan_id = playbook.plan_id
            run.inputs = playbook.inputs
        added = run._append_steps(steps, default_accountable)
        if playbook is not None:
            payload = {
                "playbook": playbook.ref,
                "playbook_digest": playbook.digest,
                "item": playbook.item_id,
                "unassigned_steps": list(playbook.unassigned_steps),
            }
        started = run._event(
            "run.started",
            {
                "plan": run.plan_id,
                "mode": mode.value,
                "estimate_minutes": estimate_minutes,
                "steps": len(run.steps),
                "calibration_ratio_permille": round(calibration_ratio * 1000)
                if calibration_ratio is not None
                else None,
                **payload,
            },
            (run.goal, *(value.text for value in run.inputs if value.text is not None)),
        )
        return run, [started, *added]

    # -- entries ---------------------------------------------------------------------------------------------------

    def after(self) -> dict[str, Any]:
        return {
            "state": self.state.value,
            "owner": self.owner_member_id,
            "session": self.session_id,
            "playbook": self.playbook_ref,
            "item": self.item_id,
            "version": self.version,
        }

    def step_after(self, step: Step) -> dict[str, Any]:
        return {
            "run": self.id,
            "number": step.number,
            "state": step.state.value,
            "outcome": step.outcome,
            "assignee_member": step.assignee_member_id,
            "assignee_agent": step.assignee_agent_id,
            "definition_key": step.definition_key,
            "instance": step.instance,
            "version": step.version,
        }

    def _event(self, type_: str, payload: dict[str, Any], texts: tuple[TextField, ...] = ()) -> EntryDraft:
        return EntryDraft(type_, "run", self.id, {**payload, "after": self.after()}, texts)

    def _step_event(
        self, step: Step, type_: str, payload: dict[str, Any], texts: tuple[TextField, ...] = ()
    ) -> EntryDraft:
        return EntryDraft(type_, "step", step.id, {**payload, "after": self.step_after(step)}, texts)

    # -- reads -----------------------------------------------------------------------------------------------------

    @property
    def live(self) -> bool:
        return self.state in (RunState.RUNNING, RunState.BLOCKED)

    @property
    def finished(self) -> bool:
        """Done or ended: nothing changes it any more, and nobody carries it or takes it over."""
        return self.state.finished

    @property
    def revision(self) -> int:
        """The run's version plus its steps' versions: every change of the run or of a step moves it and none lowers
        it, so a write based on it is stale once anything of the run changed (ADR 0050 decision 4 leaves a step's
        change out of the run's own version)."""
        return self.version + sum(step.version for step in self.steps)

    def _require_live(self, event: str) -> None:
        if not self.live:
            raise TransitionNotAllowed(
                "run", self.state.value, event, ["carry"] if self.state is RunState.ORPHANED else []
            )

    def step(self, step_id: uuid.UUID) -> Step:
        for step in self.steps:
            if step.id == step_id:
                return step
        raise NotFound("step")

    def active_minutes(self, now: dt.datetime) -> float:
        """The steps' active minutes; the run's wall time while no step has started (R28.2)."""
        if not any(step.started_at is not None or step.active_minutes is not None for step in self.steps):
            return minutes_between(self.started_at, self.ended_at or now)
        return round(sum(step.elapsed(now) for step in self.steps), 1)

    def eta(self, *, now: dt.datetime, ratio: float | None) -> tuple[float | None, float | None]:
        """The range of minutes left: the remaining estimate, scaled by the calibration's median ratio (R28.2, R28.9).

        The remaining estimate sums what is left of each open step's estimate, or of the run's estimate when no step
        has one. The range runs from the remaining estimate scaled by the smaller of 1 and the ratio, to it scaled by
        the larger; without a calibration the upper bound allows an overrun by half."""
        left = [step.remaining(now) for step in self.steps]
        known = [value for value in left if value is not None]
        if known:
            remaining = sum(known)
        elif self.estimate_minutes is not None:
            remaining = max(0.0, self.estimate_minutes - self.active_minutes(now))
        else:
            return None, None
        if ratio is None:
            return round(remaining, 1), round(remaining * UNCALIBRATED_OVERRUN, 1)
        return round(remaining * min(1.0, ratio), 1), round(remaining * max(1.0, ratio), 1)

    def progress(self) -> tuple[int, int, int, list[int]]:
        """(done, counted, skipped, running numbers): skipped steps count in neither number."""
        skipped = sum(1 for step in self.steps if step.state is StepState.SKIPPED)
        counted = len(self.steps) - skipped
        done = sum(1 for step in self.steps if step.state in (StepState.DONE, StepState.UNVERIFIED))
        running = [step.number for step in self.steps if step.state is StepState.RUNNING]
        return done, counted, skipped, running

    def headline(self) -> str:
        done, counted, skipped, running = self.progress()
        text = f"{done} of {counted} steps"
        if skipped:
            text += f" · {skipped} skipped"
        if running:
            names = ", ".join(f"{n}. {self.steps[n - 1].name}" for n in running[:3])
            more = f" +{len(running) - 3}" if len(running) > 3 else ""
            text += f" · now {names}{more}"
        return text

    def missing_approvals(self) -> list[uuid.UUID]:
        return [step.id for step in self.steps if step.needs_approval and not step.approved]

    # -- changes ---------------------------------------------------------------------------------------------------

    def _append_steps(self, steps: Sequence[Step], default_accountable: uuid.UUID | None = None) -> list[EntryDraft]:
        """Steps are numbered in order; a dependency names an earlier step (no cycles, no forward references). A step
        nobody named an accountable for answers to ``default_accountable``, else to the run's owner."""
        if len(self.steps) + len(steps) > MAX_STEPS:
            raise ValidationFailed("A run has at most 500 steps.", errors=[("/steps", "too many")])
        known = {step.number for step in self.steps}
        events: list[EntryDraft] = []
        for step in steps:
            number = len(self.steps) + 1
            step.number = number
            for dependency in step.depends_on:
                if dependency not in known or dependency >= number:
                    raise ValidationFailed(
                        "A step depends only on earlier steps.",
                        errors=[(f"/steps/{number}/depends_on", str(dependency))],
                    )
            name = " ".join(step.name.split())
            if not 1 <= len(name) <= 200:
                raise ValidationFailed(
                    "A step name is 1 to 200 characters.", errors=[(f"/steps/{number}/name", "length")]
                )
            step.name = name
            step.accountable_member_id = step.accountable_member_id or default_accountable or self.owner_member_id
            self.steps.append(step)
            known.add(number)
            payload: dict[str, Any] = {
                "run": self.id,
                "number": number,
                "kind_of_work": step.kind_of_work,
                "estimate_minutes": step.estimate_minutes,
                "depends_on": list(step.depends_on),
            }
            if step.part is not None:
                payload |= {
                    "definition_key": step.definition_key,
                    "instance": step.instance,
                    "part_text": step.part.text_id,
                }
            events.append(self._step_event(step, "step.added", payload, (step.part,) if step.part is not None else ()))
        return events

    def add_steps(self, steps: Sequence[Step], default_accountable: uuid.UUID | None = None) -> list[EntryDraft]:
        self._require_live("add_steps")
        return self._append_steps(steps, default_accountable)

    def answers_by_default(self, step: Step) -> bool:
        """An open step that answers to the run's owner, as a step nobody named another accountable for does: the
        steps a plan's default accountable takes over when the run joins the plan (ADR 0044 decision 3)."""
        return not step.state.closed and self.accountable_of(step) == self.owner_member_id

    def accountable_of(self, step: Step) -> uuid.UUID:
        """The one person a step answers to: its own, else the run's owner, as steps from before the roles read
        (R28.11)."""
        return step.accountable_member_id or self.owner_member_id

    def waits_for(self, step: Step) -> tuple[int, str] | None:
        """The number and name of the first step, by number, that a pending step depends on and that is not closed
        yet (D516); None for a step in any other state and for a pending step none of its dependencies holds back."""
        if step.state is not StepState.PENDING:
            return None
        by_number = {other.number: other for other in self.steps}
        holding = sorted(n for n in step.depends_on if n in by_number and not by_number[n].state.closed)
        return (holding[0], by_number[holding[0]].name) if holding else None

    def assign_step(
        self,
        step_id: uuid.UUID,
        assignment: Assignment,
        *,
        reason: TextField | None = None,
        distribution: uuid.UUID | None = None,
        request: uuid.UUID | None = None,
        handoff: uuid.UUID | None = None,
    ) -> list[EntryDraft]:
        """Apply who does a step, as the assignment rule decided it (``assignStep`` and every other path): the
        responsible in ``step.assigned`` (with the ``handoff`` that moved it, for ``via: handoff``), the other roles
        in ``step.roles_changed``, the reason in ``texts``. Assigning never starts a step (R28.12); a closed step is
        reopened first."""
        self._require_live("assign_step")
        step = self.step(step_id)
        if step.state.closed:
            raise TransitionNotAllowed("step", step.state.value, "assign", ["reopen"])
        if not assignment.changed:
            return []
        step.hold(assignment.responsible)
        step.accountable_member_id = assignment.accountable
        step.consulted = assignment.consulted
        step.informed = assignment.informed
        step.version += 1
        texts = (reason,) if reason is not None else ()
        events: list[EntryDraft] = []
        if assignment.responsible_changed:
            payload = assignment.assigned_payload(
                version=None, distribution=distribution, request=request, handoff=handoff
            )
            events.append(self._step_event(step, "step.assigned", payload, texts))
        roles = assignment.roles_payload(version=None, distribution=distribution)
        if roles is not None:
            events.append(self._step_event(step, "step.roles_changed", roles, () if events else texts))
        return events

    def update_step(
        self,
        step_id: uuid.UUID,
        *,
        name: str | Keep = KEEP,
        estimate_minutes: int | Keep | None = KEEP,
        scope_patterns: tuple[str, ...] | Keep = KEEP,
    ) -> list[EntryDraft]:
        """The plan of an open step: its name, estimate and scope (``updateStep``); a closed step is reopened first.
        Who does the step changes only through ``assign_step``. Nothing changed records nothing."""
        self._require_live("update_step")
        step = self.step(step_id)
        if step.state.closed:
            raise TransitionNotAllowed("step", step.state.value, "update", ["reopen"])
        changed: set[str] = set()
        if not isinstance(name, Keep):
            cleaned = " ".join(name.split())
            if not 1 <= len(cleaned) <= 200:
                raise ValidationFailed("A step name is 1 to 200 characters.", errors=[("/name", "length")])
            if cleaned != step.name:
                step.name = cleaned
                changed.add("name")
        if not isinstance(estimate_minutes, Keep) and estimate_minutes != step.estimate_minutes:
            step.estimate_minutes = estimate_minutes
            changed.add("estimate_minutes")
        if not isinstance(scope_patterns, Keep) and scope_patterns != step.scope_patterns:
            if len(scope_patterns) > 100:
                raise ValidationFailed("At most 100 scope patterns.", errors=[("/scope_patterns", "too many")])
            step.scope_patterns = scope_patterns
            changed.add("scope_patterns")
        if not changed:
            return []
        step.version += 1
        return [self._step_event(step, "step.changed", {"changed": sorted(changed)})]

    def transition_step(
        self,
        step_id: uuid.UUID,
        event: str,
        *,
        now: dt.datetime,
        glyph: str | None = None,
        text: TextField | None = None,
        results: tuple[uuid.UUID, ...] = (),
        reason: TextField | None = None,
        outcome: str | None = None,
        outcomes: Sequence[str] = (DONE_OUTCOME,),
        transition_to: str | None = None,
        session_id: uuid.UUID | None = None,
        part: TextField | None = None,
    ) -> list[EntryDraft]:
        """R28.2, R28.3: close only with evidence and after the dependencies; skip and reopen need a reason; a
        reopened step flags its closed dependents for a recheck (R28.5). A close names one of the step's
        ``outcomes`` (``done`` unless its playbook declares others, R49.4); a playbook step records it, and the
        entry names ``transition_to``, the step key or ``end`` the run follows. ``start`` binds the step to the
        session that runs it (ADR 0037). ``part``: on the start that names the parts of a step of instances many
        (``name_parts``), the part its first instance works on, journaled as ``part_text`` with the part in
        ``texts``, never in the payload (D849)."""
        self._require_live(event)
        step = self.step(step_id)
        if event not in _STEP_EVENTS:
            raise ValidationFailed("Unknown step event.", errors=[("/event", "unknown")])
        if outcome is not None and event != "close":
            raise ValidationFailed("Only a close names an outcome.", errors=[("/outcome", "close only")])
        chosen = outcome if outcome is not None else (DONE_OUTCOME if DONE_OUTCOME in outcomes else None)
        if event == "close" and (chosen is None or chosen not in outcomes):
            raise ValidationFailed(
                f"Close the step with one of its outcomes: {', '.join(outcomes)}.",
                errors=[("/outcome", "not an outcome of this step")],
            )
        sources, target = _STEP_EVENTS[event]
        if step.state not in sources:
            allowed = [name for name, (froms, _) in _STEP_EVENTS.items() if step.state in froms]
            raise TransitionNotAllowed("step", step.state.value, event, allowed)
        by_number = {other.number: other for other in self.steps}
        if event in ("start", "close", "unverify"):
            open_dependencies = [n for n in step.depends_on if not by_number[n].state.closed]
            if open_dependencies:
                raise Conflict(
                    ProblemType.TRANSITION_NOT_ALLOWED,
                    f"Steps {', '.join(str(n) for n in open_dependencies)} are not closed yet.",
                    extensions={"allowed_transitions": ["block", "skip"]},
                )
        if event in ("close", "unverify"):
            if glyph not in GLYPHS or (text is None and not results):
                raise ValidationFailed(
                    "Closing a step needs a glyph and evidence text or results.",
                    errors=[("/glyph", "evidence required")],
                )
            step.evidence = Evidence(glyph, text, results)
        if event in ("skip", "reopen") and (reason is None or not reason.text.strip()):
            raise ValidationFailed("A reason is required.", slug=ProblemType.REASON_REQUIRED)
        if target.closed:
            if step.state in (StepState.RUNNING, StepState.BLOCKED):
                step.active_minutes = step.elapsed(now)
            step.close(now)
        if event == "skip":
            step.skip_reason = reason
        flagged: list[uuid.UUID] = []
        if event == "reopen":
            step.evidence = None
            step.open_again()
            step.approved = False
            step.started_at = now
            flagged = self._flag_dependents(step.number)
        if event == "start":
            step.started_at = now
            step.session_id = session_id
        step.outcome = chosen if event == "close" and (step.definition_key is not None or outcome is not None) else None
        before = step.state
        step.state = target
        if target is StepState.DONE:
            step.needs_recheck = False
        step.version += 1
        named = part if event == "start" else None
        texts = tuple(item for item in (text, reason, named) if item is not None)
        payload: dict[str, Any] = {
            "from": before.value,
            "to": target.value,
            "glyph": glyph if event in ("close", "unverify") else None,
            "results": list(results),
            "flagged_for_recheck": flagged,
        }
        if event == "close" and step.outcome is not None:
            payload |= {"outcome": step.outcome, "transition_to": transition_to}
        if named is not None:
            payload["part_text"] = named.text_id
        events = [self._step_event(step, "step.transitioned", payload, texts)]
        events.extend(self._refresh_state())
        return events

    def _flag_dependents(self, number: int) -> list[uuid.UUID]:
        flagged: list[uuid.UUID] = []
        frontier = {number}
        changed = True
        while changed:
            changed = False
            for other in self.steps:
                if other.number in frontier or not set(other.depends_on) & frontier:
                    continue
                frontier.add(other.number)
                changed = True
                if other.state.closed and not other.needs_recheck:
                    other.needs_recheck = True
                    flagged.append(other.id)
        return flagged

    def name_parts(self, step_id: uuid.UUID, parts: Sequence[TextField]) -> list[EntryDraft]:
        """A step of instances many names the parts of the work it covers as it starts, in the start's unit (D761,
        ADR 0034): it is the first instance and works on the first part; one pending step for each other part is
        added after the run's steps, with the same playbook step, name, dependencies, estimate, scope, responsible,
        accountable, consulted and informed, numbered by instance in the parts' order, each journaled ``step.added``
        with its part in ``texts``; the start journals the first instance's part (``transition_step``). 422 at
        ``/parts`` for a step of instances one, one that has other instances, one that is not pending, and parts
        that are not 1 to 100 different names."""
        self._require_live("start")
        step = self.step(step_id)
        if step.definition_key is None or step.instance is None:
            raise ValidationFailed(
                "Only a step whose playbook step has instances many names its parts.",
                errors=[("/parts", "a step of instances one")],
            )
        if any(other.definition_key == step.definition_key and other.id != step.id for other in self.steps):
            raise ValidationFailed(
                "The step has its instances already: its parts were named when its first instance started.",
                errors=[("/parts", "the step has other instances")],
            )
        if step.state is not StepState.PENDING:
            raise ValidationFailed("A step names its parts as it starts.", errors=[("/parts", "start only")])
        names = [part.text for part in parts]
        if not 1 <= len(names) <= MAX_PARTS or len(set(names)) != len(names):
            raise ValidationFailed(
                f"Name 1 to {MAX_PARTS} different parts.", errors=[("/parts", f"1 to {MAX_PARTS} different names")]
            )
        step.part = parts[0]
        added: list[Step] = []
        for instance, part in enumerate(parts[1:], start=step.instance + 1):
            sibling = Step(
                id=uuid7(),
                number=0,
                name=step.name,
                kind_of_work=step.kind_of_work,
                estimate_minutes=step.estimate_minutes,
                depends_on=step.depends_on,
                accountable_member_id=step.accountable_member_id,
                consulted=step.consulted,
                informed=step.informed,
                scope_patterns=step.scope_patterns,
                definition_key=step.definition_key,
                instance=instance,
                performer=step.performer,
                optional=step.optional,
                part=part,
            )
            sibling.hold(step.responsible)
            added.append(sibling)
        return self._append_steps(added)

    def follow(self, to: str) -> list[EntryDraft]:
        """The run follows a closed step's transition (ADR 0034 decision 5): each closed instance of the step ``to``
        names, except a skipped one, is pending again, its evidence and outcome cleared, and flags the closed steps
        that used it for a recheck (R28.5); a pending or running target is simply next. ``end`` changes no step."""
        if to == END:
            return []
        events: list[EntryDraft] = []
        for target in self.steps:
            if target.definition_key != to or not target.state.closed or target.state is StepState.SKIPPED:
                continue
            before = target.state
            target.state = StepState.PENDING
            target.evidence = None
            target.outcome = None
            target.open_again()
            target.started_at = None
            target.skip_reason = None
            target.approved = False
            flagged = self._flag_dependents(target.number)
            target.version += 1
            payload: dict[str, Any] = {
                "from": before.value,
                "to": StepState.PENDING.value,
                "glyph": None,
                "results": [],
            }
            events.append(self._step_event(target, "step.transitioned", {**payload, "flagged_for_recheck": flagged}))
        return events

    def end_by_transition(
        self, *, now: dt.datetime, waiting_decisions: int, not_reached: TextField, by: uuid.UUID | None = None
    ) -> list[EntryDraft]:
        """The run followed ``end`` (ADR 0034 decision 5): once no step runs or is blocked and nothing waits (a
        decision, an approval), the steps it never reached are skipped with ``not_reached`` and it ends done, ended
        by ``by``, the member whose close or approval took it there; otherwise it goes on and ends when its owner or
        a maintainer ends it."""
        busy = any(step.state in (StepState.RUNNING, StepState.BLOCKED) for step in self.steps)
        if busy or waiting_decisions or self.missing_approvals():
            return []
        events: list[EntryDraft] = []
        for step in self.steps:
            if step.state is StepState.PENDING:
                events += self.transition_step(step.id, "skip", now=now, reason=not_reached)
        events += self.end(now=now, waiting_decisions=0, reason=None, by=by)
        return events

    def open_steps(self) -> list[int]:
        return [
            step.number
            for step in self.steps
            if step.state in (StepState.PENDING, StepState.RUNNING, StepState.BLOCKED)
        ]

    def hold_for_approvals(
        self, step_id: uuid.UUID, *, glyph: str | None, text: TextField | None, results: tuple[uuid.UUID, ...]
    ) -> list[EntryDraft]:
        """A running step whose exit criteria hold but for its approvals keeps the closing evidence while it waits
        for them (ADR 0043 decision 9); ``step.changed`` names the evidence, its text in ``texts``."""
        self._require_live("close")
        step = self.step(step_id)
        if step.state is not StepState.RUNNING:
            raise TransitionNotAllowed("step", step.state.value, "close", ["start"])
        if glyph not in GLYPHS or (text is None and not results):
            raise ValidationFailed(
                "Closing a step needs a glyph and evidence text or results.", errors=[("/glyph", "evidence required")]
            )
        step.evidence = Evidence(glyph, text, results)
        step.version += 1
        return [self._step_event(step, "step.changed", {"changed": ["evidence"]}, (text,) if text else ())]

    def release_hold(self, step_id: uuid.UUID) -> list[EntryDraft]:
        """A rejection the step has no outcome for leaves it running without the evidence it waited with; a finished
        run is final, so its steps stay as they were."""
        step = self.step(step_id)
        if self.finished or not step.awaiting_approvals:
            return []
        step.evidence = None
        step.version += 1
        return [self._step_event(step, "step.changed", {"changed": ["evidence"]})]

    def unverify_on_session_end(
        self, step_id: uuid.UUID, *, session_id: uuid.UUID, checkpoint_id: uuid.UUID, now: dt.datetime
    ) -> list[EntryDraft]:
        """The session that runs a step ended without closing it: the step is unverified with its last checkpoint
        (R52.8, ``step.unverified``); a step another session runs, or one not running, is left as it is."""
        step = self.step(step_id)
        if step.state is not StepState.RUNNING or step.session_id != session_id:
            return []
        step.active_minutes = step.elapsed(now)
        step.close(now)
        step.state = StepState.UNVERIFIED
        step.version += 1
        return [self._step_event(step, "step.unverified", {"session": session_id, "checkpoint": checkpoint_id})]

    def resume_step(
        self, step_id: uuid.UUID, *, session_id: uuid.UUID, checkpoint_id: uuid.UUID, now: dt.datetime
    ) -> list[EntryDraft]:
        """An unverified step runs again in the assignee's new session from its last checkpoint (R52.8,
        ``step.resumed``); the evidence it may have waited with is cleared, so it closes afresh."""
        self._require_live("resume")
        step = self.step(step_id)
        if step.state is not StepState.UNVERIFIED:
            allowed = [name for name, (froms, _) in _STEP_EVENTS.items() if step.state in froms]
            raise TransitionNotAllowed("step", step.state.value, "resume", allowed)
        step.state = StepState.RUNNING
        step.started_at = now
        step.open_again()
        step.evidence = None
        step.session_id = session_id
        step.version += 1
        events = [self._step_event(step, "step.resumed", {"session": session_id, "checkpoint": checkpoint_id})]
        events.extend(self._refresh_state())
        return events

    def reassign_step(
        self,
        step_id: uuid.UUID,
        assignment: Assignment,
        *,
        reason: TextField | None,
        checkpoint_id: uuid.UUID | None,
    ) -> list[EntryDraft]:
        """``reassignStep`` (R52.8, D807): a pending, blocked or unverified step goes to the responsible the
        assignment rule decided, in ``step.reassigned`` with the reason in ``texts``. Its state stays: an unverified
        step keeps its last checkpoint, ``checkpoint_id``, from which the new responsible's session resumes it. A
        running or closed step is refused; the rule refused a step a live session runs before (R54.7)."""
        self._require_live("reassign")
        step = self.step(step_id)
        if step.state not in _REASSIGNABLE:
            allowed = [name for name, (froms, _) in _STEP_EVENTS.items() if step.state in froms]
            raise TransitionNotAllowed("step", step.state.value, "reassign", allowed)
        if not assignment.responsible_changed:
            return []
        before, after = assignment.previous_responsible, assignment.responsible
        step.hold(after)
        step.version += 1
        payload = {
            "from_member": before.member_id if before is not None else None,
            "from_agent": before.agent_id if before is not None else None,
            "to_member": after.member_id if after is not None else None,
            "to_agent": after.agent_id if after is not None else None,
            "to_team": after.team_id if after is not None else None,
            "checkpoint": checkpoint_id if step.state is StepState.UNVERIFIED else None,
        }
        return [self._step_event(step, "step.reassigned", payload, (reason,) if reason is not None else ())]

    def _live_state(self) -> RunState:
        """Blocked while one of its steps is, running otherwise."""
        return RunState.BLOCKED if any(step.state is StepState.BLOCKED for step in self.steps) else RunState.RUNNING

    def _refresh_state(self) -> list[EntryDraft]:
        """A step's change that blocks or unblocks the run moves the run's version too and journals it
        (``run.state_changed``, ADR 0050 decision 4)."""
        target = self._live_state()
        if self.live and target is not self.state:
            before = self.state
            self.state = target
            self.version += 1
            return [self._event("run.state_changed", {"from": before.value, "to": target.value, "reason": None})]
        return []

    def require_approvals(self, step_ids: Sequence[uuid.UUID]) -> None:
        """Steps a decision names must be approved before the run ends done (R28.4)."""
        for step_id in step_ids:
            self.step(step_id).needs_approval = True

    def end(
        self,
        *,
        now: dt.datetime,
        waiting_decisions: int,
        reason: TextField | None,
        by: uuid.UUID | None,
        named_decisions: Sequence[str] = (),
    ) -> list[EntryDraft]:
        """R28.4: done with no pending or running step, no waiting decision and no missing approval; with one of them
        only when a reason is given, and then ended, never done (D423). The run keeps ``by``, who ended it, and the
        reason; the active minutes are recorded against the estimate, and ``run.ended`` names the outcome. A refusal
        names the waiting decisions ``named_decisions`` gives, as the caller wrote each, and counts the others."""
        self._require_live("end")
        open_steps = [
            step.number
            for step in self.steps
            if step.state in (StepState.PENDING, StepState.RUNNING, StepState.BLOCKED)
        ]
        missing = self.missing_approvals()
        forced = bool(open_steps or waiting_decisions or missing)
        if forced and (reason is None or not reason.text.strip()):
            blockers: list[str] = []
            if open_steps:
                blockers.append(f"steps {', '.join(str(n) for n in open_steps)} are open")
            if waiting_decisions:
                waiting = f"{waiting_decisions} decision{'s' if waiting_decisions > 1 else ''} waiting"
                if named_decisions:
                    rest = waiting_decisions - len(named_decisions)
                    waiting += ": " + ", ".join(named_decisions) + (f" and {rest} more" if rest > 0 else "")
                blockers.append(waiting)
            if missing:
                blockers.append(f"{len(missing)} approval{'s' if len(missing) > 1 else ''} missing")
            raise Conflict(
                ProblemType.REASON_REQUIRED,
                f"The run cannot end done: {'; '.join(blockers)}. End it with a reason.",
                extensions={"allowed_transitions": ["end_with_reason"]},
            )
        active = self.active_minutes(now)
        for step in self.steps:
            if step.state is StepState.BLOCKED and step.started_at is not None:
                step.active_minutes = step.elapsed(now)
        self.state = RunState.ENDED if forced else RunState.DONE
        self.ended_at = now
        self.ended_by_member_id = by
        self.end_reason = reason if reason is not None and reason.text.strip() else None
        self.actual_active_minutes = active
        self.version += 1
        return [
            self._event(
                "run.ended",
                {
                    "outcome": self.state.value,
                    "forced": forced,
                    "active_minutes_x10": round(active * 10),
                    "estimate_minutes": self.estimate_minutes,
                },
                (reason,) if reason is not None else (),
            )
        ]

    def orphan(self) -> list[EntryDraft]:
        """Session end orphans a live run; another session of the member can carry it."""
        if not self.live:
            return []
        before = self.state
        self.state = RunState.ORPHANED
        self.version += 1
        return [self._event("run.state_changed", {"from": before.value, "to": "orphaned", "reason": "session_end"})]

    def hand_over(self, *, to_member: uuid.UUID, to_session: uuid.UUID | None) -> list[EntryDraft]:
        """An accepted handoff gives the run to its receiver (R35.6): carried to the session that got the claims, or,
        when the accept gave none, out of the sender's session at once: orphaned until the receiver's next session
        carries it, so the sender's session neither works on it nor orphans it again when it ends."""
        if self.finished:
            raise TransitionNotAllowed("run", self.state.value, "hand_over", [])
        self.owner_member_id = to_member
        if to_session is not None:
            return self.carry(to_session=to_session, via="handoff")
        before = self.state
        self.state = RunState.ORPHANED
        self.version += 1
        carried = self._event("run.carried", {"to_session": None, "via": "handoff"})
        if before is RunState.ORPHANED:
            return [carried]
        return [
            carried,
            self._event("run.state_changed", {"from": before.value, "to": "orphaned", "reason": "handoff"}),
        ]

    def carry(self, *, to_session: uuid.UUID, via: str) -> list[EntryDraft]:
        if self.finished:
            raise TransitionNotAllowed("run", self.state.value, "carry", [])
        before = self.state
        self.session_id = to_session
        self.version += 1
        if before is not RunState.ORPHANED:
            return [self._event("run.carried", {"to_session": to_session, "via": via})]
        self.state = self._live_state()
        return [
            self._event("run.carried", {"to_session": to_session, "via": via}),
            self._event("run.state_changed", {"from": "orphaned", "to": self.state.value, "reason": "carried"}),
        ]


class DecisionState(StrEnum):
    OPEN = "open"
    TAKEN = "taken"
    WITHDRAWN = "withdrawn"


LETTERS = ("A", "B", "C", "D")
ONE_PLACE = "A decision is asked in a run, a project or an initiative."


def asked_in(run_id: uuid.UUID | None, project_id: uuid.UUID | None, initiative_id: uuid.UUID | None) -> None:
    """A decision is asked in a run, a project or an initiative (AC-135): an initiative excludes both others. A run's
    decision is asked in the run's own project, which only the run can tell."""
    if initiative_id is not None and (run_id is not None or project_id is not None):
        raise ValidationFailed(ONE_PLACE, errors=[("/initiative", "with a run or a project")])


@dataclass(slots=True, eq=False)
class Decision(AggregateRoot[uuid.UUID]):
    """2 to 4 options with letters and a recommendation; auto takes it at once, guided waits for its person."""

    org_id: uuid.UUID
    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored aggregate has its id
    question: TextField
    options: tuple[tuple[str, str], ...]
    recommended: str
    mode: RunMode
    created_at: dt.datetime
    run_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None
    initiative_id: uuid.UUID | None = None
    """The initiative it was asked in, with no run and no project; its journal entries go to the initiative's chain."""
    addressee_member_id: uuid.UUID | None = None
    approves_step_ids: tuple[uuid.UUID, ...] = ()
    state: DecisionState = DecisionState.OPEN
    chosen: str | None = None
    automatic: bool = False
    decided_by_member_id: uuid.UUID | None = None
    decided_at: dt.datetime | None = None
    asked_by_session_id: uuid.UUID | None = None
    asked_by_lane_id: uuid.UUID | None = None
    version: int = 1
    due_at: dt.datetime | None = None
    """When the asker needs the answer by; shown and its inbox item's end, never enforced (D748)."""

    @classmethod
    def open(
        cls,
        *,
        org_id: uuid.UUID,
        decision_id: uuid.UUID,
        question: TextField,
        options: Sequence[tuple[str, str]],
        recommended: str,
        mode: RunMode,
        now: dt.datetime,
        run_id: uuid.UUID | None = None,
        project_id: uuid.UUID | None = None,
        addressee_member_id: uuid.UUID | None = None,
        approves_step_ids: tuple[uuid.UUID, ...] = (),
        asked_by_session_id: uuid.UUID | None = None,
        asked_by_lane_id: uuid.UUID | None = None,
        due_at: dt.datetime | None = None,
        initiative_id: uuid.UUID | None = None,
    ) -> tuple[Decision, list[EntryDraft]]:
        asked_in(run_id, project_id, initiative_id)
        letters = [letter for letter, _ in options]
        if not 2 <= len(options) <= 4 or letters != list(LETTERS[: len(options)]):
            raise ValidationFailed("2 to 4 options lettered A, B, C, D in order.", errors=[("/options", "letters")])
        if recommended not in letters:
            raise ValidationFailed("The recommendation is one of the options.", errors=[("/recommended", "unknown")])
        if not 1 <= len(question.text) <= 300 or any(not 1 <= len(text) <= 500 for _, text in options):
            raise ValidationFailed(
                "A question is 1 to 300 characters, an option 1 to 500.", errors=[("/question", "length")]
            )
        if mode is RunMode.GUIDED and addressee_member_id is None:
            raise ValidationFailed(
                "A guided decision names the person who decides.", errors=[("/addressee", "missing")]
            )
        if due_at is not None and not now < due_at <= now + DECISION_DUE_WITHIN:
            raise ValidationFailed(
                "A decision's deadline is after now and at most 366 days away.",
                errors=[("/due_at", "after now, within 366 days")],
            )
        decision = cls(
            org_id=org_id,
            id=decision_id,
            question=question,
            options=tuple(options),
            recommended=recommended,
            mode=mode,
            created_at=now,
            run_id=run_id,
            project_id=project_id,
            initiative_id=initiative_id,
            addressee_member_id=addressee_member_id,
            approves_step_ids=approves_step_ids,
            asked_by_session_id=asked_by_session_id,
            asked_by_lane_id=asked_by_lane_id,
            due_at=due_at,
        )
        opened: dict[str, Any] = {
            "run": run_id,
            "options": len(options),
            "recommended": recommended,
            "mode": mode.value,
            "addressee": addressee_member_id,
        }
        if initiative_id is not None:
            opened["initiative"] = initiative_id
        if due_at is not None:
            opened["due_at"] = due_at
        events = [EntryDraft("decision.opened", "decision", decision_id, opened, (decision.question,))]
        if mode is RunMode.AUTO:
            decision.state = DecisionState.TAKEN
            decision.chosen = recommended
            decision.automatic = True
            decision.decided_at = now
            events.append(
                EntryDraft(
                    "decision.taken", "decision", decision_id, {"chosen": recommended, "automatic": True, "by": None}
                )
            )
        return decision, events

    def decide(self, *, letter: str, by: uuid.UUID, as_person: bool, now: dt.datetime) -> list[EntryDraft]:
        """Guided decisions are answered only by their person, never through a token an agent holds (R37.7, AC-134;
        ``as_person``: the caller's channel is not an agent's); a taken auto decision may be changed by its asker's
        member, or their agent."""
        if letter not in [option for option, _ in self.options]:
            raise ValidationFailed("Choose one of the options.", errors=[("/choice", "unknown")])
        if self.state is DecisionState.WITHDRAWN:
            raise TransitionNotAllowed("decision", self.state.value, "decide", [])
        if self.mode is RunMode.GUIDED and by != self.addressee_member_id:
            raise Forbidden("Only the person this decision waits for answers it.")
        if self.mode is RunMode.AUTO and by != self.question.author_member_id:
            raise Forbidden("Only the member whose agent asked changes an automatic decision.")
        if self.mode is RunMode.GUIDED and not as_person:
            raise PersonRequired(
                "A guided decision is answered only by its person, never by an agent (R37.7).", console_path="/inbox"
            )
        if self.state is DecisionState.TAKEN:
            if self.chosen == letter:
                return []
            before = self.chosen
            self.chosen = letter
            self.automatic = False
            self.decided_by_member_id = by
            self.decided_at = now
            self.version += 1
            return [EntryDraft("decision.changed", "decision", self.id, {"from": before, "to": letter})]
        self.state = DecisionState.TAKEN
        self.chosen = letter
        self.decided_by_member_id = by
        self.decided_at = now
        self.version += 1
        return [EntryDraft("decision.taken", "decision", self.id, {"chosen": letter, "automatic": False, "by": by})]

    def withdraw(self, reason: TextField) -> list[EntryDraft]:
        """Only an open decision is withdrawn, with a reason of 10 to 2,000 characters."""
        if self.state is not DecisionState.OPEN:
            raise TransitionNotAllowed(
                "decision", self.state.value, "withdraw", ["decide"] if self.state is DecisionState.TAKEN else []
            )
        if not 10 <= len(reason.text.strip()) <= 2000:
            raise ValidationFailed("A reason of 10 to 2,000 characters.", slug=ProblemType.REASON_REQUIRED)
        self.state = DecisionState.WITHDRAWN
        self.version += 1
        return [EntryDraft("decision.withdrawn", "decision", self.id, {}, (reason,))]

    @property
    def waiting(self) -> bool:
        return self.state is DecisionState.OPEN


@dataclass(slots=True, eq=False)
class RunMessage(AggregateRoot[uuid.UUID]):
    org_id: uuid.UUID
    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored aggregate has its id
    run_id: uuid.UUID
    kind: str
    text: TextField
    created_at: dt.datetime
    from_session_id: uuid.UUID | None = None
    from_lane_id: uuid.UUID | None = None
    from_member_id: uuid.UUID | None = None
    to_lane_id: uuid.UUID | None = None
    to_member_id: uuid.UUID | None = None
    in_reply_to: uuid.UUID | None = None
    acknowledged_at: dt.datetime | None = None

    @classmethod
    def send(
        cls,
        *,
        org_id: uuid.UUID,
        message_id: uuid.UUID,
        run_id: uuid.UUID,
        kind: str,
        text: TextField,
        now: dt.datetime,
        from_session_id: uuid.UUID | None,
        from_lane_id: uuid.UUID | None,
        from_member_id: uuid.UUID | None,
        to_lane_id: uuid.UUID | None = None,
        to_member_id: uuid.UUID | None = None,
        in_reply_to: uuid.UUID | None = None,
    ) -> tuple[RunMessage, EntryDraft]:
        if kind not in ("question", "answer", "notice"):
            raise ValidationFailed("kind is question, answer or notice.", errors=[("/kind", "unknown")])
        if not 1 <= len(text.text) <= 65_536:
            raise ValidationFailed("A message is 1 to 65,536 characters.", errors=[("/text", "length")])
        field_ = text
        message = cls(
            org_id,
            message_id,
            run_id,
            kind,
            field_,
            now,
            from_session_id,
            from_lane_id,
            from_member_id,
            to_lane_id,
            to_member_id,
            in_reply_to,
        )
        event = EntryDraft(
            "message.sent",
            "message",
            message_id,
            {"run": run_id, "kind": kind, "to_lane": to_lane_id, "to_member": to_member_id},
            (field_,),
        )
        return message, event

    def acknowledge(self, now: dt.datetime) -> list[EntryDraft]:
        if self.acknowledged_at is not None:
            return []
        self.acknowledged_at = now
        return [
            EntryDraft(
                "message.acknowledged",
                "message",
                self.id,
                {"run": self.run_id, "kind": self.kind, "to_lane": self.to_lane_id, "to_member": self.to_member_id},
            )
        ]


NOTICE_KINDS = (
    "granted_from_queue", "claim_lost", "broken", "lease_warning", "max_hold_warning", "handoff", "request", "decision",
    "lesson", "conflict_after_outage", "policy_changed", "message", "conflict_observed", "claim_overlap",
)  # fmt: skip


@dataclass(frozen=True, slots=True)
class Notice(ValueObject):
    """A pending notice, returned once in the session's next hook answer or MCP tool answer (ADR 0007). ``facts``:
    what a notice that names people keeps instead of its text, ids and the resource as a person reads it, so an
    erasure leaves no name behind (D812); its ``summary`` is empty until it is rendered, when it is taken."""

    org_id: uuid.UUID
    id: uuid.UUID
    session_id: uuid.UUID
    kind: str
    summary: str
    created_at: dt.datetime
    ref: str | None = None
    facts: Mapping[str, str] | None = field(default=None, hash=False)

    def __post_init__(self) -> None:
        if self.kind not in NOTICE_KINDS:
            raise ValueError(f"unknown notice kind {self.kind}")
        if len(self.summary) > 300:
            raise ValueError("a notice summary is at most 300 characters")
