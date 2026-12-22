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
from baton_server.execution.application.playbooks import PlaybookRuns
from baton_server.execution.application.ports import (
    ActivityRepository,
    DecisionRepository,
    IdentityGateway,
    InboxGateway,
    ItemRuns,
    LaneRepository,
    MemberSessions,
    PlanRuns,
    RunningSteps,
    RunRepository,
    SessionFilter,
    SessionLogRepository,
    SessionProject,
    SessionRepository,
    StatusRepository,
)
from baton_server.execution.application.runs import RunService
from baton_server.execution.application.sessions import (
    VISIBLE_AFTER_END,
    SessionService,
    SessionStartRequest,
    StartedSession,
    sees,
)
from baton_server.execution.application.views import Representations, session_ref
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
from baton_server.shared.kernel.assignment import Assignment, Holder
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import NotFound
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import OrgRole, Principal
from baton_server.shared.kernel.text import sanitize_inline

__all__ = [
    "Activity",
    "Decision",
    "EndReason",
    "ExecutionApi",
    "Lane",
    "LaneOutcome",
    "Liveness",
    "NodeView",
    "Notice",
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
    "surface_of",
]

CONNECTOR_LEASE_WARNING = (
    "A claim your chat session holds runs out in 10 minutes unless the session calls baton again; ask your agent "
    "to renew it if you are still working on it."
)
"""The inbox entry of a connector claim's lease warning (ADR 0040 decision 4)."""

_NOTICE_TEXT = {
    "granted_from_queue": ("granted_from_queue", "baton: your waiting claim was granted from the queue"),
    "expired": ("claim_lost", "baton: one of your claims expired"),
    "broken": ("broken", "baton: a maintainer broke one of your claims"),
    "lease_warning": ("lease_warning", "baton: one of your claims runs out soon; keep working to renew it"),
    "max_hold_warning": ("max_hold_warning", "baton: one of your claims reaches its maximum hold in 10 minutes"),
}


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
class StepSite:
    """Where an activity or a step belongs: its project and item, and the kind of work of its step."""

    project_id: uuid.UUID | None
    item_id: uuid.UUID | None
    kind_of_work: str | None = None
    activity_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class PlannedWork:
    """A finished step or run with its estimate (R36.3)."""

    kind: str
    id: uuid.UUID
    estimate_minutes: int | None
    kind_of_work: str | None
    step_ids: frozenset[uuid.UUID] = field(default_factory=frozenset[uuid.UUID])
    item_id: uuid.UUID | None = None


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
    ) -> None:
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
        if kind_text is None or fact.session_id is None:
            return
        await self.sessions.add_notice(
            fact.org_id, fact.session_id, kind_text[0], kind_text[1], encode("clm", fact.claim_id)
        )
        if fact.kind == "lease_warning" and fact.member_id is not None and self._inbox is not None:
            # Only a connector claim's own lease warns ahead (ADR 0040 decision 4): its chat may be idle, so the
            # member hears it in the inbox as well as in the session's next answer.
            await self._inbox.notify(
                fact.org_id,
                member_ids=[fact.member_id],
                kind="notice",
                ref_type="claim",
                ref_id=encode("clm", fact.claim_id),
                summary=CONNECTOR_LEASE_WARNING,
                project_id=fact.project_id,
            )

    @app_event_listener
    async def on_device_revoked(self, fact: DeviceRevoked) -> None:
        ids = await self.sessions.live_of_device(fact.org_id, fact.device_id)
        await self.sessions.end_sessions(
            fact.org_id, ids, EndReason.DEVICE_LOST if fact.lost else EndReason.TOKEN_REVOKED
        )

    @app_event_listener
    async def on_device_compromised(self, fact: DeviceCompromised) -> None:
        """A copied device token: its family is revoked, the device's sessions end, and its member hears which
        device and what to do (C-BE-11, AB-13)."""
        ids = await self.sessions.live_of_device(fact.org_id, fact.device_id)
        await self.sessions.end_sessions(fact.org_id, ids, EndReason.TOKEN_REVOKED)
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
        await self.sessions.end_sessions(fact.org_id, fact.session_ids, EndReason.TOKEN_REVOKED)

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

    async def plan_steps(self, principal: Principal, plan_id: uuid.UUID, *, moment: AsOf | None = None) -> PlanWork:
        """The steps of the plan's runs the caller may see, with their roles, and the ids of those runs; as of
        ``moment``, the runs and steps as they stood then (ADR 0036)."""
        if self._plan_runs is None:
            raise RuntimeError("execution was built without the runs of a plan")
        visible = await self.sessions.visible_projects(principal)
        runs = [
            run
            for run in await self._plan_runs.runs_of_plan(principal.org_id, plan_id, moment=moment)
            if sees(principal, run.project_id, run.owner_member_id, visible)
        ]
        steps = tuple(
            PlanStep(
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
            )
            for run in runs
            for step in run.steps
        )
        return PlanWork(steps, tuple(run.id for run in runs))

    async def move_runs_to_plan(
        self, principal: Principal, run_ids: Sequence[uuid.UUID], plan_id: uuid.UUID | None, *, reason: TextField
    ) -> list[uuid.UUID]:
        """Runs into a plan, or out of one (None), in the caller's unit (addPlanWork, removePlanWork, supersedePlan):
        the runs moved, in the order given; a run already there is left alone. The plan's own entry
        (``plan.work_added``, ``plan.work_removed``, ``plan.superseded``) records the move and ``reason``, so the
        runs write none of their own. A run the caller may not see answers 404."""
        moved: list[uuid.UUID] = []
        for run_id in dict.fromkeys(run_ids):
            run = await self.runs.run(principal, run_id)
            if run.plan_id == plan_id:
                continue
            based_on = run.version
            run.plan_id = plan_id
            run.version += 1
            await self._run_rows.save(run, based_on)
            moved.append(run.id)
        return moved

    async def runs_in_flight(self, org_id: uuid.UUID, project_id: uuid.UUID) -> list[uuid.UUID]:
        """The project's running and blocked runs, by id: archiving refuses while there is one (ADR 0045)."""
        found: list[uuid.UUID] = []
        cursor: str | None = None
        while True:
            page = await self._run_rows.list(
                org_id, PageRequest.of(500, cursor), project_id=project_id, states=_IN_FLIGHT
            )
            found.extend(run.id for run in page.items)
            if page.next_cursor is None:
                return sorted(found)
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

    async def lane_refs(self, org_id: uuid.UUID, lane_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, dict[str, Any]]:
        return await self._views.lane_refs(org_id, lane_ids)

    # -- the ledger's reads --------------------------------------------------------------------------------------

    async def own_session(self, principal: Principal, session_id: uuid.UUID) -> OwnSession | None:
        """The caller's own session (its member's, for a delegated token); None for any other."""
        session = await self._session_rows.get(principal.org_id, session_id)
        if session is None:
            return None
        mine = (principal.session_id is not None and principal.session_id == session.id) or (
            principal.session_id is None
            and session.member_id is not None
            and session.member_id in (principal.member_id, principal.on_behalf_of)
        )
        if not mine:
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

    async def run_steps(self, org_id: uuid.UUID, run_id: uuid.UUID) -> frozenset[uuid.UUID]:
        run = await self._run_rows.get(org_id, run_id)
        return frozenset(step.id for step in run.steps) if run is not None else frozenset()

    async def kinds_of_work(self, org_id: uuid.UUID, step_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, str]:
        sites = await self._run_rows.step_sites(org_id, step_ids) if step_ids else {}
        return {step_id: kind for step_id, (_, _, kind, _) in sites.items() if kind is not None}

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
        """Steps and runs finished in ``[start, end)`` with their estimates, oldest first (R36.3)."""
        allowed = await self.sessions.visible_projects(principal)
        visible = [p for p in project_ids if p in allowed and principal.can_see_project(p)]
        runs = await self._run_rows.finished(
            principal.org_id, project_ids=visible, run_id=run_id, kind_of_work=kind_of_work, start=start, end=end
        )
        found: list[PlannedWork] = []
        for run in runs:
            for step in run.steps:
                closed_in_window = step.closed_at is not None and start <= step.closed_at < end
                if closed_in_window and (kind_of_work is None or step.kind_of_work == kind_of_work):
                    found.append(
                        PlannedWork("step", step.id, step.estimate_minutes, step.kind_of_work, frozenset({step.id}))
                    )
            found.append(
                PlannedWork(
                    "run",
                    run.id,
                    run.estimate_minutes,
                    run.kind_of_work,
                    frozenset(step.id for step in run.steps),
                    run.item_id,
                )
            )
        return found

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

    async def _describe_runs(
        self, principal: Principal, kind: str, ids: Collection[uuid.UUID], visible: frozenset[uuid.UUID]
    ) -> dict[uuid.UUID, NodeView]:
        org_id = principal.org_id
        run_ids = (
            set(ids)
            if kind == "run"
            else {run for run, _, _, _ in (await self._run_rows.step_sites(org_id, ids)).values()}
        )
        views: dict[uuid.UUID, NodeView] = {}
        for run_id in sorted(run_ids):
            run = await self._run_rows.get(org_id, run_id)
            if run is None or not sees(principal, run.project_id, run.owner_member_id, visible):
                continue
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

    async def session_facts(self, principal: Principal, session_id: uuid.UUID) -> OwnSessionFacts:
        """The caller's own session, or a session of the caller's member; ``NotFound`` otherwise (C-BE-12)."""
        session = await self._session_rows.get(principal.org_id, session_id)
        if session is None:
            raise NotFound("session")
        own = principal.session_id == session.id or (
            principal.member_id is not None and session.member_id == principal.member_id
        )
        if not own:
            raise NotFound("session")
        return OwnSessionFacts(session.id, session.member_id, session.project_id, session.branch, session.live)

    async def live_sessions(
        self, principal: Principal, project_id: uuid.UUID, exclude_session_id: uuid.UUID, limit: int
    ) -> tuple[list[dict[str, Any]], int]:
        """Other live sessions of the project (the briefing's list, R29.4): up to ``limit`` bodies and the total."""
        found = [
            session
            for session in await self.sessions.presence(principal, project_id=project_id, member_id=None)
            if session.id != exclude_session_id
        ]
        bodies = await self._views.sessions(principal.org_id, found[:limit], await self._clock.now())
        return bodies, len(found)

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

    async def own_live_sessions(self, principal: Principal) -> Sequence[Session]:
        """The caller's member's live sessions (the git hook's session resolution, R13.4)."""
        if principal.member_id is None:
            return []
        return await self.sessions.presence(principal, project_id=None, member_id=principal.member_id)

    # -- knowledge's team views (R31) ----------------------------------------------------------------------------

    async def live_session_rows(
        self,
        principal: Principal,
        project_ids: Collection[uuid.UUID],
        member_ids: Collection[uuid.UUID] | None = None,
    ) -> list[tuple[dict[str, Any], str | None, uuid.UUID]]:
        """Live sessions of the projects (``reportWho``): each body, its run's running step (``n. name``) and id."""
        wanted = set(project_ids)
        found = [
            session
            for session in await self.sessions.presence(principal, project_id=None, member_id=None)
            if session.project_id in wanted and (member_ids is None or session.member_id in member_ids)
        ]
        if not found:
            return []
        runs = await self._run_rows.live_of_sessions(principal.org_id, [session.id for session in found])
        bodies = await self._views.sessions(principal.org_id, found, await self._clock.now())
        rows: list[tuple[dict[str, Any], str | None, uuid.UUID]] = []
        for session, body in zip(found, bodies, strict=True):
            run = runs.get(session.id)
            running = [step for step in run.steps if step.state.value == "running"] if run is not None else []
            rows.append((body, f"{running[0].number}. {running[0].name}" if running else None, session.id))
        return rows

    async def session_lines(
        self,
        principal: Principal,
        since: dt.datetime,
        project_ids: Collection[uuid.UUID],
        member_id: uuid.UUID | None = None,
    ) -> list[dict[str, Any]]:
        """The session log lines of the projects since ``since``, oldest first."""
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
                )
                lines.extend(page.items)
                if page.next_cursor is None:
                    break
                cursor = page.next_cursor
        lines.sort(key=lambda line: (line.at, line.id))
        return await self._views.log_lines(principal.org_id, lines)

    async def latest_status(
        self, principal: Principal, project_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, dict[str, Any]]:
        """Each visible project's newest status block (R27.3)."""
        visible = await self.sessions.visible_projects(principal)
        wanted = [project_id for project_id in project_ids if project_id in visible]
        blocks = await self._statuses.latest_of_projects(principal.org_id, wanted) if wanted else {}
        return {
            project_id: await self._views.status_block(principal.org_id, block) for project_id, block in blocks.items()
        }

    async def last_session_line(
        self, principal: Principal, project_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, dict[str, Any]]:
        """Each visible project's newest session log line."""
        visible = await self.sessions.visible_projects(principal)
        found: dict[uuid.UUID, SessionLogLine] = {}
        for project_id in sorted(set(project_ids) & visible):
            page = await self._session_log.list(principal.org_id, PageRequest.of(1, None), project_id=project_id)
            if page.items:
                found[project_id] = page.items[0]
        bodies = await self._views.log_lines(principal.org_id, list(found.values()))
        return dict(zip(found.keys(), bodies, strict=True))

    async def live_session_count(self, org_id: uuid.UUID, project_id: uuid.UUID) -> int:
        """How many live sessions work in the project (the note's generated part)."""
        count = 0
        cursor: str | None = None
        while True:
            page = await self._session_rows.list(
                org_id, SessionFilter(project_id=project_id), PageRequest.of(500, cursor)
            )
            count += len(page.items)
            if page.next_cursor is None:
                return count
            cursor = page.next_cursor

    async def live_places(self, org_id: uuid.UUID, project_id: uuid.UUID) -> list[dict[str, Any]]:
        """Where the project's live sessions work (the note's generated part, ``NoteGenerated.places``, ADR 0047): the
        ``WorkPlace`` body of each live session that names a place, in the sessions' order."""
        places: list[WorkPlace] = []
        cursor: str | None = None
        while True:
            page = await self._session_rows.list(
                org_id, SessionFilter(project_id=project_id), PageRequest.of(500, cursor)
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
