"""Activities, progress runs with their steps, decisions, run messages and session notices (R28, R37.7)."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum

from baton_protocol.problems import ProblemType
from baton_server.shared.kernel.errors import Conflict, Forbidden, TransitionNotAllowed, ValidationFailed
from baton_server.shared.kernel.events import DomainEvent, TextField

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


@dataclass(slots=True)
class Activity:
    """One session's work inside a work item; running or paused only while its session is live."""

    org_id: uuid.UUID
    id: uuid.UUID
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
    ) -> tuple[Activity, DomainEvent]:
        name = " ".join(title.split())
        if not 1 <= len(name) <= 200:
            raise ValidationFailed("An activity title is 1 to 200 characters.", errors=[("/title", "length")])
        activity = cls(org_id, activity_id, session_id, item_id, name, now, lane_id, step_id, resumed_at=now)
        return activity, activity._event("activity.started", None)

    def _event(self, type_: str, outcome: str | None) -> DomainEvent:
        return DomainEvent(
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

    def transition(self, event: str, now: dt.datetime) -> DomainEvent:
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


@dataclass(frozen=True, slots=True)
class Evidence:
    glyph: str
    text: TextField | None
    results: tuple[uuid.UUID, ...]


@dataclass(slots=True)
class Step:
    id: uuid.UUID
    number: int
    name: str
    kind_of_work: str | None = None
    estimate_minutes: int | None = None
    depends_on: tuple[int, ...] = ()
    state: StepState = StepState.PENDING
    assignee_member_id: uuid.UUID | None = None
    assignee_agent_id: uuid.UUID | None = None
    assignee_lane_id: uuid.UUID | None = None
    scope_patterns: tuple[str, ...] = ()
    evidence: Evidence | None = None
    skip_reason: TextField | None = None
    needs_recheck: bool = False
    needs_approval: bool = False
    approved: bool = False
    started_at: dt.datetime | None = None
    closed_at: dt.datetime | None = None
    version: int = 1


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


@dataclass(slots=True)
class ProgressRun:
    org_id: uuid.UUID
    id: uuid.UUID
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
    version: int = 1

    @classmethod
    def start(
        cls,
        *,
        org_id: uuid.UUID,
        run_id: uuid.UUID,
        session_id: uuid.UUID,
        owner_member_id: uuid.UUID,
        goal: str,
        now: dt.datetime,
        project_id: uuid.UUID | None = None,
        mode: RunMode = RunMode.AUTO,
        kind_of_work: str | None = None,
        estimate_minutes: int | None = None,
    ) -> tuple[ProgressRun, DomainEvent]:
        if not 1 <= len(goal) <= 2000:
            raise ValidationFailed("A goal is 1 to 2,000 characters.", errors=[("/goal", "length")])
        run = cls(
            org_id=org_id,
            id=run_id,
            session_id=session_id,
            owner_member_id=owner_member_id,
            goal=TextField("goal", goal, owner_member_id),
            started_at=now,
            project_id=project_id,
            mode=mode,
            kind_of_work=kind_of_work,
            estimate_minutes=estimate_minutes,
        )
        event = DomainEvent(
            "run.started",
            "run",
            run_id,
            {"mode": mode.value, "estimate_minutes": estimate_minutes, "steps": 0, "calibration_ratio_permille": None},
            (run.goal,),
        )
        return run, event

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
        from baton_server.shared.kernel.errors import NotFound

        raise NotFound("step")

    def add_steps(self, steps: Sequence[Step]) -> list[DomainEvent]:
        """Steps are numbered in order; a dependency names an earlier or a new step (no cycles, no forward gaps)."""
        self._require_live("add_steps")
        if len(self.steps) + len(steps) > MAX_STEPS:
            raise ValidationFailed("A run has at most 500 steps.", errors=[("/steps", "too many")])
        known = {step.number for step in self.steps}
        events: list[DomainEvent] = []
        for step in steps:
            number = len(self.steps) + 1
            if step.number != number:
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
            self.steps.append(step)
            known.add(number)
            events.append(
                DomainEvent(
                    "step.added",
                    "step",
                    step.id,
                    {
                        "run": self.id,
                        "number": number,
                        "kind_of_work": step.kind_of_work,
                        "estimate_minutes": step.estimate_minutes,
                        "depends_on": list(step.depends_on),
                    },
                )
            )
        self.version += 1
        return events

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
    ) -> list[DomainEvent]:
        """R28.2, R28.3: close only with evidence and after the dependencies; skip and reopen need a reason; a
        reopened step flags its closed dependents for a recheck."""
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
            step.closed_at = now
        if event in ("skip", "reopen"):
            if reason is None or not reason.text.strip():
                raise ValidationFailed("A reason is required.", slug=ProblemType.REASON_REQUIRED)
            if event == "skip":
                step.skip_reason = reason
                step.closed_at = now
        flagged: list[uuid.UUID] = []
        if event == "reopen":
            step.evidence = None
            step.closed_at = None
            step.approved = False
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
            DomainEvent(
                "step.transitioned",
                "step",
                step.id,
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

    def _refresh_state(self) -> list[DomainEvent]:
        blocked = any(step.state is StepState.BLOCKED for step in self.steps)
        target = RunState.BLOCKED if blocked else RunState.RUNNING
        if self.live and target is not self.state:
            before = self.state
            self.state = target
            return [
                DomainEvent(
                    "run.state_changed", "run", self.id, {"from": before.value, "to": target.value, "reason": None}
                )
            ]
        return []

    def approve_step(self, step_id: uuid.UUID) -> None:
        step = self.step(step_id)
        if not step.state.closed:
            raise TransitionNotAllowed("step", step.state.value, "approve", ["close"])
        step.approved = True
        step.version += 1

    def missing_approvals(self) -> list[uuid.UUID]:
        return [step.id for step in self.steps if step.needs_approval and not step.approved]

    def end(
        self, *, now: dt.datetime, waiting_decisions: int, reason: TextField | None, active_minutes: float
    ) -> list[DomainEvent]:
        """R28.4: done only with no pending or running step, no waiting decision and no missing approval, unless a
        reason is given."""
        self._require_live("end")
        open_steps = [
            step.number
            for step in self.steps
            if step.state in (StepState.PENDING, StepState.RUNNING, StepState.BLOCKED)
        ]
        forced = bool(open_steps or waiting_decisions or self.missing_approvals())
        if forced and (reason is None or not reason.text.strip()):
            raise Conflict(
                ProblemType.REASON_REQUIRED,
                "The run has open steps, waiting decisions or missing approvals; end it with a reason.",
                extensions={"allowed_transitions": ["end_with_reason"]},
            )
        self.state = RunState.DONE
        self.ended_at = now
        self.version += 1
        return [
            DomainEvent(
                "run.ended",
                "run",
                self.id,
                {
                    "outcome": "done",
                    "forced": forced,
                    "active_minutes_x10": round(active_minutes * 10),
                    "estimate_minutes": self.estimate_minutes,
                },
                (reason,) if reason is not None else (),
            )
        ]

    def orphan(self) -> list[DomainEvent]:
        """Session end orphans a live run; another session of the member can carry it."""
        if not self.live:
            return []
        before = self.state
        self.state = RunState.ORPHANED
        self.version += 1
        return [
            DomainEvent(
                "run.state_changed", "run", self.id, {"from": before.value, "to": "orphaned", "reason": "session_end"}
            )
        ]

    def carry(self, *, to_session: uuid.UUID, via: str) -> list[DomainEvent]:
        if self.state is RunState.DONE:
            raise TransitionNotAllowed("run", self.state.value, "carry", [])
        before = self.state
        self.session_id = to_session
        events = [DomainEvent("run.carried", "run", self.id, {"to_session": to_session, "via": via})]
        if before is RunState.ORPHANED:
            self.state = RunState.RUNNING
            events.extend(self._refresh_state())
            events.insert(
                1,
                DomainEvent(
                    "run.state_changed",
                    "run",
                    self.id,
                    {"from": "orphaned", "to": self.state.value, "reason": "carried"},
                ),
            )
        self.version += 1
        return events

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


class DecisionState(StrEnum):
    OPEN = "open"
    TAKEN = "taken"
    WITHDRAWN = "withdrawn"


LETTERS = ("A", "B", "C", "D")


@dataclass(slots=True)
class Decision:
    """2 to 4 options with letters and a recommendation; auto takes it at once, guided waits for its person."""

    org_id: uuid.UUID
    id: uuid.UUID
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
        question: str,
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
    ) -> tuple[Decision, list[DomainEvent]]:
        letters = [letter for letter, _ in options]
        if not 2 <= len(options) <= 4 or letters != list(LETTERS[: len(options)]):
            raise ValidationFailed("2 to 4 options lettered A, B, C, D in order.", errors=[("/options", "letters")])
        if recommended not in letters:
            raise ValidationFailed("The recommendation is one of the options.", errors=[("/recommended", "unknown")])
        if not 1 <= len(question) <= 300 or any(not 1 <= len(text) <= 500 for _, text in options):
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
            question=TextField("question", question, author_member_id),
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
            DomainEvent(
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
                DomainEvent(
                    "decision.taken", "decision", decision_id, {"chosen": recommended, "automatic": True, "by": None}
                )
            )
        return decision, events

    def decide(self, *, letter: str, by: uuid.UUID, now: dt.datetime) -> list[DomainEvent]:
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
            return [DomainEvent("decision.changed", "decision", self.id, {"from": before, "to": letter})]
        self.state = DecisionState.TAKEN
        self.chosen = letter
        self.decided_by_member_id = by
        self.decided_at = now
        self.version += 1
        return [DomainEvent("decision.taken", "decision", self.id, {"chosen": letter, "automatic": False, "by": by})]

    def withdraw(self) -> list[DomainEvent]:
        if self.state is not DecisionState.OPEN:
            raise TransitionNotAllowed(
                "decision", self.state.value, "withdraw", ["decide"] if self.state is DecisionState.TAKEN else []
            )
        self.state = DecisionState.WITHDRAWN
        self.version += 1
        return [DomainEvent("decision.withdrawn", "decision", self.id, {})]

    @property
    def waiting(self) -> bool:
        return self.state is DecisionState.OPEN


@dataclass(slots=True)
class RunMessage:
    org_id: uuid.UUID
    id: uuid.UUID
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
        text: str,
        now: dt.datetime,
        from_session_id: uuid.UUID | None,
        from_lane_id: uuid.UUID | None,
        from_member_id: uuid.UUID | None,
        to_lane_id: uuid.UUID | None = None,
        to_member_id: uuid.UUID | None = None,
        in_reply_to: uuid.UUID | None = None,
    ) -> tuple[RunMessage, DomainEvent]:
        if kind not in ("question", "answer", "notice"):
            raise ValidationFailed("kind is question, answer or notice.", errors=[("/kind", "unknown")])
        if not 1 <= len(text) <= 65_536:
            raise ValidationFailed("A message is 1 to 65,536 characters.", errors=[("/text", "length")])
        field_ = TextField("message", text, from_member_id)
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
        event = DomainEvent(
            "message.sent",
            "message",
            message_id,
            {"run": run_id, "kind": kind, "to_lane": to_lane_id, "to_member": to_member_id},
            (field_,),
        )
        return message, event

    def acknowledge(self, now: dt.datetime) -> list[DomainEvent]:
        if self.acknowledged_at is not None:
            return []
        self.acknowledged_at = now
        return [
            DomainEvent(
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
class Notice:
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
