"""Session use cases: start or resume, heartbeat, end, branch and hooks state, lanes, status blocks, the session
log, notices and the session timers (ADR 0005, ADR 0017, claims.md P4 and P13, R27)."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from baton_protocol.problems import ProblemType
from baton_server.execution.application.ports import (
    ActivityRepository,
    CoordinationGateway,
    IdentityGateway,
    LaneRepository,
    NoticeQueue,
    ProjectResolver,
    RunRepository,
    SessionFilter,
    SessionLogRepository,
    SessionProject,
    SessionRepository,
    StatusRepository,
)
from baton_server.execution.domain.sessions import (
    EndReason,
    Lane,
    LaneOutcome,
    Liveness,
    Session,
    SessionLogLine,
    SessionTimers,
    StatusBlock,
)
from baton_server.execution.domain.work import Notice
from baton_server.identity.application.api import TokenSecret
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import Attribution, DeviceLabel, TrustLevel
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Forbidden, NotFound, ValidationFailed
from baton_server.shared.kernel.events import ChainRef, DomainEvent
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import OrgRole, Principal, Scope, Surface

NOTICES_PER_ANSWER = 10
TOKEN_KIND_SESSION = "session"  # noqa: S105 (a token kind, not a secret)


@dataclass(frozen=True, slots=True)
class SessionStartRequest:
    """``session.start`` as hooks, the CLI, MCP and the SDK send it."""

    host_kind: str
    host_session_id: str | None = None
    host_detected: str = "declared"
    host_version: str | None = None
    agent_label: str = ""
    remote: str | None = None
    path: str | None = None
    branch: str | None = None
    source: str | None = None
    hooks_state: str = "unknown"
    forked_from: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class StartedSession:
    session: Session
    token: TokenSecret | None
    resumed: bool
    project: SessionProject | None


class SessionService:
    def __init__(
        self,
        sessions: SessionRepository,
        lanes: LaneRepository,
        activities: ActivityRepository,
        runs: RunRepository,
        statuses: StatusRepository,
        session_log: SessionLogRepository,
        notices: NoticeQueue,
        projects: ProjectResolver,
        identity: IdentityGateway,
        coordination: CoordinationGateway,
        journal: Journal,
        clock: DatabaseClock,
    ) -> None:
        self._sessions = sessions
        self._lanes = lanes
        self._activities = activities
        self._runs = runs
        self._statuses = statuses
        self._log = session_log
        self._notices = notices
        self._projects = projects
        self._identity = identity
        self._coordination = coordination
        self._journal = journal
        self._clock = clock

    async def _record(self, session: Session, events: Sequence[DomainEvent], attribution: Attribution) -> None:
        if not events:
            return
        chain = ChainRef.project(session.project_id) if session.project_id else ChainRef.organization(session.org_id)
        await self._journal.record(session.org_id, chain, events, attribution, project_id=session.project_id)

    @staticmethod
    def attribution_of(session: Session, trust: TrustLevel | None = None) -> Attribution:
        return Attribution(
            org_id=session.org_id,
            trust=trust or session.trust,
            member_id=session.member_id,
            agent_id=session.agent_id,
            device_id=session.device_id,
            device_label=None if session.device_id else DeviceLabel.WEB_CONSOLE,
            session_id=session.id,
            service_account_id=session.service_account_id,
            on_behalf_of=session.on_behalf_member_id,
        )

    async def timers(self, org_id: uuid.UUID, project_id: uuid.UUID | None) -> SessionTimers:
        organization = await self._identity.organization(org_id)
        return SessionTimers(
            lease_time=await self._projects.lease_time(org_id, project_id),
            idle_after=dt.timedelta(minutes=organization.idle_after_minutes),
            stale_end=dt.timedelta(minutes=organization.stale_end_minutes),
        )

    # -- start
    async def start(self, principal: Principal, request: SessionStartRequest) -> StartedSession:
        """UC-2: a device (or runner, delegated, connector) token starts or resumes a session; a known live host
        session on the same device resumes; the session token is issued once."""
        if principal.session_id is not None and principal.token_kind == TOKEN_KIND_SESSION:
            raise Forbidden("A session token cannot start another session; use the device token.")
        if not principal.has_scope(Scope.CLAIMS) and not principal.has_scope(Scope.READ):
            raise Forbidden("The claims or read scope is required.")
        now = await self._clock.now()
        if request.host_session_id is not None:
            existing = await self._sessions.find_live(
                principal.org_id, principal.device_id, request.host_kind, request.host_session_id
            )
            if existing is not None and existing.member_id == principal.member_id:
                lease_time = await self._projects.lease_time(principal.org_id, existing.project_id)
                events = existing.resume(now=now, lease_time=lease_time, source=request.source or "resume")
                if request.branch:
                    events.extend(existing.change_branch(request.branch))
                await self._sessions.save(existing)
                await self._record(existing, events, self.attribution_of(existing))
                project = (
                    await self._projects.resolve(principal.org_id, request.remote, request.path)
                    if request.remote
                    else None
                )
                token = None
                if principal.device_id is not None:
                    token = await self._identity.issue_session_token(
                        principal, session_id=existing.id, device_id=principal.device_id, agent_id=existing.agent_id
                    )
                return StartedSession(existing, token, True, project)
        project = (
            await self._projects.resolve(principal.org_id, request.remote, request.path) if request.remote else None
        )
        agent, _ = await self._identity.resolve_agent(principal, host_kind=request.host_kind, label=request.agent_label)
        connector = principal.surface in (Surface.CLAUDE_CONNECTORS, Surface.CHATGPT_APP)
        liveness = (
            Liveness.CALLS
            if connector or principal.trust in (TrustLevel.SERVICE, TrustLevel.MCP_CONNECTOR)
            else Liveness.HEARTBEAT
        )
        cap = "advise" if principal.trust is TrustLevel.CLOUD_REPORTED else "none"
        lease_time = project.lease_time if project else await self._projects.lease_time(principal.org_id, None)
        session, events = Session.start(
            org_id=principal.org_id,
            session_id=uuid7(),
            agent_id=agent.id,
            host_kind=request.host_kind,
            liveness=liveness,
            trust=principal.trust,
            now=now,
            lease_time=lease_time,
            member_id=principal.member_id,
            service_account_id=principal.service_account_id,
            on_behalf_member_id=principal.on_behalf_of,
            device_id=principal.device_id,
            project_id=project.project_id if project else None,
            source_id=project.source_id if project else None,
            host_session_id=request.host_session_id,
            host_detected=request.host_detected,
            host_version=request.host_version,
            hooks_state=request.hooks_state,
            enforcement_cap=cap,
            branch=request.branch,
            forked_from=request.forked_from,
        )
        await self._sessions.add(session)
        token = None
        if principal.device_id is not None:
            token = await self._identity.issue_session_token(
                principal, session_id=session.id, device_id=principal.device_id, agent_id=agent.id
            )
        await self._record(session, events, self.attribution_of(session))
        return StartedSession(session, token, False, project)

    async def start_console_session(self, org_id: uuid.UUID, member_id: uuid.UUID) -> uuid.UUID:
        """The execution session behind a console sign-in (agent ``direct``, device web console)."""
        from baton_server.shared.kernel.principal import PrincipalKind

        principal = Principal(
            org_id=org_id,
            kind=PrincipalKind.MEMBER,
            scopes=frozenset({Scope.READ}),
            trust=TrustLevel.CONSOLE,
            surface=Surface.CONSOLE,
            member_id=member_id,
            device_label=DeviceLabel.WEB_CONSOLE,
        )
        agent, _ = await self._identity.resolve_agent(principal, host_kind="direct")
        now = await self._clock.now()
        session, events = Session.start(
            org_id=org_id,
            session_id=uuid7(),
            agent_id=agent.id,
            host_kind="direct",
            liveness=Liveness.CALLS,
            trust=TrustLevel.CONSOLE,
            now=now,
            lease_time=dt.timedelta(hours=8),
            member_id=member_id,
            hooks_state="none",
        )
        await self._sessions.add(session)
        await self._record(session, events, self.attribution_of(session))
        return session.id

    # -- the caller's own session --------------------------------------------------------------------------------
    async def own(self, principal: Principal, session_id: uuid.UUID) -> Session:
        """C-BE-12: a handle belongs to the caller: the session token's own session, or a session of the device
        token's device; anything else answers 404 like an unknown id."""
        session = await self._sessions.get(principal.org_id, session_id)
        if session is None:
            raise NotFound("session")
        if principal.session_id is not None and principal.session_id == session.id:
            return session
        if (
            principal.session_id is None
            and principal.device_id is not None
            and session.device_id == principal.device_id
        ):
            return session
        if (
            principal.session_id is None
            and principal.device_id is None
            and principal.member_id is not None
            and session.member_id == principal.member_id
        ):
            return session
        raise NotFound("session")

    async def visible(self, principal: Principal, session_id: uuid.UUID) -> Session:
        """Reading a session: one's own, or one of a project the caller may see (D51 for ended ones)."""
        session = await self._sessions.get(principal.org_id, session_id)
        if session is None:
            raise NotFound("session")
        if session.member_id == principal.member_id or principal.org_role in (OrgRole.ADMIN, OrgRole.AUDITOR):
            return session
        if session.project_id is not None and principal.can_see_project(session.project_id):
            now = await self._clock.now()
            if session.live or (session.ended_at is not None and now - session.ended_at <= dt.timedelta(hours=24)):
                return session
        raise NotFound("session")

    async def heartbeat(
        self,
        principal: Principal,
        session_id: uuid.UUID,
        *,
        activity: bool,
        branch: str | None = None,
        turn_started_at: dt.datetime | None = None,
    ) -> Session:
        """P4: one update of the session row; no scope lock, no claim row, no journal entry for the beat itself."""
        session = await self.own(principal, session_id)
        if not session.live:
            raise NotFound("session")
        now = await self._clock.now()
        lease_time = await self._projects.lease_time(principal.org_id, session.project_id)
        events = session.heartbeat(now=now, activity=activity, lease_time=lease_time, turn_started_at=turn_started_at)
        if branch:
            events.extend(session.change_branch(branch))
        await self._sessions.heartbeat(session)
        await self._record(session, events, self.attribution_of(session))
        return session

    async def renew_locks(self, principal: Principal, session: Session) -> int:
        """After the heartbeat commits: the member's work item locks on this branch, one per transaction (P4)."""
        if session.project_id is None or session.branch is None:
            return 0
        return await self._coordination.renew_locks_on_branch(
            principal, project_id=session.project_id, branch=session.branch
        )

    async def change_hooks_state(self, principal: Principal, session_id: uuid.UUID, hooks_state: str) -> Session:
        session = await self.own(principal, session_id)
        events = session.change_hooks_state(hooks_state)
        await self._sessions.save(session)
        await self._record(session, events, self.attribution_of(session))
        return session

    # -- end
    async def end(
        self, principal: Principal, session_id: uuid.UUID, *, reason: EndReason, admin_reason: str | None = None
    ) -> Session:
        """The host, the CLI, or an admin with a reason (P13)."""
        if reason is EndReason.ADMIN:
            if principal.org_role is not OrgRole.ADMIN:
                raise Forbidden("Only an admin ends another person's session.")
            if not admin_reason or not 10 <= len(admin_reason.strip()) <= 500:
                raise ValidationFailed(
                    "An admin ends a session with a reason of 10 to 500 characters.", slug=ProblemType.REASON_REQUIRED
                )
            session = await self._sessions.get(principal.org_id, session_id)
            if session is None:
                raise NotFound("session")
        else:
            session = await self.own(principal, session_id)
        if not session.live:
            return session
        return await self.end_session(session, reason=reason, attribution=principal.attribution())

    async def end_session(self, session: Session, *, reason: EndReason, attribution: Attribution) -> Session:
        """Claims first (their scopes locked before the session row), then activities, the run and the token."""
        released_waiting: list[tuple[int, int]] = []

        async def first_batch(at: dt.datetime) -> None:
            session.end(now=at, reason=reason)
            await self._sessions.save(session)

        released, waiting = await self._coordination.end_session(
            session.org_id, session.id, reason=reason.value, attribution=attribution, first_batch=first_batch
        )
        released_waiting.append((released, waiting))
        now = session.ended_at or await self._clock.now()
        events: list[DomainEvent] = []
        abandoned = 0
        for activity in await self._activities.open_of_session(session.org_id, session.id):
            events.append(activity.transition("abandon", now))
            await self._activities.save(activity)
            abandoned += 1
        orphaned: uuid.UUID | None = None
        run = await self._runs.live_of_session(session.org_id, session.id)
        if run is not None:
            based_on = run.version
            events.extend(run.orphan())
            await self._runs.save(run, based_on)
            orphaned = run.id
        for lane in await self._lanes.live_of_session(session.org_id, session.id):
            events.append(lane.end(now=now, outcome=LaneOutcome.LOST))
            await self._lanes.save(lane)
        events.append(
            session.ended_event(
                claims_released=released, waiting_removed=waiting, activities_abandoned=abandoned, run_orphaned=orphaned
            )
        )
        await self._identity.end_session_tokens(session.org_id, session.id)
        await self._record(session, events, attribution)
        return session

    async def live_of_device(self, org_id: uuid.UUID, device_id: uuid.UUID) -> list[uuid.UUID]:
        return await self._sessions.live_of_device(org_id, device_id)

    async def live_of_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> list[uuid.UUID]:
        return await self._sessions.live_of_member(org_id, member_id)

    async def end_sessions(self, org_id: uuid.UUID, session_ids: Sequence[uuid.UUID], reason: EndReason) -> int:
        ended = 0
        for session_id in session_ids:
            session = await self._sessions.get(org_id, session_id)
            if session is not None and session.live:
                await self.end_session(session, reason=reason, attribution=Attribution.system(org_id))
                ended += 1
        return ended

    async def sweep(self, org_id: uuid.UUID, limit: int = 500) -> int:
        """The session timers (every second, per organization): idle, stale, then ended after the stale timeout."""
        now = await self._clock.now()
        changed = 0
        for session_id in await self._sessions.due(org_id, now, limit):
            session = await self._sessions.get(org_id, session_id)
            if session is None or not session.live:
                continue
            timers = await self.timers(org_id, session.project_id)
            if session.stale_timeout_reached(now=now, timers=timers):
                await self.end_session(session, reason=EndReason.STALE_TIMEOUT, attribution=Attribution.system(org_id))
                changed += 1
                continue
            events = session.tick(now=now, timers=timers)
            if events:
                await self._sessions.save(session)
                await self._record(session, events, Attribution.system(org_id).with_trust(TrustLevel.SYSTEM))
                changed += 1
        return changed

    # -- reads
    async def list(self, principal: Principal, session_filter: SessionFilter, page: PageRequest) -> Page[Session]:
        """D51: other members' sessions only while live and for 24 hours after they end."""
        if session_filter.member_id not in (None, principal.member_id) and principal.org_role not in (
            OrgRole.ADMIN,
            OrgRole.AUDITOR,
        ):
            raise Forbidden("Another member's session history needs an admin or auditor.")
        return await self._sessions.list(principal.org_id, session_filter, page)

    # -- lanes, status, session log
    async def start_lane(
        self,
        principal: Principal,
        session_id: uuid.UUID,
        *,
        label: str,
        agent_type: str | None = None,
        host_agent_id: str | None = None,
        step_id: uuid.UUID | None = None,
        scope_patterns: tuple[str, ...] = (),
    ) -> Lane:
        session = await self.own(principal, session_id)
        if host_agent_id is not None:
            existing = await self._lanes.find_live(principal.org_id, session.id, host_agent_id)
            if existing is not None:
                return existing
        for pattern in scope_patterns:
            from baton_protocol.paths import InvalidPatternError, parse_pattern

            try:
                parse_pattern(pattern)
            except InvalidPatternError as error:
                raise ValidationFailed(error.detail, slug=ProblemType.INVALID_PATTERN) from error
        lane, event = Lane.start(
            org_id=principal.org_id,
            lane_id=uuid7(),
            session_id=session.id,
            label=label,
            now=await self._clock.now(),
            agent_type=agent_type,
            host_agent_id=host_agent_id,
            step_id=step_id,
            scope_patterns=scope_patterns,
        )
        await self._lanes.add(lane)
        await self._record(session, [event], self.attribution_of(session))
        return lane

    async def end_lane(
        self, principal: Principal, session_id: uuid.UUID, lane_id: uuid.UUID, outcome: LaneOutcome
    ) -> Lane:
        session = await self.own(principal, session_id)
        lane = await self._lanes.get(principal.org_id, lane_id)
        if lane is None or lane.session_id != session.id:
            raise NotFound("lane")
        event = lane.end(now=await self._clock.now(), outcome=outcome)
        await self._lanes.save(lane)
        await self._record(session, [event], self.attribution_of(session))
        return lane

    async def end_lane_by_host(
        self, principal: Principal, session: Session, host_agent_id: str, outcome: LaneOutcome
    ) -> Lane | None:
        lane = await self._lanes.find_live(principal.org_id, session.id, host_agent_id)
        if lane is None:
            return None
        event = lane.end(now=await self._clock.now(), outcome=outcome)
        await self._lanes.save(lane)
        await self._record(session, [event], self.attribution_of(session))
        return lane

    async def post_status(self, principal: Principal, session_id: uuid.UUID, text: str) -> StatusBlock:
        session = await self.own(principal, session_id)
        block, event = StatusBlock.post(
            org_id=principal.org_id,
            status_id=uuid7(),
            session_id=session.id,
            project_id=session.project_id,
            text=text,
            author_member_id=principal.member_id,
            now=await self._clock.now(),
        )
        await self._statuses.add(block)
        await self._record(session, [event], self.attribution_of(session))
        return block

    async def write_log_line(
        self,
        principal: Principal,
        *,
        project_id: uuid.UUID,
        outcome: str,
        branch: str | None,
        commits: tuple[str, ...],
    ) -> SessionLogLine:
        if not principal.can_see_project(project_id):
            raise NotFound("project")
        session = await self._sessions.get(principal.org_id, principal.session_id) if principal.session_id else None
        line, event = SessionLogLine.write(
            org_id=principal.org_id,
            line_id=uuid7(),
            project_id=project_id,
            outcome=outcome,
            author_member_id=principal.member_id,
            now=await self._clock.now(),
            session_id=principal.session_id,
            device_id=principal.device_id,
            agent_id=principal.agent_id or (session.agent_id if session else None),
            branch=branch,
            commits=commits,
        )
        await self._log.add(line)
        await self._journal.record(
            principal.org_id, ChainRef.project(project_id), [event], principal.attribution(), project_id=project_id
        )
        return line

    # -- notices
    async def add_notice(
        self, org_id: uuid.UUID, session_id: uuid.UUID, kind: str, summary: str, ref: str | None = None
    ) -> None:
        """``summary`` comes from a baton template whose slots were sanitized or framed by the caller."""
        await self._notices.add(Notice(org_id, uuid7(), session_id, kind, summary[:300], await self._clock.now(), ref))

    async def take_notices(self, org_id: uuid.UUID, session_id: uuid.UUID) -> list[Notice]:
        """Each pending notice once, in the session's next answer (ADR 0007)."""
        return await self._notices.take(org_id, session_id, NOTICES_PER_ANSWER)
