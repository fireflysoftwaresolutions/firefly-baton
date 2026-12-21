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
from collections.abc import Collection, Sequence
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
from baton_server.execution.application.ports import (
    ActivityRepository,
    DecisionRepository,
    LaneRepository,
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
from baton_server.execution.domain.work import Activity, Decision, Notice, ProgressRun, RunMessage, RunMode, Step
from baton_server.identity.domain.events import (
    DeviceCompromised,
    DeviceRevoked,
    MemberDeactivated,
    SessionTokensRevoked,
)
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import NotFound
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import OrgRole, Principal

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
    ) -> None:
        self._imports = imports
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

    @app_event_listener
    async def on_device_revoked(self, fact: DeviceRevoked) -> None:
        ids = await self.sessions.live_of_device(fact.org_id, fact.device_id)
        await self.sessions.end_sessions(
            fact.org_id, ids, EndReason.DEVICE_LOST if fact.lost else EndReason.TOKEN_REVOKED
        )

    @app_event_listener
    async def on_device_compromised(self, fact: DeviceCompromised) -> None:
        ids = await self.sessions.live_of_device(fact.org_id, fact.device_id)
        await self.sessions.end_sessions(fact.org_id, ids, EndReason.TOKEN_REVOKED)

    @app_event_listener
    async def on_tokens_revoked(self, fact: SessionTokensRevoked) -> None:
        await self.sessions.end_sessions(fact.org_id, fact.session_ids, EndReason.TOKEN_REVOKED)

    @app_event_listener
    async def on_member_deactivated(self, fact: MemberDeactivated) -> None:
        ids = await self.sessions.live_of_member(fact.org_id, fact.member_id)
        await self.sessions.end_sessions(fact.org_id, ids, EndReason.MEMBER_REMOVED)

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
