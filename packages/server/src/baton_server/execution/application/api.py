"""The execution context's published interface (layout.md rule 3), in the caller's unit of work, and its reactions
to identity and coordination facts.

The ledger reads sessions, activities, steps and runs through it (its ``Execution`` and ``ExecutionNodes`` ports),
the knowledge context the session behind a briefing and the live sessions and recent decisions it lists, and every
context the references of sessions and lanes its records name. Reactions run inside the transaction that published
the fact: a holder notice queues a session notice; a revoked device or token and a deactivated member end their
sessions (P13).
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from pyfly.container import service
from pyfly.context.events import app_event_listener

from baton_protocol.ids import encode
from baton_server.coordination.domain.events import HolderNotice
from baton_server.execution.application.commands import (
    ResolveSession,
    StartLane,
    TouchSession,
)
from baton_server.execution.application.imports import SessionLogImports
from baton_server.execution.application.notices import QUEUE_GRANT, observed_text, queue_grant_text
from baton_server.execution.application.playbooks import PlaybookRuns
from baton_server.execution.application.ports import (
    ActivityRepository,
    AgentSessionStarts,
    DecisionRepository,
    IdentityGateway,
    InboxGateway,
    ItemRuns,
    LaneRepository,
    MemberSessions,
    PlannedWork,
    PlanRuns,
    RunningSteps,
    RunPlans,
    RunRepository,
    SessionFilter,
    SessionLogRepository,
    SessionProject,
    SessionRepository,
    StatusRepository,
    UnverifiedStep,
    UnverifiedSteps,
)
from baton_server.execution.application.procedures import Procedures
from baton_server.execution.application.runs import RunService
from baton_server.execution.application.sessions import (
    VISIBLE_AFTER_END,
    SessionService,
    SessionStartRequest,
    StartedSession,
    sees,
    sees_run,
)
from baton_server.execution.application.views import Representations, present, run_step_ref, session_ref
from baton_server.execution.domain.sessions import (
    EndReason,
    Lane,
    LaneOutcome,
    Liveness,
    PartKind,
    Session,
    SessionEnded,
    SessionLogLine,
    SessionState,
    StatusBlock,
    WorkPlace,
    surface_of,
)
from baton_server.execution.domain.work import (
    Activity,
    ActivityState,
    Decision,
    Notice,
    ProgressRun,
    RunMessage,
    RunMode,
    RunState,
    Step,
    StepState,
)
from baton_server.identity.domain.events import (
    DeviceCompromised,
    DeviceRevoked,
    SessionTokensRevoked,
)
from baton_server.inbox.domain.events import StepApprovalAnswered
from baton_server.journal.application.api import AsOf
from baton_server.portfolio.domain.events import ProjectAccessChanged
from baton_server.shared.kernel.assignment import DIRECT_HOST, Assignment, Holder, HolderKind
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import NotFound, ValidationFailed
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import OrgRole, Principal
from baton_server.shared.kernel.text import sanitize_inline

__all__ = [
    "Activity",
    "ActivityState",
    "Decision",
    "EndReason",
    "ExecutionApi",
    "Lane",
    "LaneOutcome",
    "Liveness",
    "NodeView",
    "Notice",
    "NoticeWindow",
    "OwnSession",
    "OwnSessionFacts",
    "PartKind",
    "PlannedWork",
    "ProgressRun",
    "ResolveSession",
    "RunMessage",
    "RunMode",
    "Session",
    "SessionEnded",
    "SessionFilter",
    "SessionHistorySubject",
    "SessionProject",
    "SessionRefFacts",
    "SessionService",
    "SessionStartRequest",
    "SessionState",
    "StartLane",
    "StartedSession",
    "StatusBlock",
    "Step",
    "StepSite",
    "TouchSession",
    "WorkPlace",
    "observed_text",
    "surface_of",
]


def _at(moment: dt.datetime | None) -> str:
    """A time as baton's answers write it, "16:10 UTC"."""
    return moment.astimezone(dt.UTC).strftime("%H:%M UTC") if moment is not None else "soon"


def _on(fact: HolderNotice) -> str:
    """ " on src/api/**": the claim's resource, cleaned into its fixed slot; nothing when the notice names none."""
    return f" on {sanitize_inline(fact.resource)}" if fact.resource else ""


def connector_lease_warning(fact: HolderNotice) -> str:
    """The inbox entry of a connector claim's lease warning, with the end it warns of (ADR 0040 decision 4, AC-270)."""
    return (
        f"Your chat session's claim{_on(fact)} runs out at {_at(fact.ends_at)}, in 10 minutes, unless the session "
        "calls baton again; ask your agent to renew it if you are still working on it."
    )


def max_hold_warning(fact: HolderNotice) -> str:
    """The session's warning 10 minutes before its claim's maximum hold, with the end it warns of as the hook answers
    write times (R4.6, AC-18); without that end, the warning says only that the hold is near."""
    if fact.ends_at is None:
        return _NOTICE_TEXT["max_hold_warning"][1]
    return f"baton: claim{_on(fact)} ends at {fact.ends_at.astimezone(dt.UTC):%H:%M} (maximum hold)"


BROKEN_BY_SOMEONE = "A maintainer"
"""Who broke a claim in its inbox entry when baton cannot name the breaker (claims.md P9)."""

_NOTICE_TEXT = {
    "granted_from_queue": ("granted_from_queue", "baton: your waiting claim was granted from the queue"),
    "expired": ("claim_lost", "baton: one of your claims expired"),
    "broken": ("broken", "baton: a maintainer broke one of your claims"),
    "lease_warning": ("lease_warning", "baton: one of your claims runs out soon; keep working to renew it"),
    "max_hold_warning": ("max_hold_warning", "baton: one of your claims reaches its maximum hold in 10 minutes"),
    "lapsed": ("claim_lost", "baton: a claim parked for you lapsed"),
}


LIVE_READ = 50
"""Other live sessions the briefing reads before it leaves out the idle direct ones and keeps its first few."""
DIRECT_COUNTED = 1000
"""The live direct sessions of a project (people in a terminal) the briefing's count checks by getPresence's rule
when more sessions are live than it reads."""


@dataclass(frozen=True, slots=True)
class SessionRefFacts:
    """A session's ``SessionRef`` body and who it acted for, so an attribution that kept only the session can name
    its agent and device."""

    body: dict[str, Any]
    member_id: uuid.UUID | None
    agent_id: uuid.UUID
    device_id: uuid.UUID | None


@dataclass(frozen=True, slots=True)
class OwnSession:
    """The caller's own session as a record that names it needs it (a result, a check)."""

    session_id: uuid.UUID
    member_id: uuid.UUID | None
    agent_id: uuid.UUID
    device_id: uuid.UUID | None
    project_id: uuid.UUID | None


@dataclass(frozen=True, slots=True)
class SessionHistorySubject:
    """Whose history a session is, and whether the caller may list it without a history reason (D51): it is live or
    ended within the last 24 hours, and the caller is an admin or auditor or may see its project."""

    member_id: uuid.UUID | None
    listable: bool


@dataclass(frozen=True, slots=True)
class OwnSessionFacts:
    id: uuid.UUID
    member_id: uuid.UUID | None
    project_id: uuid.UUID | None
    branch: str | None
    live: bool


@dataclass(frozen=True, slots=True)
class NoticeWindow:
    """The changes a session's briefing shows its agent (ADR 0057 decision 3): those recorded after ``since``, the
    start of that agent's previous session, and up to ``until``, this session's start."""

    agent_id: uuid.UUID
    since: dt.datetime
    until: dt.datetime


@dataclass(frozen=True, slots=True)
class StepSite:
    """Where an activity or a step belongs: its project and item, and the kind of work of its step."""

    project_id: uuid.UUID | None
    item_id: uuid.UUID | None
    kind_of_work: str | None = None
    activity_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class NodeView:
    """What a trace or a reference shows of an execution record."""

    label: str
    state: str
    project_id: uuid.UUID | None
    member_id: uuid.UUID | None
    agent_id: uuid.UUID | None
    at: dt.datetime
    ended_at: dt.datetime | None = None


@dataclass(frozen=True, slots=True)
class PersonNow:
    """What the team view shows of one person now (R31.6): the running steps they or one of their agents are
    responsible for, by id, and each of their agents' live sessions as ``SessionRef`` bodies (agents without a live
    session are absent). Never measured time (R36.1)."""

    member_id: uuid.UUID
    steps_running: tuple[uuid.UUID, ...] = ()
    sessions_by_agent: Mapping[uuid.UUID, tuple[dict[str, Any], ...]] = field(
        default_factory=dict[uuid.UUID, tuple[dict[str, Any], ...]]
    )


@dataclass(frozen=True, slots=True)
class PlanStep:
    """One step of a plan's runs as work's plans read it (who does what, distributions, ADR 0044)."""

    run_id: uuid.UUID
    item_id: uuid.UUID | None
    step_id: uuid.UUID
    number: int
    name: str
    state: str
    kind_of_work: str | None
    estimate_minutes: int | None
    version: int
    responsible: Holder | None
    accountable: uuid.UUID | None
    consulted: frozenset[Holder]
    informed: frozenset[Holder]
    project_id: uuid.UUID | None
    plan_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class PlanWork:
    """A plan's steps, and the ids of its runs in any state (runs with no step included)."""

    steps: tuple[PlanStep, ...]
    run_ids: tuple[uuid.UUID, ...]


@dataclass(frozen=True, slots=True)
class OpenStep:
    """An open step a person is responsible for (the hand-over preview, R59.4)."""

    step_id: uuid.UUID
    run_id: uuid.UUID
    name: str
    member_id: uuid.UUID


_OPEN_STEPS = (StepState.PENDING, StepState.RUNNING, StepState.BLOCKED, StepState.UNVERIFIED)
_IN_FLIGHT = (RunState.RUNNING.value, RunState.BLOCKED.value)


@service
class ExecutionApi:
    def __init__(
        self,
        sessions: SessionService,
        runs: RunService,
        session_rows: SessionRepository,
        lanes: LaneRepository,
        activities: ActivityRepository,
        run_rows: RunRepository,
        decisions: DecisionRepository,
        statuses: StatusRepository,
        session_log: SessionLogRepository,
        views: Representations,
        clock: DatabaseClock,
        imports: SessionLogImports | None = None,
        inbox: InboxGateway | None = None,
        member_sessions: MemberSessions | None = None,
        running_steps: RunningSteps | None = None,
        plan_runs: PlanRuns | None = None,
        identity: IdentityGateway | None = None,
        item_runs: ItemRuns | None = None,
        playbooks: PlaybookRuns | None = None,
        unverified: UnverifiedSteps | None = None,
        procedures: Procedures | None = None,
        agent_starts: AgentSessionStarts | None = None,
        run_plans: RunPlans | None = None,
    ) -> None:
        self._agent_starts = agent_starts
        self._run_plans = run_plans
        self._unverified = unverified
        self._procedures = procedures
        self._playbooks = playbooks
        self._plan_runs = plan_runs
        self._identity = identity
        self._item_runs = item_runs
        self._imports = imports
        self._inbox = inbox
        self._member_sessions = member_sessions
        self._running_steps = running_steps
        self._statuses = statuses
        self._session_log = session_log
        self.sessions = sessions
        self.runs = runs
        self._session_rows = session_rows
        self._lanes = lanes
        self._activities = activities
        self._run_rows = run_rows
        self._decisions = decisions
        self._views = views
        self._clock = clock

    # -- reactions -----------------------------------------------------------------------------------------------

    @app_event_listener
    async def on_holder_notice(self, fact: HolderNotice) -> None:
        kind_text = _NOTICE_TEXT.get(fact.kind)
        if kind_text is None:
            return
        if fact.session_id is not None:
            ref = encode("clm", fact.claim_id)
            if fact.kind == QUEUE_GRANT and fact.resource:  # what it now holds, worded when taken (AC-51, D812)
                await self.sessions.add_notice_facts(
                    fact.org_id, fact.session_id, QUEUE_GRANT, {"resource": fact.resource}, ref
                )
            else:
                summary = max_hold_warning(fact) if fact.kind == "max_hold_warning" else kind_text[1]
                await self.sessions.add_notice(fact.org_id, fact.session_id, kind_text[0], summary, ref)
        summary = await self._inbox_summary(fact)
        if summary is not None and fact.member_id is not None and self._inbox is not None:
            await self._inbox.notify(
                fact.org_id,
                member_ids=[fact.member_id],
                kind="break" if fact.kind == "broken" else "notice",
                ref_type="claim",
                ref_id=encode("clm", fact.claim_id),
                summary=summary,
                project_id=fact.project_id,
                reason=fact.reason if fact.kind == "broken" else None,
                reason_author_member_id=fact.by_member_id if fact.kind == "broken" else None,
            )

    async def _inbox_summary(self, fact: HolderNotice) -> str | None:
        """The holder's member hears in the inbox too, as well as in the session's next answer, of a break (claims.md
        P9; a parked claim has no session, so the inbox is where its receiver hears), of a connector claim's own
        lease warning with its end, whose chat may be idle (ADR 0040 decision 4, AC-270), of a parked claim's
        warning and lapse (R35.15, AC-194), and of a grant from the queue to a chat or Cowork session that is not
        active, which hears it only at its next tool call (R38.7); nothing else reaches the inbox. A break's
        summary is baton's words only, who broke which claim in fixed slots cleaned inline: the breaker's reason is
        a person's text and never goes inside it (D258)."""
        if fact.kind == "broken":
            breaker = BROKEN_BY_SOMEONE
            if fact.by_member_id is not None and self._identity is not None:
                found = (await self._identity.members(fact.org_id, [fact.by_member_id])).get(fact.by_member_id)
                breaker = sanitize_inline(found.display_name) if found is not None else breaker
            resource = sanitize_inline(fact.resource) if fact.resource else None
            return f"{breaker} broke your claim on {resource}" if resource else f"{breaker} broke one of your claims"
        if fact.kind == "lease_warning":
            return connector_lease_warning(fact)
        if fact.kind == "max_hold_warning" and fact.session_id is None:
            return (
                f"The claim parked for you{_on(fact)} ends at {_at(fact.ends_at)}, in 10 minutes, unless a session of "
                "yours starts in the project before then."
            )
        if fact.kind == "lapsed":
            return (
                f"The claim parked for you{_on(fact)} lapsed: no session of yours took it over before its maximum hold."
            )
        if fact.kind == QUEUE_GRANT and await self._quiet_chat(fact):
            return queue_grant_text(fact.resource)
        return None

    async def _quiet_chat(self, fact: HolderNotice) -> bool:
        """The holder's session is a chat or Cowork session (``mcp:…``) that is not active: idle between turns or
        stale, its grant waits for its next tool call (R38.7)."""
        if fact.session_id is None:
            return False
        session = await self._session_rows.get(fact.org_id, fact.session_id)
        return session is not None and session.host_kind.startswith("mcp:") and session.state is not SessionState.ACTIVE

    @app_event_listener
    async def on_device_revoked(self, fact: DeviceRevoked) -> None:
        """In the revocation's unit, the device's live sessions end and release every claim they hold, carried ones
        included, ``device_lost`` for either reason with the device named; ``device.revoked`` counts both (ADR 0052
        decision 1). A session's own end reason still tells a lost device from a revoked one."""
        ids = await self.sessions.live_of_device(fact.org_id, fact.device_id)
        ended = await self.sessions.end_revoked(
            fact.org_id, ids, EndReason.DEVICE_LOST if fact.lost else EndReason.TOKEN_REVOKED, device_id=fact.device_id
        )
        fact.ended.sessions_ended += ended.sessions_ended
        fact.ended.claims_released += ended.claims_released

    @app_event_listener
    async def on_device_compromised(self, fact: DeviceCompromised) -> None:
        """A copied device token: its family is revoked, the device's sessions end, and its member hears which
        device and what to do (C-BE-11, AB-13)."""
        ids = await self.sessions.live_of_device(fact.org_id, fact.device_id)
        await self.sessions.end_revoked(fact.org_id, ids, EndReason.TOKEN_REVOKED)  # a family: no one token
        if fact.member_id is None or self._inbox is None:
            return
        devices = await self._identity.devices(fact.org_id, [fact.device_id]) if self._identity is not None else {}
        found = devices.get(fact.device_id)
        which = f" {sanitize_inline(found.name)}" if found is not None else ""
        await self._inbox.notify(
            fact.org_id,
            member_ids=[fact.member_id],
            kind="notice",
            ref_type="device",
            ref_id=encode("dev", fact.device_id),
            summary=f"baton revoked the tokens of your device{which}: a copied token was used. Sign in on it again.",
            project_id=None,
        )

    @app_event_listener
    async def on_tokens_revoked(self, fact: SessionTokensRevoked) -> None:
        """The sessions of a revoked token end and release every claim they hold, carried ones included,
        ``token_revoked`` with the token named when it is one (ADR 0052 decision 1)."""
        await self.sessions.end_revoked(fact.org_id, fact.session_ids, EndReason.TOKEN_REVOKED, token_id=fact.token_id)

    @app_event_listener
    async def on_step_approval_answered(self, fact: StepApprovalAnswered) -> None:
        """An approver answered a step's approval request in the inbox: the step closes in that unit once it has its
        approvals, or with its rejection outcome (ADR 0043 decision 9)."""
        await self.runs.on_step_approval_answered(
            fact.org_id, fact.run_id, fact.step_id, approved=fact.approved, approver=fact.approver
        )

    @app_event_listener
    async def on_project_access_changed(self, fact: ProjectAccessChanged) -> None:
        """Who may approve changed: each step of the project that waits for approvals asks those who may now
        (R37.13)."""
        if self._playbooks is not None:
            await self._playbooks.reopen_approvals_in_project(fact.org_id, fact.project_id)

    # -- work's plans -------------------------------------------------------------------------------------------

    async def item_done_needs(
        self,
        org_id: uuid.UUID,
        item_id: uuid.UUID,
        *,
        project_id: uuid.UUID | None,
        template_ref: str,
        requester: uuid.UUID | None,
    ) -> list[str]:
        """Work's done gate (R41.4, R49.5): each required check and approval of the item's template it still lacks,
        named as the single-step procedure names them; [] when it may be done."""
        if self._procedures is None:
            raise RuntimeError("execution was built without its procedures")
        return await self._procedures.item_needs(
            org_id, item_id, project_id=project_id, template_ref=template_ref, requester=requester
        )

    async def plan_steps(self, principal: Principal, plan_id: uuid.UUID, *, moment: AsOf | None = None) -> PlanWork:
        """The steps of the plan's runs the caller may see (``sees_run``: an owner who left a run's project no longer
        does), with their roles, and the ids of those runs; as of ``moment``, the runs and steps as they stood then
        (ADR 0036)."""
        if self._plan_runs is None:
            raise RuntimeError("execution was built without the runs of a plan")
        visible = await self.sessions.visible_projects(principal)
        runs = [
            run
            for run in await self._plan_runs.runs_of_plan(principal.org_id, plan_id, moment=moment)
            if sees_run(principal, run, visible)
        ]
        steps = tuple(_plan_step(run, step) for run in runs for step in run.steps)
        return PlanWork(steps, tuple(run.id for run in runs))

    async def move_runs_to_plan(
        self,
        principal: Principal,
        run_ids: Sequence[uuid.UUID],
        plan_id: uuid.UUID | None,
        *,
        reason: TextField,
        within: Collection[uuid.UUID] | None,
        leaving: uuid.UUID | None,
    ) -> list[uuid.UUID]:
        """Runs into a plan, or out of one (None), in the caller's unit (addPlanWork, removePlanWork, supersedePlan):
        the runs moved, in the order given; a run already there is left alone. The plan's own entry
        (``plan.work_added``, ``plan.work_removed``, ``plan.superseded``) records the move and ``reason``; a run's
        open steps that answer to its owner answer to the plan's default accountable from then on, each in its
        ``step.roles_changed`` with the reason. Each run is read as a write: 404 when the caller may not see it, 403
        to a viewer of its project (D425). A plan holds only work of its own scope: 422 at ``/runs/{n}`` for a run of a
        project outside ``within`` (the plan's project, or its initiative's member projects) or, with ``leaving``,
        a run that is not in that plan; nothing moves until every run passes."""
        runs = [await self.runs.writable_run(principal, run_id) for run_id in dict.fromkeys(run_ids)]
        for n, run in enumerate(runs):
            ref = encode("run", run.id)
            if leaving is not None and run.plan_id != leaving:
                raise ValidationFailed(
                    f"The run {ref} is not in this plan.", errors=[(f"/runs/{n}", f"not in the plan: {ref}")]
                )
            if within is not None and run.project_id not in within:
                raise ValidationFailed(
                    f"The run {ref} is of another project: a run joins a plan of its own project or initiative.",
                    errors=[(f"/runs/{n}", f"other scope: {ref}")],
                )
        moved: list[uuid.UUID] = []
        for run in runs:
            if run.plan_id == plan_id:
                continue
            await self._run_rows.move_to_plan(run.org_id, run.id, plan_id)
            run.plan_id = plan_id
            await self.runs.take_plan_default(principal, run, reason)
            moved.append(run.id)
        return moved

    async def runs_in_flight(self, org_id: uuid.UUID, project_id: uuid.UUID) -> list[uuid.UUID]:
        """The project's running and blocked runs, by id, read without their steps: archiving refuses while there is
        one (ADR 0045), and a project's overview lists them as its active runs."""
        return await self._run_rows.in_flight_ids(org_id, project_id)

    async def read_runs_in_flight(self, principal: Principal, project_id: uuid.UUID) -> list[ProgressRun]:
        """The project's running and blocked runs the reader may see, with their steps, by id: where a project's
        overview finds its open steps. One read of the reader's projects and the project's runs in flight in pages of
        500, never a read of each run."""
        visible = await self.sessions.visible_projects(principal)
        return [run for run in await self._in_flight(principal.org_id, project_id) if sees_run(principal, run, visible)]

    async def _in_flight(self, org_id: uuid.UUID, project_id: uuid.UUID) -> list[ProgressRun]:
        """The project's running and blocked runs with their steps, by id, read 500 runs at a time."""
        found: list[ProgressRun] = []
        cursor: str | None = None
        while True:
            page = await self._run_rows.list(
                org_id, PageRequest.of(500, cursor), project_id=project_id, states=_IN_FLIGHT
            )
            found.extend(page.items)
            if page.next_cursor is None:
                return sorted(found, key=lambda run: run.id)
            cursor = page.next_cursor

    async def assign_step_for_distribution(
        self,
        principal: Principal,
        run_id: uuid.UUID,
        step_id: uuid.UUID,
        responsible: Holder | None,
        *,
        reason: TextField | None,
        distribution_id: uuid.UUID,
        confirmed_tool: bool = False,
        session_is_own_chat: bool = False,
        tell: bool = True,
    ) -> Assignment:
        """A distribution's change of one step's responsible, through the assignment rule (``via:
        distribution``) with the apply's reason and confirmation; ``step.assigned`` names the distribution, and
        ``tell`` False leaves the notice to the distribution's one entry per person (R55.5)."""
        return await self.runs.assign_for_distribution(
            principal,
            run_id,
            step_id,
            responsible,
            reason=reason,
            distribution_id=distribution_id,
            confirmed_tool=confirmed_tool,
            session_is_own_chat=session_is_own_chat,
            tell=tell,
        )

    async def open_steps_of(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID], project_ids: Collection[uuid.UUID]
    ) -> list[OpenStep]:
        """The open steps (pending, running, blocked, unverified) each member is responsible for, themselves or
        through one of their agents or lanes (ADR 0045), in the projects, by run then step number: open steps live
        only in running and blocked runs."""
        wanted = set(member_ids)
        found: list[tuple[uuid.UUID, int, OpenStep]] = []
        for project_id in sorted(set(project_ids)):
            cursor: str | None = None
            while True:
                page = await self._run_rows.list(
                    org_id, PageRequest.of(500, cursor), project_id=project_id, states=_IN_FLIGHT
                )
                for run in page.items:
                    for step in run.steps:
                        responsible = step.responsible
                        person = responsible.member_id if responsible is not None else None
                        if step.state in _OPEN_STEPS and person is not None and person in wanted:
                            found.append((run.id, step.number, OpenStep(step.id, run.id, step.name, person)))
                if page.next_cursor is None:
                    break
                cursor = page.next_cursor
        return [open_step for _, _, open_step in sorted(found, key=lambda row: (row[0], row[1]))]

    async def unverified_steps(
        self, principal: Principal, project_id: uuid.UUID, *, limit: int
    ) -> tuple[list[UnverifiedStep], int]:
        """The caller's member's unverified steps in the project, each with its newest checkpoint's time, at most
        ``limit`` and how many there are: what the member's next session there names in its briefing (R52.8)."""
        if self._unverified is None:
            raise RuntimeError("execution was built without the members' unverified steps")
        if principal.member_id is None:
            return [], 0
        return await self._unverified.unverified_of(principal.org_id, principal.member_id, project_id, limit=limit)

    async def item_steps(self, org_id: uuid.UUID, item_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, tuple[int, int]]:
        """``BoardCard.steps`` of the items with a run: the done steps of the item's latest run and the steps that
        count (every step but the skipped ones), in one read for the page; items without a run are absent."""
        if self._item_runs is None:
            raise RuntimeError("execution was built without the runs of work items")
        if not item_ids:
            return {}
        found = await self._item_runs.latest_runs_of_items(org_id, item_ids)
        counts: dict[uuid.UUID, tuple[int, int]] = {}
        for item_id, run in found.items():
            counted = [step for step in run.steps if step.state is not StepState.SKIPPED]
            counts[item_id] = (sum(1 for step in counted if step.state is StepState.DONE), len(counted))
        return counts

    async def hand_over_steps(
        self,
        org_id: uuid.UUID,
        *,
        member_id: uuid.UUID,
        receiver_id: uuid.UUID,
        project_ids: Collection[uuid.UUID] | None,
        attribution: Attribution,
        handoff_id: uuid.UUID | None = None,
    ) -> list[uuid.UUID]:
        """A removal's steps (D190): the open steps the member holds in other people's running and blocked runs, in
        the projects (every project when None), go to ``receiver_id`` through the assignment rule as the handoff
        ``handoff_id``; the runs the member owns move with the handoff itself. Answers the steps moved, by run then
        step number."""
        runs = await self._run_rows.with_open_steps_of(org_id, member_id, project_ids)
        moved: list[uuid.UUID] = []
        for run in sorted({run.id: run for run in runs}.values(), key=lambda run: run.id):
            if run.owner_member_id == member_id:
                continue
            held = [
                step
                for step in sorted(run.steps, key=lambda step: step.number)
                if step.state in _OPEN_STEPS and step.responsible is not None and step.responsible.of_person(member_id)
            ]
            for step in held:
                await self.runs.hand_over_step(
                    org_id, run.id, step.id, receiver_id, attribution=attribution, handoff_id=handoff_id
                )
                moved.append(step.id)
        return moved

    async def team_now(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, PersonNow]:
        """The team view's ``now`` and ``agents`` of each member (reportTeam, R31.6): two reads for the whole team.
        The caller has checked the reader may see the team; it renders the agents it lists."""
        if self._member_sessions is None or self._running_steps is None:
            raise RuntimeError("execution was built without the team view's reads")
        wanted = list(dict.fromkeys(member_ids))
        sessions = await self._member_sessions.live_of_members(org_id, wanted)
        by_member: dict[uuid.UUID, dict[uuid.UUID, list[dict[str, Any]]]] = {member: {} for member in wanted}
        agent_member: dict[uuid.UUID, uuid.UUID] = {}
        for member, live in sessions.items():
            for session in live:
                by_member[member].setdefault(session.agent_id, []).append(session_ref(session))
                agent_member[session.agent_id] = member
        if self._identity is not None:  # an agent with no live session can still hold a running step
            for member, agents in (await self._identity.agents_of_members(org_id, wanted)).items():
                for agent in agents:
                    agent_member.setdefault(agent, member)
        running: dict[uuid.UUID, list[uuid.UUID]] = {member: [] for member in wanted}
        for step_id, step_member, step_agent in await self._running_steps.running_steps_of(
            org_id, member_ids=wanted, agent_ids=sorted(agent_member)
        ):
            owner = step_member if step_member in running else agent_member.get(step_agent) if step_agent else None
            if owner is not None:
                running[owner].append(step_id)
        return {
            member: PersonNow(
                member,
                tuple(sorted(set(running[member]))),
                {agent: tuple(bodies) for agent, bodies in by_member[member].items()},
            )
            for member in wanted
        }

    async def agents_at_work(
        self, org_id: uuid.UUID, agent_ids: Collection[uuid.UUID], project_ids: Collection[uuid.UUID]
    ) -> frozenset[uuid.UUID]:
        """The agents among ``agent_ids`` that ran a session in one of the projects or are responsible for an open
        step of one of their runs: whom a team's page lists and counts (R46.9, D530). The caller has chosen the
        projects the reader may see."""
        if self._running_steps is None:
            raise RuntimeError("execution was built without the team view's reads")
        if not agent_ids or not project_ids:
            return frozenset()
        return await self._running_steps.agents_at_work(org_id, agent_ids, project_ids)

    async def end_member_sessions(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        """A deactivated member's live sessions end (``member_removed``). The handoffs context calls it from
        ``MemberDeactivated`` once the member's claims have moved to the successor, because a session end releases
        the claims it holds (claims.md P13)."""
        ids = await self.sessions.live_of_member(org_id, member_id)
        return await self.sessions.end_sessions(org_id, ids, EndReason.MEMBER_REMOVED)

    async def live_runs_of_member(
        self, org_id: uuid.UUID, member_id: uuid.UUID, project_ids: Collection[uuid.UUID] | None
    ) -> list[uuid.UUID]:
        """The member's running and blocked runs, in the projects (every project when None), by id: what a removal
        hands over with the member's other open work (R59.4, UC-22)."""
        found: set[uuid.UUID] = set()
        for project_id in sorted(project_ids) if project_ids is not None else [None]:
            cursor: str | None = None
            while True:
                page = await self._run_rows.list(
                    org_id,
                    PageRequest.of(500, cursor),
                    project_id=project_id,
                    states=(RunState.RUNNING.value, RunState.BLOCKED.value),
                    owner_member_id=member_id,
                )
                found.update(run.id for run in page.items)
                if page.next_cursor is None:
                    break
                cursor = page.next_cursor
        return sorted(found)

    # -- references ----------------------------------------------------------------------------------------------

    async def session_refs(
        self, org_id: uuid.UUID, session_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, SessionRefFacts]:
        found = await self._session_rows.many(org_id, session_ids) if session_ids else {}
        return {
            session_id: SessionRefFacts(session_ref(session), session.member_id, session.agent_id, session.device_id)
            for session_id, session in found.items()
        }

    async def activity_sessions(
        self, org_id: uuid.UUID, activity_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, SessionRefFacts]:
        """The session each activity runs in, as ``session_refs`` names it: the ledger's trace edge from an activity
        to its agent, since an activity started with a device token journals no session. Unknown activities are
        absent."""
        activities = await self._activities.many(org_id, activity_ids) if activity_ids else {}
        sessions = await self.session_refs(org_id, {activity.session_id for activity in activities.values()})
        return {
            activity_id: sessions[activity.session_id]
            for activity_id, activity in activities.items()
            if activity.session_id in sessions
        }

    async def lane_refs(self, org_id: uuid.UUID, lane_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, dict[str, Any]]:
        return await self._views.lane_refs(org_id, lane_ids)

    async def lane_labels(self, principal: Principal, lane_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, str]:
        """The labels of the lanes whose session the caller may see (``sees``); the others are absent."""
        lanes = await self._lanes.many(principal.org_id, lane_ids) if lane_ids else {}
        if not lanes:
            return {}
        sessions = await self._session_rows.many(principal.org_id, {lane.session_id for lane in lanes.values()})
        visible = await self.sessions.visible_projects(principal)
        return {
            lane.id: lane.label
            for lane in lanes.values()
            if (session := sessions.get(lane.session_id)) is not None
            and sees(principal, session.project_id, session.member_id, visible)
        }

    # -- the ledger's reads --------------------------------------------------------------------------------------

    async def refuse_direct_at_mcp(self, principal: Principal, session_id: uuid.UUID) -> None:
        """403 when an MCP call with a device token names its person's direct session for another context's write
        (a handoff's ``claims_session``), as ``SessionService.refuse_direct_at_mcp`` refuses it for a session
        argument (contracts/mcp.md "Sessions"). Only the caller's own device's session is refused: any other, another
        member's direct session and an unknown one included, passes to the answer an unknown session gets, so the
        refusal tells nobody which ids are someone's direct session."""
        session = await self._session_rows.get(principal.org_id, session_id)
        if session is not None and principal.device_id is not None and session.device_id == principal.device_id:
            SessionService.refuse_direct_at_mcp(principal, session)

    async def own_session(self, principal: Principal, session_id: uuid.UUID) -> OwnSession | None:
        """The session a write of another context acts for (a handoff's sending session, a result's producing
        session): the caller's member's, and one the caller may act in (``SessionService.binds``, D613); None for any
        other, so a delegated token or the console never names its member's laptop session."""
        session = await self._session_rows.get(principal.org_id, session_id)
        if session is None:
            return None
        mine = (principal.session_id is not None and principal.session_id == session.id) or (
            principal.session_id is None
            and session.member_id is not None
            and session.member_id in (principal.member_id, principal.on_behalf_of)
        )
        if not mine or not SessionService.binds(principal, session):
            return None
        return OwnSession(session.id, session.member_id, session.agent_id, session.device_id, session.project_id)

    async def session_history_subject(
        self, principal: Principal, session_id: uuid.UUID
    ) -> SessionHistorySubject | None:
        """The journal's D51 check of a session filter; None for an unknown session. Reads only."""
        session = await self._session_rows.get(principal.org_id, session_id)
        if session is None:
            return None
        now = await self._clock.now()
        recent = session.live or (session.ended_at is not None and now - session.ended_at <= VISIBLE_AFTER_END)
        if not recent:
            return SessionHistorySubject(session.member_id, False)
        if principal.org_role in (OrgRole.ADMIN, OrgRole.AUDITOR):
            return SessionHistorySubject(session.member_id, True)
        visible = session.project_id is not None and session.project_id in await self.sessions.visible_projects(
            principal
        )
        return SessionHistorySubject(session.member_id, visible)

    async def site(
        self, principal: Principal, *, activity_id: uuid.UUID | None, step_id: uuid.UUID | None
    ) -> StepSite | None:
        """Where a visible activity or step belongs; None when it is unknown or invisible."""
        activity = await self._activities.get(principal.org_id, activity_id) if activity_id is not None else None
        if activity_id is not None and activity is None:
            return None
        chosen_step = step_id or (activity.step_id if activity is not None else None)
        project_id: uuid.UUID | None = None
        kind_of_work: str | None = None
        if chosen_step is not None:
            site = (await self._run_rows.step_sites(principal.org_id, [chosen_step])).get(chosen_step)
            if site is None:
                return None
            _, project_id, kind_of_work, _ = site
        if activity is not None and project_id is None:
            session = await self._session_rows.get(principal.org_id, activity.session_id)
            project_id = session.project_id if session is not None else None
        member_id = None
        if activity is not None:
            owner = await self._session_rows.get(principal.org_id, activity.session_id)
            member_id = owner.member_id if owner is not None else None
        if project_id is not None and not sees(
            principal, project_id, member_id, await self.sessions.visible_projects(principal)
        ):
            return None
        return StepSite(project_id, activity.item_id if activity is not None else None, kind_of_work, activity_id)

    async def run_projects(
        self, org_id: uuid.UUID, run_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, uuid.UUID | None]:
        """Each run's project (None for a run of no project), in one read; unknown ids are absent: the ledger files
        the edge of a handoff that carries a run under the run's project (D463)."""
        return await self._run_rows.run_projects(org_id, run_ids) if run_ids else {}

    async def run_plans(self, org_id: uuid.UUID, run_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID]:
        """The plan of each of the runs that has one, in one read; the others are absent: the ledger links a decision
        taken in a run to the run's plan too (ADR 0012 as amended for D1014)."""
        return await self._run_plans.run_plans(org_id, run_ids) if run_ids and self._run_plans is not None else {}

    async def session_projects(
        self, org_id: uuid.UUID, session_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, uuid.UUID | None]:
        """Each session's project (None for a session of no project), in one read; unknown ids are absent: the ledger
        files a session's ``wasInformedBy`` edge to a handoff of no project under the session's project (D497)."""
        found = await self._session_rows.many(org_id, session_ids) if session_ids else {}
        return {session_id: session.project_id for session_id, session in found.items()}

    async def run_steps(self, org_id: uuid.UUID, run_id: uuid.UUID) -> frozenset[uuid.UUID]:
        run = await self._run_rows.get(org_id, run_id)
        return frozenset(step.id for step in run.steps) if run is not None else frozenset()

    async def kinds_of_work(self, org_id: uuid.UUID, step_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, str]:
        sites = await self._run_rows.step_sites(org_id, step_ids) if step_ids else {}
        return {step_id: kind for step_id, (_, _, kind, _) in sites.items() if kind is not None}

    async def step_runs(self, org_id: uuid.UUID, step_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID]:
        """The run of each of these steps that exists, in one read (``Result.run``, ``Request.run``); a step never
        moves to another run, so the answer holds at any past moment too."""
        sites = await self._run_rows.step_sites(org_id, step_ids) if step_ids else {}
        return {step_id: run_id for step_id, (run_id, _, _, _) in sites.items()}

    async def run_starts(self, org_id: uuid.UUID, step_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, dt.datetime]:
        """When the run of each of these steps started, in one read; a run's start never changes, so the ledger dates
        a step's first time by it."""
        return await self._run_rows.run_starts(org_id, step_ids) if step_ids else {}

    async def planned(
        self,
        principal: Principal,
        *,
        project_ids: Collection[uuid.UUID],
        run_id: uuid.UUID | None,
        kind_of_work: str | None,
        start: dt.datetime,
        end: dt.datetime,
    ) -> list[PlannedWork]:
        """Steps whose first close and done runs whose end fall in ``[start, end)``, with their estimates, oldest
        first (R36.3, C-SN-07): a step reopened later stays where it first closed, and a step of a run that ends in a
        later month, or not yet, is counted where it closed. A run ended with a reason while work was open (D423)
        counts only the steps it closed, none of them toward calibration (D534)."""
        visible = await self._visible_projects(principal, project_ids)
        if not visible:
            return []  # a reader who sees none of the projects reads no run, of no project either
        return await self._run_rows.closed_between(
            principal.org_id, project_ids=visible, run_id=run_id, kind_of_work=kind_of_work, start=start, end=end
        )

    async def calibration_blocks(
        self, principal: Principal, kinds: Collection[tuple[uuid.UUID, str]], *, end: dt.datetime
    ) -> dict[tuple[uuid.UUID, str], list[PlannedWork]]:
        """Per project and kind of work, the samples of its last block of 20 complete before ``end``, numbered from
        the kind's first close in the project (C-SN-07, ADR 0058); none for a project the reader cannot see."""
        visible = set(await self._visible_projects(principal, {project for project, _ in kinds}))
        wanted = [(project, kind) for project, kind in kinds if project in visible]
        return await self._run_rows.last_blocks(principal.org_id, wanted, end) if wanted else {}

    async def _visible_projects(self, principal: Principal, project_ids: Collection[uuid.UUID]) -> list[uuid.UUID]:
        allowed = await self.sessions.visible_projects(principal)
        return [p for p in project_ids if p in allowed and principal.can_see_project(p)]

    async def describe(self, principal: Principal, kind: str, ids: Collection[uuid.UUID]) -> dict[uuid.UUID, NodeView]:
        """Sessions, activities, steps, runs and decisions the caller may see, for traces and references."""
        org_id = principal.org_id
        views: dict[uuid.UUID, NodeView] = {}
        if not ids:
            return views
        visible = await self.sessions.visible_projects(principal)
        if kind == "session":
            for session_id, session in (await self._session_rows.many(org_id, ids)).items():
                if sees(principal, session.project_id, session.member_id, visible):
                    views[session_id] = NodeView(
                        f"{session.host_kind} session",
                        session.state.value,
                        session.project_id,
                        session.member_id,
                        session.agent_id,
                        session.started_at,
                        session.ended_at,
                    )
        elif kind == "activity":
            for activity_id, activity in (await self._activities.many(org_id, ids)).items():
                session = await self._session_rows.get(org_id, activity.session_id)
                project_id = session.project_id if session is not None else None
                member_id = session.member_id if session is not None else None
                if sees(principal, project_id, member_id, visible):
                    views[activity_id] = NodeView(
                        activity.title,
                        activity.state.value,
                        project_id,
                        member_id,
                        session.agent_id if session is not None else None,
                        activity.started_at,
                        activity.ended_at,
                    )
        elif kind in ("step", "run"):
            views.update(await self._describe_runs(principal, kind, ids, visible))
        elif kind == "decision":
            for decision_id, decision in (await self._decisions.many(org_id, ids)).items():
                if sees(principal, decision.project_id, decision.question.author_member_id, visible):
                    views[decision_id] = NodeView(
                        decision.question.text[:120],
                        decision.state.value,
                        decision.project_id,
                        decision.decided_by_member_id or decision.question.author_member_id,
                        None,
                        decision.created_at,
                        decision.decided_at,
                    )
        return views

    async def step_names(
        self, principal: Principal, step_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, tuple[int, str]]:
        """The number and the name of each step the caller may see, by ``describe``'s rule (``sees_run``), apart: the
        number is baton's, the name its author's. The others are absent."""
        if not step_ids:
            return {}
        visible = await self.sessions.visible_projects(principal)
        return {
            step.id: (step.number, step.name)
            for run in await self._seen_runs(principal, "step", step_ids, visible)
            for step in run.steps
            if step.id in step_ids
        }

    async def session_hosts(self, principal: Principal, session_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, str]:
        """The host kind of each session the caller may see, by ``describe``'s rule (``sees``): the program it runs
        in, without the words ``describe`` adds. The others are absent."""
        if not session_ids:
            return {}
        visible = await self.sessions.visible_projects(principal)
        return {
            session_id: session.host_kind
            for session_id, session in (await self._session_rows.many(principal.org_id, session_ids)).items()
            if sees(principal, session.project_id, session.member_id, visible)
        }

    async def _seen_runs(
        self, principal: Principal, kind: str, ids: Collection[uuid.UUID], visible: frozenset[uuid.UUID]
    ) -> list[ProgressRun]:
        """The runs the caller may see (``sees_run``) of the runs ``ids`` name, or of the steps for ``kind`` step,
        in id order."""
        org_id = principal.org_id
        run_ids = (
            set(ids)
            if kind == "run"
            else {run for run, _, _, _ in (await self._run_rows.step_sites(org_id, ids)).values()}
        )
        seen: list[ProgressRun] = []
        for run_id in sorted(run_ids):
            run = await self._run_rows.get(org_id, run_id)
            if run is not None and sees_run(principal, run, visible):
                seen.append(run)
        return seen

    async def _describe_runs(
        self, principal: Principal, kind: str, ids: Collection[uuid.UUID], visible: frozenset[uuid.UUID]
    ) -> dict[uuid.UUID, NodeView]:
        views: dict[uuid.UUID, NodeView] = {}
        for run in await self._seen_runs(principal, kind, ids, visible):
            if kind == "run":
                views[run.id] = NodeView(
                    run.goal.text[:120],
                    run.state.value,
                    run.project_id,
                    run.owner_member_id,
                    None,
                    run.started_at,
                    run.ended_at,
                )
                continue
            for step in run.steps:
                if step.id in ids:
                    views[step.id] = NodeView(
                        f"{step.number}. {step.name}",
                        step.state.value,
                        run.project_id,
                        step.assignee_member_id or run.owner_member_id,
                        step.assignee_agent_id,
                        step.started_at or run.started_at,
                        step.closed_at,
                    )
        return views

    # -- knowledge's reads ---------------------------------------------------------------------------------------

    async def session_facts(
        self, principal: Principal, session_id: uuid.UUID, *, acting: bool = False
    ) -> OwnSessionFacts:
        """The caller's own session, or a session of the caller's member; ``NotFound`` otherwise (C-BE-12). With
        ``acting``, for a call that writes in the session's name, only a session the caller may act in
        (``SessionService.binds``, D613): a delegated token or the console never names its member's laptop session."""
        session = await self._session_rows.get(principal.org_id, session_id)
        if session is None:
            raise NotFound("session")
        own = principal.session_id == session.id or (
            principal.member_id is not None and session.member_id == principal.member_id
        )
        if not own or (acting and not SessionService.binds(principal, session)):
            raise NotFound("session")
        return OwnSessionFacts(session.id, session.member_id, session.project_id, session.branch, session.live)

    async def notice_window(self, principal: Principal, session_id: uuid.UUID) -> NoticeWindow | None:
        """The window of the agent notices the caller's own session's briefing shows (R54.3, ADR 0057 decision 3);
        None for its agent's first session, and for a session that is not the caller's or its member's."""
        session = await self._session_rows.get(principal.org_id, session_id)
        if session is None or self._agent_starts is None:
            return None
        own = principal.session_id == session.id or (
            principal.member_id is not None and session.member_id == principal.member_id
        )
        since = await self._agent_starts.previous_start(principal.org_id, session) if own else None
        return NoticeWindow(session.agent_id, since, session.started_at) if since is not None else None

    async def live_sessions(
        self, principal: Principal, project_id: uuid.UUID, exclude_session_id: uuid.UUID, limit: int
    ) -> tuple[list[dict[str, Any]], int]:
        """Other live sessions of the project (the briefing's list, R29.4): up to ``limit`` bodies, newest first, and
        how many there are, the sessions presence would show the caller (404 for a project it may not see; an admin,
        an auditor and a reader of the project see every session, anyone else only their own): one read of the
        sessions shown and the count, never every live session of the project. When more are live than it reads,
        the count is the other sessions' count and the direct sessions that presence lists, so an idle direct session
        never counts, however old (D847)."""
        visible = await self.sessions.visible_projects(principal)
        if project_id not in visible:
            raise NotFound("project")
        every = principal.org_role in (OrgRole.ADMIN, OrgRole.AUDITOR) or principal.can_see_project(project_id)
        if not every and principal.member_id is None:
            return [], 0
        found, total = await self._session_rows.others_live_in_project(
            principal.org_id,
            project_id,
            besides_session=exclude_session_id,
            member_id=None if every else principal.member_id,
            limit=max(limit, LIVE_READ),
        )
        now = await self._clock.now()
        bodies = await self._views.sessions(principal.org_id, found, now)
        # A direct session is listed only by getPresence's rule (D726): the idle ones neither show nor count.
        wrote = await self.sessions.direct_writers(principal.org_id, found, now)
        working = [body for session, body in zip(found, bodies, strict=True) if present(session, body, wrote)]
        if total <= len(found):
            return working[:limit], len(working)
        member_id = None if every else principal.member_id
        _, others = await self._session_rows.others_live_in_project(
            principal.org_id, project_id, besides_session=exclude_session_id, member_id=member_id, limit=0, direct=False
        )
        terminals, _ = await self._session_rows.others_live_in_project(
            principal.org_id,
            project_id,
            besides_session=exclude_session_id,
            member_id=member_id,
            limit=DIRECT_COUNTED,
            direct=True,
        )
        shown = await self._views.sessions(principal.org_id, terminals, now)
        wrote = await self.sessions.direct_writers(principal.org_id, terminals, now)
        listed = sum(1 for session, body in zip(terminals, shown, strict=True) if present(session, body, wrote))
        return working[:limit], others + listed

    async def recent_decisions(
        self, principal: Principal, project_id: uuid.UUID, since: dt.datetime, limit: int
    ) -> tuple[list[dict[str, Any]], int]:
        """Decisions of the project taken since ``since`` (R29.5), newest first: up to ``limit`` and the total."""
        found = await self.runs.list_decisions(
            principal,
            PageRequest.of(200, None),
            project_id=project_id,
            run_id=None,
            state="taken",
            addressee_member_id=None,
        )
        recent = [d for d in found.items if d.decided_at is not None and d.decided_at >= since]
        recent.sort(key=lambda decision: (decision.decided_at or since, decision.id), reverse=True)
        return await self._views.decisions(principal.org_id, recent[:limit]), len(recent)

    # -- knowledge's team views (R31) ----------------------------------------------------------------------------

    async def run_steps_of_sessions(
        self, principal: Principal, session_ids: Collection[uuid.UUID], *, moment: AsOf | None = None
    ) -> dict[uuid.UUID, dict[str, Any]]:
        """The ``RunStepRef`` each session names (R16.24, D547), in one read of the runs: a running step it runs (R54.7)
        whose responsible is its person, its agent or one of its lanes, of a run in its own project (R54.12) that the
        reader may see now (R1.5); the lowest-numbered with how many more when it runs several. Sessions that name
        none are left out. As of ``moment``, the sessions, runs and lanes as they stood then."""
        org_id = principal.org_id
        sessions = await self._session_rows.many(org_id, session_ids, moment=moment) if session_ids else {}
        placed = {session_id: s for session_id, s in sessions.items() if s.project_id is not None}
        if not placed:
            return {}
        runs = await self._run_rows.running_of_sessions(org_id, list(placed), moment=moment)
        lane_ids = {step.assignee_lane_id for run in runs for step in run.steps if step.assignee_lane_id is not None}
        lanes = await self._lanes.many(org_id, lane_ids, moment=moment) if lane_ids else {}
        visible = await self.sessions.visible_projects(principal)
        named: dict[uuid.UUID, list[tuple[ProgressRun, Step]]] = {}
        for run in runs:
            if not sees_run(principal, run, visible):
                continue
            for step in run.steps:
                session = placed.get(step.session_id) if step.session_id is not None else None
                if session is None or step.state is not StepState.RUNNING or run.project_id != session.project_id:
                    continue
                if _stands_for(step, session, lanes):
                    named.setdefault(session.id, []).append((run, step))
        if not named:
            return {}
        names = await self._views.names(principal.org_id, members=[run.goal.author_member_id for run in runs])
        found: dict[uuid.UUID, dict[str, Any]] = {}
        for session_id, candidates in named.items():
            run, step = min(candidates, key=lambda pair: (pair[1].number, pair[0].started_at, pair[1].id))
            found[session_id] = run_step_ref(run, step, names, more=len(candidates) - 1)
        return found

    async def live_session_rows(
        self,
        principal: Principal,
        project_ids: Collection[uuid.UUID],
        member_ids: Collection[uuid.UUID] | None = None,
        *,
        moment: AsOf | None = None,
    ) -> list[tuple[dict[str, Any], str | None, dict[str, Any] | None, uuid.UUID]]:
        """Live sessions of the projects (``reportWho``): each body, the run step it runs as the deprecated words
        (``n. name``) and as its ``RunStepRef`` (:meth:`run_steps_of_sessions`, both null for a session that runs
        none, the run's owner included, D587), and its id. A direct session (the person herself in a terminal or the
        console) is someone working only while it holds a claim, runs a step or wrote in the last idle_after, as this
        read finds them (D726). As of ``moment``, the sessions live then, each as it stood then."""
        wanted = set(project_ids)
        found = [
            session
            for session in await self.sessions.presence(principal, project_id=None, member_id=None, moment=moment)
            if session.project_id in wanted and (member_ids is None or session.member_id in member_ids)
        ]
        if not found:
            return []
        run_steps = await self.run_steps_of_sessions(principal, [session.id for session in found], moment=moment)
        at = moment.committed_at if moment is not None else await self._clock.now()
        bodies = await self._views.sessions(principal.org_id, found, at, moment=moment)
        wrote = await self.sessions.direct_writers(principal.org_id, found, at, moment=moment)
        rows: list[tuple[dict[str, Any], str | None, dict[str, Any] | None, uuid.UUID]] = []
        for session, body in zip(found, bodies, strict=True):
            ref = run_steps.get(session.id)
            if session.host_kind == DIRECT_HOST and ref is None and not body["claims_held"] and session.id not in wrote:
                continue
            rows.append((body, f"{ref['number']}. {ref['name']}" if ref is not None else None, ref, session.id))
        return rows

    async def session_lines(
        self,
        principal: Principal,
        since: dt.datetime,
        project_ids: Collection[uuid.UUID],
        member_id: uuid.UUID | None = None,
        *,
        moment: AsOf | None = None,
    ) -> list[dict[str, Any]]:
        """The session log lines of the projects since ``since``, oldest first; as of ``moment``, those written by
        then."""
        visible = await self.sessions.visible_projects(principal)
        lines: list[SessionLogLine] = []
        for project_id in sorted(set(project_ids) & visible):
            cursor: str | None = None
            while True:
                page = await self._session_log.list(
                    principal.org_id,
                    PageRequest.of(500, cursor),
                    project_id=project_id,
                    member_id=member_id,
                    since=since,
                    moment=moment,
                )
                lines.extend(page.items)
                if page.next_cursor is None:
                    break
                cursor = page.next_cursor
        lines.sort(key=lambda line: (line.at, line.id))
        return await self._views.log_lines(principal.org_id, lines)

    async def latest_status(
        self, principal: Principal, project_ids: Collection[uuid.UUID], *, moment: AsOf | None = None
    ) -> dict[uuid.UUID, dict[str, Any]]:
        """Each visible project's newest status block (R27.3); as of ``moment``, the newest posted by then."""
        visible = await self.sessions.visible_projects(principal)
        wanted = [project_id for project_id in project_ids if project_id in visible]
        blocks = await self._statuses.latest_of_projects(principal.org_id, wanted, moment=moment) if wanted else {}
        return {
            project_id: await self._views.status_block(principal.org_id, block) for project_id, block in blocks.items()
        }

    async def last_session_line(
        self, principal: Principal, project_ids: Collection[uuid.UUID], *, moment: AsOf | None = None
    ) -> dict[uuid.UUID, dict[str, Any]]:
        """Each visible project's newest session log line; as of ``moment``, the newest written by then."""
        visible = await self.sessions.visible_projects(principal)
        found: dict[uuid.UUID, SessionLogLine] = {}
        for project_id in sorted(set(project_ids) & visible):
            page = await self._session_log.list(
                principal.org_id, PageRequest.of(1, None), project_id=project_id, moment=moment
            )
            if page.items:
                found[project_id] = page.items[0]
        bodies = await self._views.log_lines(principal.org_id, list(found.values()))
        return dict(zip(found.keys(), bodies, strict=True))

    async def live_session_count(self, org_id: uuid.UUID, project_id: uuid.UUID, *, moment: AsOf | None = None) -> int:
        """How many live sessions work in the project (the note's generated part); as of ``moment``, how many were
        live then."""
        count = 0
        cursor: str | None = None
        while True:
            page = await self._session_rows.list(
                org_id, SessionFilter(project_id=project_id), PageRequest.of(500, cursor), moment=moment
            )
            count += len(page.items)
            if page.next_cursor is None:
                return count
            cursor = page.next_cursor

    async def live_places(
        self, org_id: uuid.UUID, project_id: uuid.UUID, *, moment: AsOf | None = None
    ) -> list[dict[str, Any]]:
        """Where the project's live sessions work (the note's generated part, ``NoteGenerated.places``, ADR 0047): the
        ``WorkPlace`` body of each live session that names a place, in the sessions' order; as of ``moment``, of the
        sessions live then."""
        places: list[WorkPlace] = []
        cursor: str | None = None
        while True:
            page = await self._session_rows.list(
                org_id, SessionFilter(project_id=project_id), PageRequest.of(500, cursor), moment=moment
            )
            places.extend(
                session.place for session in page.items if session.place is not None and not session.place.empty
            )
            if page.next_cursor is None:
                return await self._views.places(org_id, places)
            cursor = page.next_cursor

    async def import_session_line(
        self,
        principal: Principal,
        *,
        project_id: uuid.UUID,
        text: str,
        original_time: dt.datetime,
        original_member: uuid.UUID | None,
        branch: str | None = None,
    ) -> uuid.UUID:
        """A devkit session log line, in the import batch's unit (ADR 0015): written at its original time, marked
        imported, journaled with trust ``imported``. -> the line's id."""
        if self._imports is None:
            raise RuntimeError("the execution API was built without the session log importer")
        line = await self._imports.import_line(
            principal,
            project_id=project_id,
            text=text,
            original_time=original_time,
            original_member=original_member,
            branch=branch,
        )
        return line.id


def _stands_for(step: Step, session: Session, lanes: Mapping[uuid.UUID, Lane]) -> bool:
    """Whether the step's responsible is the session's (R16.24): one of its lanes, its agent, or its person; a team
    never is, nor another person or agent."""
    responsible = step.responsible
    if responsible is None:
        return False
    if responsible.kind is HolderKind.LANE:
        lane = lanes.get(responsible.id)
        return lane is not None and lane.session_id == session.id
    if responsible.kind is HolderKind.AGENT:
        return responsible.id == session.agent_id
    return responsible.kind is HolderKind.PERSON and responsible.id == session.member_id


def _plan_step(run: ProgressRun, step: Step) -> PlanStep:
    """A run's step as work's plans and My work read it, with its run's plan."""
    return PlanStep(
        run_id=run.id,
        item_id=run.item_id,
        step_id=step.id,
        number=step.number,
        name=step.name,
        state=step.state.value,
        kind_of_work=step.kind_of_work,
        estimate_minutes=step.estimate_minutes,
        version=step.version,
        responsible=step.responsible,
        accountable=run.accountable_of(step),
        consulted=step.consulted,
        informed=step.informed,
        project_id=run.project_id,
        plan_id=run.plan_id,
    )
