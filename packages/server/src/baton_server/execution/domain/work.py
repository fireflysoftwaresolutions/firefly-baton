"""Activities, progress runs with their steps, decisions, run messages and session notices (R28, R37.7)."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Final

from pyfly.domain import AggregateRoot, Entity, ValueObject

from baton_protocol.problems import ProblemType
from baton_server.shared.kernel.assignment import Assignment, Holder
from baton_server.shared.kernel.errors import Conflict, Forbidden, NotFound, TransitionNotAllowed, ValidationFailed
from baton_server.shared.kernel.events import EntryDraft, TextField

MAX_STEPS = 500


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
        activity = cls(org_id, activity_id, session_id, item_id, name, now, lane_id, step_id, resumed_at=now)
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
            self.paused_at = None
        if target in (ActivityState.SUCCEEDED, ActivityState.FAILED, ActivityState.ABANDONED):
            self.ended_at = now
        return self._event(type_, target.value if type_ == "activity.ended" else None)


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
    active_minutes: float | None = None
    version: int = 1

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


class RunState(StrEnum):
    RUNNING = "running"
    BLOCKED = "blocked"
    DONE = "done"
    ORPHANED = "orphaned"


class RunMode(StrEnum):
    AUTO = "auto"
    GUIDED = "guided"


@dataclass(slots=True, eq=False)
class ProgressRun(AggregateRoot[uuid.UUID]):
    """A goal with its steps (R28): each step closes only with evidence and after its dependencies, and the run ends
    done only when nothing is open, unless the end gives a reason. Every run and step entry carries ``after``, the
    verified state of its subject (events.md, ADR 0035)."""

    org_id: uuid.UUID
    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored aggregate has its id
    session_id: uuid.UUID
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
    ) -> tuple[ProgressRun, list[EntryDraft]]:
        """The run at version 1 with its first steps; ``run.started`` names how many and the calibration shown.
        ``goal`` is the stored text the run and its entry both reference."""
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
        )
        added = run._append_steps(steps)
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
            },
            (run.goal,),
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
            "outcome": None,
            "assignee_member": step.assignee_member_id,
            "assignee_agent": step.assignee_agent_id,
            "definition_key": None,
            "instance": None,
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

    def _append_steps(self, steps: Sequence[Step]) -> list[EntryDraft]:
        """Steps are numbered in order; a dependency names an earlier step (no cycles, no forward references)."""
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
            step.accountable_member_id = step.accountable_member_id or self.owner_member_id
            self.steps.append(step)
            known.add(number)
            events.append(
                self._step_event(
                    step,
                    "step.added",
                    {
                        "run": self.id,
                        "number": number,
                        "kind_of_work": step.kind_of_work,
                        "estimate_minutes": step.estimate_minutes,
                        "depends_on": list(step.depends_on),
                    },
                )
            )
        return events

    def add_steps(self, steps: Sequence[Step]) -> list[EntryDraft]:
        self._require_live("add_steps")
        events = self._append_steps(steps)
        self.version += 1
        return events

    def accountable_of(self, step: Step) -> uuid.UUID:
        """The one person a step answers to: its own, else the run's owner, as steps from before the roles read
        (R28.11)."""
        return step.accountable_member_id or self.owner_member_id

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
        self.version += 1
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
        self.version += 1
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
    ) -> list[EntryDraft]:
        """R28.2, R28.3: close only with evidence and after the dependencies; skip and reopen need a reason; a
        reopened step flags its closed dependents for a recheck (R28.5)."""
        self._require_live(event)
        step = self.step(step_id)
        if event not in _STEP_EVENTS:
            raise ValidationFailed("Unknown step event.", errors=[("/event", "unknown")])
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
            step.closed_at = now
        if event == "skip":
            step.skip_reason = reason
        flagged: list[uuid.UUID] = []
        if event == "reopen":
            step.evidence = None
            step.closed_at = None
            step.approved = False
            step.started_at = now
            flagged = self._flag_dependents(step.number)
        if event == "start":
            step.started_at = now
        before = step.state
        step.state = target
        if target is StepState.DONE:
            step.needs_recheck = False
        step.version += 1
        self.version += 1
        texts = tuple(item for item in (text, reason) if item is not None)
        events = [
            self._step_event(
                step,
                "step.transitioned",
                {
                    "from": before.value,
                    "to": target.value,
                    "glyph": glyph if event in ("close", "unverify") else None,
                    "results": list(results),
                    "flagged_for_recheck": flagged,
                },
                texts,
            )
        ]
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

    def _refresh_state(self) -> list[EntryDraft]:
        blocked = any(step.state is StepState.BLOCKED for step in self.steps)
        target = RunState.BLOCKED if blocked else RunState.RUNNING
        if self.live and target is not self.state:
            before = self.state
            self.state = target
            return [self._event("run.state_changed", {"from": before.value, "to": target.value, "reason": None})]
        return []

    def require_approvals(self, step_ids: Sequence[uuid.UUID]) -> None:
        """Steps a decision names must be approved before the run ends done (R28.4)."""
        for step_id in step_ids:
            self.step(step_id).needs_approval = True

    def approve_step(self, step_id: uuid.UUID) -> None:
        step = self.step(step_id)
        if not step.state.closed:
            raise TransitionNotAllowed("step", step.state.value, "approve", ["close"])
        step.approved = True
        step.version += 1

    def end(self, *, now: dt.datetime, waiting_decisions: int, reason: TextField | None) -> list[EntryDraft]:
        """R28.4: done only with no pending or running step, no waiting decision and no missing approval, unless a
        reason is given; the active minutes are recorded against the estimate."""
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
                blockers.append(f"{waiting_decisions} decision{'s' if waiting_decisions > 1 else ''} waiting")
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
        self.state = RunState.DONE
        self.ended_at = now
        self.actual_active_minutes = active
        self.version += 1
        return [
            self._event(
                "run.ended",
                {
                    "outcome": "done",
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
        if self.state is RunState.DONE:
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
        if self.state is RunState.DONE:
            raise TransitionNotAllowed("run", self.state.value, "carry", [])
        before = self.state
        self.session_id = to_session
        self.version += 1
        if before is not RunState.ORPHANED:
            return [self._event("run.carried", {"to_session": to_session, "via": via})]
        self.state = RunState.RUNNING
        self._refresh_state()
        return [
            self._event("run.carried", {"to_session": to_session, "via": via}),
            self._event("run.state_changed", {"from": "orphaned", "to": self.state.value, "reason": "carried"}),
        ]


class DecisionState(StrEnum):
    OPEN = "open"
    TAKEN = "taken"
    WITHDRAWN = "withdrawn"


LETTERS = ("A", "B", "C", "D")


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
        author_member_id: uuid.UUID | None,
        run_id: uuid.UUID | None = None,
        project_id: uuid.UUID | None = None,
        addressee_member_id: uuid.UUID | None = None,
        approves_step_ids: tuple[uuid.UUID, ...] = (),
        asked_by_session_id: uuid.UUID | None = None,
        asked_by_lane_id: uuid.UUID | None = None,
    ) -> tuple[Decision, list[EntryDraft]]:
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
            addressee_member_id=addressee_member_id,
            approves_step_ids=approves_step_ids,
            asked_by_session_id=asked_by_session_id,
            asked_by_lane_id=asked_by_lane_id,
        )
        events = [
            EntryDraft(
                "decision.opened",
                "decision",
                decision_id,
                {
                    "run": run_id,
                    "options": len(options),
                    "recommended": recommended,
                    "mode": mode.value,
                    "addressee": addressee_member_id,
                },
                (decision.question,),
            )
        ]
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

    def decide(self, *, letter: str, by: uuid.UUID, now: dt.datetime) -> list[EntryDraft]:
        """Guided decisions are answered only by their person (R37.7); a taken auto decision may be changed."""
        if letter not in [option for option, _ in self.options]:
            raise ValidationFailed("Choose one of the options.", errors=[("/choice", "unknown")])
        if self.state is DecisionState.WITHDRAWN:
            raise TransitionNotAllowed("decision", self.state.value, "decide", [])
        if self.mode is RunMode.GUIDED and by != self.addressee_member_id:
            raise Forbidden("Only the person this decision waits for answers it.")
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
    "lesson", "conflict_after_outage", "policy_changed", "message",
)  # fmt: skip


@dataclass(frozen=True, slots=True)
class Notice(ValueObject):
    """A pending notice, returned once in the session's next hook answer or MCP tool answer (ADR 0007)."""

    org_id: uuid.UUID
    id: uuid.UUID
    session_id: uuid.UUID
    kind: str
    summary: str
    created_at: dt.datetime
    ref: str | None = None

    def __post_init__(self) -> None:
        if self.kind not in NOTICE_KINDS:
            raise ValueError(f"unknown notice kind {self.kind}")
        if len(self.summary) > 300:
            raise ValueError("a notice summary is at most 300 characters")
