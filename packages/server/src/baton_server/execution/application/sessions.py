"""Session use cases: start or resume, heartbeat, end, branch and hooks state, lanes, status blocks, the session
log, notices, presence and the session timers (ADR 0005, ADR 0017, claims.md P4 and P13, R27).

Each method runs in the unit of work its handler opened; it records one journal entry per fact in that unit. Times
are the database's (``DatabaseClock``), never the process clock.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from pyfly.container import Provider, service
from pyfly.data.transaction import after_commit

from baton_protocol.ids import encode
from baton_protocol.paths import InvalidPatternError, parse_pattern
from baton_protocol.problems import ProblemType
from baton_server.coordination.application.api import Adoption, LockCause
from baton_server.execution.application.handoff_reactions import ParkedClaimAdoption
from baton_server.execution.application.notices import OVERLAP, rendered
from baton_server.execution.application.ports import (
    ActivityRepository,
    CoordinationGateway,
    GitSource,
    IdentityGateway,
    InboxGateway,
    LaneRepository,
    LedgerGateway,
    NoticeQueue,
    ProjectResolver,
    RunRepository,
    SessionFilter,
    SessionLogRepository,
    SessionProject,
    SessionRepository,
    SessionStepStops,
    SourceRef,
    StatusRepository,
)
from baton_server.execution.application.views import session_ref
from baton_server.execution.domain.sessions import (
    LOG_OUTCOME_LIMIT,
    STATUS_LIMIT,
    EndReason,
    Lane,
    LaneOutcome,
    Liveness,
    Session,
    SessionLogLine,
    SessionState,
    SessionTimers,
    StatusBlock,
    WorkPlace,
)
from baton_server.execution.domain.work import Activity, ActivityState, Notice, ProgressRun, StepState
from baton_server.identity.application.api import (
    ConsoleSessionReader,
    ConsoleSessionStarter,
    HistoryOperation,
    TokenSecret,
)
from baton_server.journal.application.api import AsOf, Journal
from baton_server.shared.kernel.assignment import DIRECT_HOST
from baton_server.shared.kernel.attribution import Attribution, DeviceLabel, TrustLevel
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Conflict, Forbidden, NotFound, Unauthorized, ValidationFailed
from baton_server.shared.kernel.events import ChainRef, EntryDraft
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import (
    DIRECT_SESSION_REFUSED,
    OrgRole,
    Principal,
    PrincipalKind,
    ProjectRole,
    Scope,
    Surface,
)
from baton_server.shared.kernel.text import sanitize_inline

NOTICES_PER_ANSWER = 10
TOKEN_KIND_SESSION = "session"  # noqa: S105 (a token kind, not a secret)
TOKEN_KIND_ADMIN = "admin"  # noqa: S105 (a token kind, not a secret)
VISIBLE_AFTER_END = dt.timedelta(hours=24)
CONSOLE_LEASE = dt.timedelta(hours=8)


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
    place: WorkPlace | None = None
    project_id: uuid.UUID | None = None
    """The project the session is started for: one the member may see; its place and its repository are sources of
    it."""
    outage_from: dt.datetime | None = None
    """An outage replay's only: the start its device buffered for a session born offline, which the session keeps
    when this start creates it (D456); a start that resumes a live session leaves the session's as it is."""
    cloud: bool = False
    """A cloud session's start (R38.8, D30): it runs on the member's cloud device for its host, with trust
    ``cloud_reported``, and only advises."""


@dataclass(frozen=True, slots=True)
class SessionWork:
    """What a live session works on, read in its heartbeat's unit, for the work item locks P4 renews after it
    commits: ``worked`` maps an item to the work that renews its lock (an activity, a step), ``activity_items`` the
    session's open activities to their items."""

    project_id: uuid.UUID
    branch: str | None
    worked: Mapping[uuid.UUID, LockCause]
    activity_items: Mapping[uuid.UUID, uuid.UUID]


@dataclass(frozen=True, slots=True)
class StartedSession:
    """``adoption``: the claims parked for the member in the project that this start adopted (claims.md P16), for
    the briefing's ``adopted_claims``; None when the session has no member or no project."""

    session: Session
    token: TokenSecret | None
    resumed: bool
    project: SessionProject | None
    adoption: Adoption | None = None


@dataclass(frozen=True, slots=True)
class RevokedSessions:
    """What a revocation's session ends ended (ADR 0052 decision 1): the live sessions it ended and the claims they
    released, carried ones included; ``device.revoked`` counts both."""

    sessions_ended: int
    claims_released: int


WITHHELD = (
    "Other members' sessions that ended more than 24 hours ago are left out: only an admin or an auditor reads them, "
    "with an access reason."
)
"""``SessionPage.withheld``: why a page read as of a past moment leaves sessions out (D51, R51.6). The sentence is
fixed: it names no member, no session and no count."""


@dataclass(frozen=True, slots=True)
class SessionsPage(Page[Session]):
    """A page of ``listSessions``. ``withheld``: the read, as of a past moment, left out at least one session of
    another member that has ended more than 24 hours before the read (``SessionPage.withheld``)."""

    withheld: bool = False


@dataclass(frozen=True, slots=True)
class SessionQuery:
    """``listSessions``: ``member`` and ``device`` filters name another member's history only for admins and
    auditors with a reason (D51)."""

    project_id: uuid.UUID | None = None
    member_id: uuid.UUID | None = None
    device_id: uuid.UUID | None = None
    live: bool | None = None
    state: SessionState | None = None
    access_reason: str | None = None


@service
class SessionService(ConsoleSessionStarter, ConsoleSessionReader):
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
        ledger: LedgerGateway,
        journal: Journal,
        clock: DatabaseClock,
        adoption: ParkedClaimAdoption | None = None,
        step_stops: Provider[SessionStepStops] | None = None,
        inbox: InboxGateway | None = None,
    ) -> None:
        """``adoption`` runs P16 inside the start unit; a slice without coordination starts sessions without it.
        ``step_stops`` leaves the steps a session ran unverified when it ends (ADR 0037). ``inbox`` tells a person
        an admin stopped her session (R17.9)."""
        self._step_stops = step_stops
        self._inbox = inbox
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
        self._ledger = ledger
        self._journal = journal
        self._clock = clock
        self._adoption = adoption

    async def _record(self, session: Session, events: Sequence[EntryDraft], attribution: Attribution) -> None:
        if not events:
            return
        chain = ChainRef.project(session.project_id) if session.project_id else ChainRef.organization(session.org_id)
        await self._journal.record(session.org_id, chain, events, attribution, project_id=session.project_id)

    @staticmethod
    def attribution_of(session: Session, trust: TrustLevel | None = None) -> Attribution:
        """Who wrote in the session's name: its member, agent, device and session, with ``trust``, the writing call's
        (contracts/events.md "Trust levels", D752: a write at ``/mcp`` is ``mcp_device`` in a session the hooks
        started); the session's starting trust only for the session's own start."""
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

    async def current_activity(self, session: Session) -> Activity | None:
        """The session's running or paused activity, the newest when there are several: the work a commit made in
        the session belongs to (R33.2)."""
        return (await self._activities.current_of_sessions(session.org_id, [session.id])).get(session.id)

    async def count_activity(self, session: Session, at: dt.datetime) -> None:
        """An event of the session at ``at`` counts to its active time (R36.1): a hook event, an MCP tool call or a
        REST call with its token at its server time, a replayed event at the time its device buffered it. It extends
        the session's interval or starts the next, in the session's project and the work it ran at ``at``: its current
        activity, that activity's item and its step when the activity ran then (``Activity.runs_at``), else none."""
        activity = await self.current_activity(session)
        work = activity if activity is not None and activity.runs_at(at) else None
        await self._ledger.record_activity(
            session,
            at=at,
            item_id=work.item_id if work is not None else None,
            activity_id=work.id if work is not None else None,
            step_id=work.step_id if work is not None else None,
        )

    async def timers(self, org_id: uuid.UUID, project_id: uuid.UUID | None) -> SessionTimers:
        organization = await self._identity.organization(org_id)
        return SessionTimers(
            lease_time=await self._projects.lease_time(org_id, project_id),
            idle_after=dt.timedelta(minutes=organization.idle_after_minutes),
            stale_end=dt.timedelta(minutes=organization.stale_end_minutes),
        )

    # -- start -------------------------------------------------------------------------------------------------------

    async def start(self, principal: Principal, request: SessionStartRequest) -> StartedSession:
        """UC-2: a device (or delegated, connector) token starts or resumes a session; a known live host session on
        the same device resumes; the session token is issued once per start (a replayed start revokes the token
        issued under its key and issues a new one, ADR 0024)."""
        if principal.session_id is not None and principal.token_kind == TOKEN_KIND_SESSION:
            raise Forbidden("A session token cannot start another session; use the device token.")
        if principal.member_id is None:
            raise Forbidden("A baton session belongs to a person: a service token acting for nobody opens none.")
        if not principal.has_scope(Scope.CLAIMS):
            raise Forbidden("The claims scope is required.", slug=ProblemType.INSUFFICIENT_SCOPE)
        if principal.device_id is not None and not await self._identity.device_active(
            principal.org_id, principal.device_id
        ):
            # A revocation that locked the device first has revoked the token this start authenticated with.
            raise Unauthorized("The token was revoked.", slug=ProblemType.TOKEN_REVOKED)
        if request.cloud:
            principal = await self._identity.cloud_principal(principal, host_kind=request.host_kind)
        now = await self._clock.now()
        project = await self._projects.resolve(principal, request.remote, request.path) if request.remote else None
        if request.project_id is not None:
            project = await self._named(principal, request.project_id, project)
        place, project = await self._place(principal, await self._start_place(principal, request, project), project)
        if request.host_session_id is not None:
            existing = await self._sessions.find_live(
                principal.org_id, principal.device_id, request.host_kind, request.host_session_id
            )
            if existing is not None and existing.member_id == principal.member_id:
                if request.project_id is not None and existing.project_id != request.project_id:
                    raise ValidationFailed(
                        "This host session is live in another project; end it or start another host session there.",
                        errors=[("/project", "the live host session works in another project")],
                    )
                return await self._resume(principal, existing, request, project, now)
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
            place=place,
            outage_from=request.outage_from,
        )

        async def write() -> None:
            await self._sessions.add(session)
            await self._record(session, events, self.attribution_of(session, principal.trust))

        adoption = await self._written(session, write, principal.trust)
        if adoption is not None and adoption.remaining:
            await self._adopt_after_commit(session, principal.trust, tell=False)
        token = await self._issue(principal, session)
        return StartedSession(session, token, False, project, adoption)

    async def live_host_session(self, principal: Principal, request: SessionStartRequest) -> Session | None:
        """The live session ``request``'s host session already has on the caller's device, as it is: what a later
        call of a split replay acts in, since a replay never resumes a session or extends its lease (P15). None when
        the start names no host session or the device has none live."""
        if request.host_session_id is None or principal.device_id is None:
            return None
        found = await self._sessions.find_live(
            principal.org_id, principal.device_id, request.host_kind, request.host_session_id
        )
        return found if found is not None and found.member_id == principal.member_id else None

    async def _named(self, principal: Principal, project_id: uuid.UUID, found: SessionProject | None) -> SessionProject:
        """The project a start names: unknown and invisible projects answer the same 404 (R1.5); a repository remote
        the start also sends must be a source of it."""
        if project_id not in await self._projects.visible(principal):
            raise NotFound("project")
        source_id = found.source_id if found is not None else None
        if found is not None and found.project_id != project_id:
            ref = None
            if found.source_id is not None:
                ref = (await self._projects.source_refs(principal.org_id, [found.source_id])).get(found.source_id)
            if ref is None or project_id not in ref.project_ids:
                raise ValidationFailed(
                    "The repository is not a source of the named project.",
                    errors=[("/project", "the repository is a source of another project")],
                )
        keys = await self._projects.keys(principal.org_id, [project_id])
        lease_time = await self._projects.lease_time(principal.org_id, project_id)
        return SessionProject(project_id, source_id, keys.get(project_id, ""), lease_time)

    async def _start_place(
        self, principal: Principal, request: SessionStartRequest, project: SessionProject | None
    ) -> WorkPlace | None:
        """Where a start works: the place it names; for a start that names a project and neither a place nor a
        repository remote (an SDK program's, another API client's or ``baton_session``'s), the project's first bound
        source, so its edits are checked against the claims there (D1141); None for a project with no source yet."""
        if request.place is not None or request.remote or request.project_id is None or project is None:
            return request.place
        source_id = await self._projects.first_source(principal.org_id, project.project_id)
        return WorkPlace(source_id=source_id) if source_id is not None else None

    async def _place(
        self, principal: Principal, place: WorkPlace | None, project: SessionProject | None
    ) -> tuple[WorkPlace | None, SessionProject | None]:
        """A session's place names a source of its project (ADR 0044 decision 11), which becomes the session's source
        when its project came without one. A session that found no project from a repository remote or a named
        project works in the one visible project its place's source is bound to, if there is one."""
        if place is None or place.source_id is None:
            return place, project
        ref = await self._source(principal, place.source_id)
        if project is not None:
            if project.project_id not in ref.project_ids:
                raise ValidationFailed(
                    "The place's source is not a source of the session's project.",
                    errors=[("/place/source", "not bound to the project")],
                )
            if project.source_id is None:
                project = dataclasses.replace(project, source_id=ref.id)
            return place, project
        visible = ref.project_ids & await self._projects.visible(principal)
        if len(visible) != 1:
            return place, None
        (project_id,) = visible
        keys = await self._projects.keys(principal.org_id, [project_id])
        lease_time = await self._projects.lease_time(principal.org_id, project_id)
        return place, SessionProject(project_id, ref.id, keys.get(project_id, ""), lease_time)

    async def _place_in(self, principal: Principal, place: WorkPlace, project_id: uuid.UUID | None) -> WorkPlace:
        """A place written later (a heartbeat, a log line) names a source of the project it is written in."""
        if place.source_id is not None:
            ref = await self._source(principal, place.source_id)
            if project_id is not None and project_id not in ref.project_ids:
                raise ValidationFailed(
                    "The place's source is not a source of this project.",
                    errors=[("/place/source", "not bound to the project")],
                )
        return place

    async def _source(self, principal: Principal, source_id: uuid.UUID) -> SourceRef:
        ref = (await self._projects.source_refs(principal.org_id, [source_id])).get(source_id)
        if ref is None or not ref.project_ids & await self._projects.visible(principal):
            raise ValidationFailed("No such source.", errors=[("/place/source", "unknown source")])
        return ref

    async def _written(
        self, session: Session, write: Callable[[], Awaitable[None]], trust: TrustLevel
    ) -> Adoption | None:
        """Write the session row, after the park key and the parked claims' scope locks when the session adopts
        them (P16: the lock order puts every advisory lock before a row lock); ``trust`` is the calling write's."""
        if self._adoption is None:
            await write()
            return None
        return await self._adoption.adopt(session, self.attribution_of(session, trust), write)

    async def _resume(
        self,
        principal: Principal,
        session: Session,
        request: SessionStartRequest,
        project: SessionProject | None,
        now: dt.datetime,
    ) -> StartedSession:
        lease_time = await self._projects.lease_time(principal.org_id, session.project_id)
        events = session.resume(now=now, lease_time=lease_time, source=request.source or "resume")
        if request.branch:
            events.extend(session.change_branch(request.branch))
        if request.place is not None:
            place, _ = await self._place(principal, request.place, project)
            events.extend(session.change_place(place or WorkPlace()))

        async def write() -> None:
            await self._sessions.save(session)
            await self._record(session, events, self.attribution_of(session, principal.trust))

        adoption = await self._written(session, write, principal.trust)
        if adoption is not None and adoption.remaining:
            await self._adopt_after_commit(session, principal.trust, tell=False)
        return StartedSession(session, await self._issue(principal, session), True, project, adoption)

    async def _adopt_after_commit(self, session: Session, trust: TrustLevel, *, tell: bool) -> None:
        """P16's later batches, once the calling unit commits (claims.md P16): the scopes a start left beyond its 50,
        or every parked claim of a session back from stale, which ``tell`` announces with a session notice; journaled
        with the trust of the call that started them. A failure there is logged by pyfly and never undoes the start
        or the beat."""
        adoption = self._adoption
        if adoption is None or session.member_id is None or session.project_id is None:
            return
        attribution = self.attribution_of(session, trust)

        async def told(batch: Adoption) -> None:
            if batch.claims:
                summary = f"baton: this session took over {len(batch.claims)} claims parked for you after a handoff"
                await self.add_notice(session.org_id, session.id, "handoff", summary, encode("clm", batch.claims[0].id))

        async def adopt() -> None:
            await adoption.adopt_rest(session, attribution, on_batch=told if tell else None)

        await after_commit(adopt)

    async def _issue(self, principal: Principal, session: Session) -> TokenSecret | None:
        if principal.device_id is None:
            return None
        return await self._identity.issue_session_token(
            principal, session_id=session.id, device_id=principal.device_id, agent_id=session.agent_id
        )

    async def start_console_session(self, org_id: uuid.UUID, member_id: uuid.UUID) -> uuid.UUID:
        """The execution session behind a console sign-in (agent ``direct``, device web console), in the open unit."""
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
        session, events = Session.start(
            org_id=org_id,
            session_id=uuid7(),
            agent_id=agent.id,
            host_kind="direct",
            liveness=Liveness.CALLS,
            trust=TrustLevel.CONSOLE,
            now=await self._clock.now(),
            lease_time=CONSOLE_LEASE,
            member_id=member_id,
            hooks_state="none",
        )
        await self._sessions.add(session)
        await self._record(session, events, self.attribution_of(session))
        return session.id

    async def end_console_session(self, org_id: uuid.UUID, session_id: uuid.UUID, *, replaced: bool = False) -> None:
        """Sign-out ends the execution session behind the console sign-in, end reason ``console_logout``, in the open
        unit, attributed to the sign-in's member in it; a step-up sign-in that replaces the console session
        (``replaced``) ends it ``console_replaced``. A session that ended already, or is gone, is left as it is."""
        session = await self._sessions.get(org_id, session_id)
        if session is None or not session.live:
            return
        reason = EndReason.CONSOLE_REPLACED if replaced else EndReason.CONSOLE_LOGOUT
        await self.end_session(session, reason=reason, attribution=self.attribution_of(session))

    async def console_session_ref(self, org_id: uuid.UUID, session_id: uuid.UUID) -> Mapping[str, Any] | None:
        """The ``SessionRef`` of the execution session getMe names: the one behind a console sign-in (R17.8, D615), or
        the one a session token acts in; read in the open unit; None when it is gone."""
        session = await self._sessions.get(org_id, session_id)
        return session_ref(session) if session is not None else None

    # -- the caller's own session and visibility --------------------------------------------------------------------

    async def refuse_viewer(self, principal: Principal, project_id: uuid.UUID | None, what: str) -> None:
        """A viewer of the project, and their agents, read it only (D200, D206): their session starts no lanes and
        no runs there (403)."""
        if project_id is not None and await self._projects.role_of(principal, project_id) is ProjectRole.VIEWER:
            raise Forbidden(f"You view this project, so you cannot {what} in it.")

    async def refuse_marked_viewer(self, principal: Principal, *project_ids: uuid.UUID | None) -> None:
        """A write whose operation refuses viewers (``Principal.viewer_refused``, which the REST filter and the
        ``/mcp`` dispatcher set from the contract, ADR 0048) answers 403 to a viewer of a project it writes in, and to
        their agents, as ``ProjectAccess.require`` does; the role is read now, so a member lowered to viewer is
        refused at once."""
        if not principal.viewer_refused:
            return
        for project_id in dict.fromkeys(project for project in project_ids if project is not None):
            if await self._projects.role_of(principal, project_id) is ProjectRole.VIEWER:
                raise Forbidden(
                    "You view this project, so you cannot change it.", extensions={"role": ProjectRole.VIEWER.value}
                )

    async def own(self, principal: Principal, session_id: uuid.UUID, *, lock: bool = False) -> Session:
        """C-BE-12, the member-scoped read: for the console, any session of its member's (D615: the console's
        principal also names its sign-in's own session, which reaches no further); the session token's own session;
        a session of the device token's device; or (no session, no device) any session of the caller's member;
        anything else answers 404 like an unknown id. For reads of the member's own sessions and the end of one the
        person asks for; a write that acts in or for a session reads it with ``acting``, and ``binds`` keeps the
        console to its own sign-in's session there. ``lock`` reads it with its row locked until the unit ends."""
        read = self._sessions.locked if lock else self._sessions.get
        session = await read(principal.org_id, session_id)
        if session is None:
            raise NotFound("session")
        if principal.console_session_id is not None:
            if principal.member_id is not None and session.member_id == principal.member_id:
                return session
            raise NotFound("session")
        if principal.session_id is not None:
            if principal.session_id == session.id:
                return session
            raise NotFound("session")
        if principal.device_id is not None:
            if session.device_id == principal.device_id:
                return session
            raise NotFound("session")
        if principal.member_id is not None and session.member_id == principal.member_id:
            return session
        raise NotFound("session")

    @staticmethod
    def acting_in(principal: Principal, session: Session) -> Principal:
        """The caller acting as one of its own sessions (C-BE-13): the session and its agent join the principal, so
        the session's claims count as its own and every entry the call journals names both. A token already bound
        to that session, and its lane, stay as they are."""
        if principal.session_id == session.id:
            return principal
        return dataclasses.replace(principal, session_id=session.id, agent_id=session.agent_id)

    async def acting(self, principal: Principal, session_id: uuid.UUID, *, lock: bool = False) -> Session:
        """The session a write acts in or for (D613): one the caller may act in (``binds``); any other, a session of
        the member's on another device included, answers 404 like an unknown id."""
        session = await self.own(principal, session_id, lock=lock)
        self.refuse_direct_at_mcp(principal, session)
        if not self.binds(principal, session):
            raise NotFound("session")
        return session

    async def member_scoped(self, principal: Principal, session_id: uuid.UUID) -> Session:
        """The session a caller ends or carries its run into (D615, D617): ``own``'s member-scoped read, so the
        person in the console reaches any session of hers; a service account acting for the member (a delegated
        token) also needs ``binds``, so it never names the member's laptop session. Any other session answers 404
        like an unknown id."""
        session = await self.own(principal, session_id)
        if principal.service_account_id is not None and not self.binds(principal, session):
            raise NotFound("session")
        return session

    @staticmethod
    def refuse_direct_at_mcp(principal: Principal, session: Session) -> None:
        """403 for an MCP call with a device token that names its device's direct session (host kind ``direct``):
        the person herself never acts at ``/mcp``, by her session's token or by the device token (contracts/mcp.md
        "Sessions", D728). REST, where the CLI in a terminal is that session, is unchanged."""
        if principal.trust is TrustLevel.MCP_DEVICE and session.host_kind == DIRECT_HOST:
            raise Forbidden(DIRECT_SESSION_REFUSED)

    @staticmethod
    def binds(principal: Principal, session: Session) -> bool:
        """Whether the caller may act in ``session``, one of its member's (contracts/mcp.md "Sessions"): the session
        token's own session; a session of the device token's device (a connector's sessions run on its connector
        device), except at ``/mcp`` its direct session (``refuse_direct_at_mcp``); or, for a caller with no session
        and no device, a deviceless session its own service account started (a delegated token's
        ``baton_session``, which issues no session token; a service token acting for nobody opens no session, D614).
        ``own``'s fallback to any session of the caller's member does not bind: a delegated token or a console
        without a baton session would take on another device's session and its agent, and the journal would name
        that agent for what it did."""
        if principal.session_id is not None:
            return principal.session_id == session.id
        if principal.device_id is not None:
            if principal.trust is TrustLevel.MCP_DEVICE and session.host_kind == DIRECT_HOST:
                return False
            return session.device_id == principal.device_id
        return (
            session.device_id is None
            and principal.service_account_id is not None
            and session.service_account_id == principal.service_account_id
        )

    async def act_in(self, principal: Principal, session_id: uuid.UUID) -> Principal:
        """The caller acting in the live session it names, when ``binds`` says it may. Anything else, and a session
        that has ended, answers 404 like an unknown id, and the caller stays as it was."""
        session = await self.own(principal, session_id)
        self.refuse_direct_at_mcp(principal, session)
        if not self.binds(principal, session) or not session.live:
            raise NotFound("session")
        return self.acting_in(principal, session)

    async def visible(
        self, principal: Principal, session_id: uuid.UUID, *, access_reason: str | None = None
    ) -> Session:
        """Reading a session (D51): one's own always; another member's while live and for 24 hours after it ends,
        to readers of its project; older ones only to an admin or auditor with a reason, which is journaled."""
        session = await self._sessions.get(principal.org_id, session_id)
        if session is None:
            raise NotFound("session")
        if session.member_id is not None and session.member_id == principal.member_id:
            return session
        now = await self._clock.now()
        recent = session.live or (session.ended_at is not None and now - session.ended_at <= VISIBLE_AFTER_END)
        if principal.org_role in (OrgRole.ADMIN, OrgRole.AUDITOR):
            if not recent and session.member_id is not None:
                await self._identity.permit_history_read(
                    principal,
                    subject_member_id=session.member_id,
                    operation=HistoryOperation.GET_SESSION.value,
                    filters=["session"],
                    reason_header=access_reason,
                )
            return session
        if recent and session.project_id is not None and session.project_id in await self.visible_projects(principal):
            return session
        raise NotFound("session")

    async def list(
        self, principal: Principal, query: SessionQuery, page: PageRequest, *, moment: AsOf | None = None
    ) -> SessionsPage:
        """D51: others' sessions only while live and for 24 hours after they end; a member or device filter that
        names another member's history needs the admin or auditor role and the access reason. As of ``moment``, the
        sessions that matched then, each as it stood then; the rights, and those 24 hours, are counted from now."""
        member = query.member_id
        other = member is not None and member != principal.member_id
        if query.device_id is not None and not other:
            other = principal.device_id != query.device_id and principal.org_role in (OrgRole.ADMIN, OrgRole.AUDITOR)
        if other and principal.org_role not in (OrgRole.ADMIN, OrgRole.AUDITOR):
            raise Forbidden("Another member's session history needs an admin or auditor.")
        if other and member is not None:
            filters = [name for name, value in (("member", member), ("device", query.device_id)) if value is not None]
            await self._identity.permit_history_read(
                principal,
                subject_member_id=member,
                operation=HistoryOperation.LIST_SESSIONS.value,
                filters=filters,
                reason_header=query.access_reason,
            )
        live_states = (SessionState.ACTIVE, SessionState.IDLE, SessionState.STALE)
        if query.state is not None:
            states: tuple[SessionState, ...] = (query.state,)
        elif query.live is True:
            states = live_states
        elif query.live is False:
            states = (SessionState.ENDED,)
        else:
            states = (*live_states, SessionState.ENDED)
        own_history = member == principal.member_id and member is not None
        ended_since = None if other or own_history else await self._clock.now() - VISIBLE_AFTER_END
        found = await self._sessions.list(
            principal.org_id,
            SessionFilter(
                project_id=query.project_id,
                member_id=member,
                device_id=query.device_id,
                states=states,
                ended_since=ended_since,
            ),
            page,
            moment=moment,
        )
        visible = await self.visible_projects(principal)
        items = [s for s in found.items if other or own_history or sees(principal, s.project_id, s.member_id, visible)]
        withheld = False
        if moment is not None and ended_since is not None:
            items, withheld = await self._within_window(principal, items, ended_since, query.access_reason)
        return SessionsPage(items, found.next_cursor, withheld)

    async def _within_window(
        self, principal: Principal, items: list[Session], ended_since: dt.datetime, reason: str | None
    ) -> tuple[list[Session], bool]:
        """As of a past moment, others' sessions that have ended over 24 hours before now, counted on their row of
        today, as today's rights decide (D51, D81): an admin or auditor who gives the access reason reads them, one
        access.member_history_read entry per member whose history it shows; anyone else reads them left out. Answers
        the sessions shown and whether any was left out."""
        others = [s.id for s in items if s.member_id != principal.member_id]
        today = await self._sessions.many(principal.org_id, others) if others else {}
        beyond = {
            session_id
            for session_id, session in today.items()
            if session.state is SessionState.ENDED and session.ended_at is not None and session.ended_at < ended_since
        }
        if not beyond:
            return items, False
        if principal.org_role in (OrgRole.ADMIN, OrgRole.AUDITOR) and reason is not None:
            for member in dict.fromkeys(s.member_id for s in items if s.id in beyond and s.member_id is not None):
                await self._identity.permit_history_read(
                    principal,
                    subject_member_id=member,
                    operation=HistoryOperation.LIST_SESSIONS.value,
                    filters=["as_of"],
                    reason_header=reason,
                )
            return items, False
        return [s for s in items if s.id not in beyond], True

    async def visible_projects(self, principal: Principal) -> frozenset[uuid.UUID]:
        return await self._projects.visible(principal)

    async def require_run_project(self, principal: Principal, run: ProgressRun, session: Session | None = None) -> None:
        """A session runs only its own project's runs (R54.12, D537, D542): ``session`` (else the one the token names)
        working in another project than the run's answers 409 ``run-in-another-project`` naming the run's project by
        name and key, also when its person and agent are the step's responsible or its person owns the run. The
        caller has read the run past its 404 (M3228), so the name reaches only one who may see the run. A call in no
        session, a run in no project, and the console's own sign-in session pass: that session works in no project,
        so the person in the console runs, resumes and carries the runs of any project she may see from it (D654); a
        session of hers in another project that the console names, as a carry's target, answers the 409 (D655)."""
        await self.require_run_project_id(principal, run.project_id, session)

    async def require_run_project_id(
        self, principal: Principal, project_id: uuid.UUID | None, session: Session | None = None
    ) -> None:
        """``require_run_project`` for a run of ``project_id`` that is not stored yet (``startRun`` and
        ``startPlaybookRun``, D646): the same 409 ``run-in-another-project`` naming the project, which the caller has
        read past its 404."""
        if project_id is None:
            return
        if session is None and principal.session_id is not None:
            session = await self._sessions.get(principal.org_id, principal.session_id)
        if session is None or session.project_id == project_id or _console_sign_in(principal, session):
            return
        project = (await self._projects.project_names(principal.org_id, [project_id])).get(project_id)
        key, name = (project.key, project.name) if project is not None else ("", "")
        raise Conflict(
            ProblemType.RUN_IN_ANOTHER_PROJECT,
            f"This run belongs to {sanitize_inline(name)} ({sanitize_inline(key)}): start, close, resume or carry its "
            "steps from a session in that project.",
            extensions={"run_project": {"id": encode("prj", project_id), "key": key, "name": name}},
        )

    async def _require_step_project(self, principal: Principal, session: Session, step_id: uuid.UUID) -> None:
        """The run step a lane takes: 404 when it is unknown or its run is one the caller may not see (R1.5), then
        the run's project rule (``require_run_project``)."""
        site = (await self._runs.step_sites(principal.org_id, [step_id])).get(step_id)
        run = await self._runs.get(principal.org_id, site[0]) if site is not None else None
        if run is None or not sees_run(principal, run, await self.visible_projects(principal)):
            raise NotFound("step")
        await self.require_run_project(principal, run, session)

    async def git_source(self, principal: Principal, remote: str, paths: Sequence[str]) -> GitSource | None:
        """The git source of a repository remote whatever its bindings, with the project of each of ``paths``; None
        when it is not coordinated (R2.3, R2.4, hooks.md "Git hooks")."""
        return await self._projects.git_source(principal, remote, paths)

    # -- heartbeat, branch and hooks state --------------------------------------------------------------------------

    async def heartbeat(
        self,
        principal: Principal,
        session_id: uuid.UUID,
        *,
        activity: bool,
        branch: str | None = None,
        turn_started_at: dt.datetime | None = None,
        place: WorkPlace | None = None,
    ) -> Session:
        """P4: one update of the session row; no scope lock, no claim row, no journal entry for the beat itself
        (a state change it causes is journaled). The row is read locked: the beat writes the state it decided on,
        so it decides on the state a concurrent unit (the sweeper turning the session idle or stale) committed,
        never on the one before it, which it would write back without a journal entry."""
        session = await self.acting(principal, session_id, lock=True)
        if not session.live:
            raise NotFound("session")
        was_stale = session.state is SessionState.STALE
        now = await self._clock.now()
        lease_time = await self._projects.lease_time(principal.org_id, session.project_id)
        events = session.heartbeat(now=now, activity=activity, lease_time=lease_time, turn_started_at=turn_started_at)
        if branch:
            events.extend(session.change_branch(branch))
        if place is not None:
            checked = await self._place_in(principal, place, session.project_id)
            events.extend(session.change_place(checked))
        await self._sessions.heartbeat(session)
        await self._record(session, events, self.attribution_of(session, principal.trust))
        if was_stale and session.state is not SessionState.STALE:
            await self._adopt_after_commit(session, principal.trust, tell=True)
        if session.liveness is Liveness.CALLS:
            await self._renew_connector_claims_after_commit(session, principal.trust)
        return session

    async def _renew_connector_claims_after_commit(self, session: Session, trust: TrustLevel) -> None:
        """ADR 0040: a call of a connector session renews its connector claims at half-life once the call's unit
        commits, in a unit of coordination's own, since the beat takes no scope lock (P4); journaled as the call. A
        failure there is logged by pyfly and never undoes the call."""
        attribution = self.attribution_of(session, trust)

        async def renew() -> None:
            await self._coordination.renew_connector_claims(session.org_id, session.id, attribution)

        await after_commit(renew)

    async def work_of(self, session: Session) -> SessionWork | None:
        """In the heartbeat's or call's unit (P4, R24.2): what this session works on, whatever kind of work it is:
        the items it runs an activity in, the item whose run has a step it runs, the items of its activities (a
        claim it holds on one of them), and for code the branch its place names. None for a session with no member
        or no project, whose heartbeat renews no lock."""
        if session.project_id is None or session.member_id is None:
            return None
        worked: dict[uuid.UUID, LockCause] = {}
        activities = await self._activities.open_of_session(session.org_id, session.id)
        for activity in activities:
            if activity.state is ActivityState.RUNNING and activity.item_id is not None:
                worked[activity.item_id] = LockCause.ACTIVITY
        run = await self._runs.live_of_session(session.org_id, session.id)
        if run is not None and run.item_id is not None and any(s.state is StepState.RUNNING for s in run.steps):
            worked.setdefault(run.item_id, LockCause.STEP)
        items = {a.id: a.item_id for a in activities if a.item_id is not None}
        return SessionWork(session.project_id, session.branch, worked, items)

    async def renew_locks(self, principal: Principal, work: SessionWork | None) -> int:
        """After the heartbeat or call commits, outside any unit (P4): the member's work item locks of the items
        ``work`` names, each renewed in a unit of its own by coordination."""
        if work is None:
            return 0
        return await self._coordination.renew_locks_of_session(
            principal,
            project_id=work.project_id,
            branch=work.branch,
            worked=work.worked,
            activity_items=work.activity_items,
        )

    async def renew_locks_after_commit(self, principal: Principal, work: SessionWork | None) -> None:
        """A call of the session renews the locks of its work as its heartbeat does (R24.2), once the call's unit
        commits, outside it (P4): each lock in a unit of coordination's own. A failure there is logged by pyfly and
        never undoes the call. A session that works on no item and no branch asks coordination nothing."""
        if work is None or not (work.worked or work.activity_items or work.branch):
            return

        async def renew() -> None:
            await self.renew_locks(principal, work)

        await after_commit(renew)

    async def change_hooks_state(self, principal: Principal, session_id: uuid.UUID, hooks_state: str) -> Session:
        session = await self.acting(principal, session_id)
        events = session.change_hooks_state(hooks_state)
        await self._sessions.save(session)
        await self._record(session, events, self.attribution_of(session, principal.trust))
        return session

    # -- end ---------------------------------------------------------------------------------------------------------

    async def end(
        self,
        principal: Principal,
        session_id: uuid.UUID,
        *,
        reason: EndReason,
        admin_reason: str | None = None,
        outcome: str | None = None,
    ) -> Session:
        """The host, the CLI, the session's member, or an admin with a reason (P13). Only the person takes an
        admin's forced stop of any session of the organization (D623): a token an agent holds for an admin (a
        delegated token, a session or a device token) reads the session as any other end does (``member_scoped``),
        so another session answers 404 like an unknown id."""
        if reason is EndReason.ADMIN:
            if principal.org_role is not OrgRole.ADMIN:
                raise Forbidden("Only an admin ends another person's session.")
            if not admin_reason or not 10 <= len(admin_reason.strip()) <= 500:
                raise ValidationFailed(
                    "An admin ends a session with a reason of 10 to 500 characters.", slug=ProblemType.REASON_REQUIRED
                )
        if reason is EndReason.ADMIN and self._the_person(principal):
            session = await self._sessions.get(principal.org_id, session_id)
            if session is None:
                raise NotFound("session")
        else:
            session = await self.member_scoped(principal, session_id)
        if not session.live:
            return session
        ended = await self.end_session(session, reason=reason, attribution=principal.attribution(), outcome=outcome)
        if reason is EndReason.ADMIN and session.member_id not in (None, principal.member_id):
            await self._tell_forced_stop(principal, ended, admin_reason)
        return ended

    async def _tell_forced_stop(self, principal: Principal, session: Session, reason: str | None) -> None:
        """One inbox entry for the person whose session an admin stopped (R17.9, UC-7): baton's words with the
        admin's name in a slot, the admin's reason kept beside them as her own text (D258)."""
        if self._inbox is None or session.member_id is None:
            return
        admin = "An admin"
        if principal.member_id is not None:
            found = (await self._identity.members(principal.org_id, [principal.member_id])).get(principal.member_id)
            admin = f"{sanitize_inline(found.display_name)}, an admin," if found is not None else admin
        handle = encode("ses", session.id)
        await self._inbox.notify(
            principal.org_id,
            member_ids=[session.member_id],
            kind="session_ended",
            ref_type="session",
            ref_id=handle,
            summary=f"{admin} ended your session {handle}.",
            project_id=session.project_id,
            reason=reason,
            reason_author_member_id=principal.member_id,
        )

    @staticmethod
    def _the_person(principal: Principal) -> bool:
        """The person herself (D623, D636), decided as ``channel_of`` decides it: a member with no service account,
        signed in to the console or holding an admin token. The console's principal always names its sign-in's
        session and an admin token its device, so neither the session nor the device tells; a session, device or
        delegated token is an agent's."""
        return (
            principal.kind is PrincipalKind.MEMBER
            and principal.service_account_id is None
            and (principal.console_session_id is not None or principal.token_kind == TOKEN_KIND_ADMIN)
        )

    async def end_session(
        self,
        session: Session,
        *,
        reason: EndReason,
        attribution: Attribution,
        outcome: str | None = None,
        device_id: uuid.UUID | None = None,
        token_id: uuid.UUID | None = None,
    ) -> Session:
        """Claims first (their scopes locked before the session row), then activities, the run, lanes, the
        session's tokens, and the session log line (R27.1). ``device_id`` or ``token_id`` names what a revocation
        revoked, so coordination releases the claims a pending handoff carries too, naming it (claims.md P13)."""
        return (await self._end(session, reason, attribution, outcome, device_id, token_id))[0]

    async def _end(
        self,
        session: Session,
        reason: EndReason,
        attribution: Attribution,
        outcome: str | None,
        device_id: uuid.UUID | None,
        token_id: uuid.UUID | None,
    ) -> tuple[Session, int]:
        """The end of :meth:`end_session`, with the count of the claims it released."""

        async def first_batch(at: dt.datetime) -> None:
            session.end(now=at, reason=reason)
            await self._sessions.save(session)

        # read before coordination releases them: the steps the session stops name them in their checkpoints
        held = await self._coordination.held_claim_ids(session.org_id, session.id) if self._step_stops else []
        released, waiting = await self._coordination.end_session(
            session.org_id,
            session.id,
            reason=reason.value,
            attribution=attribution,
            first_batch=first_batch,
            device_id=device_id,
            token_id=token_id,
        )
        if session.live:
            await first_batch(await self._clock.now())
        now = session.ended_at or await self._clock.now()
        events: list[EntryDraft] = []
        abandoned = 0
        for activity in await self._activities.open_of_session(session.org_id, session.id):
            events.append(activity.transition("abandon", now))
            await self._activities.save(activity)
            abandoned += 1
        if self._step_stops is not None:
            await self._step_stops.get().stop_steps_of_session(session, attribution=attribution, claim_ids=held)
        orphaned: uuid.UUID | None = None
        run = await self._runs.live_of_session(session.org_id, session.id)
        if run is not None:
            based_on = run.revision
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
        await self._log_line_of(session, outcome, attribution, now)
        return session, released

    async def _log_line_of(
        self, session: Session, outcome: str | None, attribution: Attribution, now: dt.datetime
    ) -> None:
        """Each session of a project leaves one log line: the given outcome, else its latest status block's Done
        line, with the commits it made (R27.1, AC-105)."""
        if session.project_id is None:
            return
        text = (outcome or "").strip()
        if not text:
            latest = (await self._statuses.latest(session.org_id, [session.id])).get(session.id)
            text = (latest.done_line() if latest is not None else None) or ""
        if not text:
            return
        commits = await self._ledger.commits_of_session(session.org_id, session.id)
        line, event = SessionLogLine.write(
            org_id=session.org_id,
            line_id=uuid7(),
            project_id=session.project_id,
            outcome=await self._journal.store_text(
                session.org_id, "outcome", text, author_member_id=session.member_id, limit=LOG_OUTCOME_LIMIT
            ),
            author_member_id=session.member_id,
            now=now,
            session_id=session.id,
            device_id=session.device_id,
            agent_id=session.agent_id,
            branch=session.branch,
            commits=tuple(commits[:100]),
        )
        await self._log.add(line)
        await self._journal.record(
            session.org_id, ChainRef.project(session.project_id), [event], attribution, project_id=session.project_id
        )

    async def live_of_device(self, org_id: uuid.UUID, device_id: uuid.UUID) -> list[uuid.UUID]:
        return await self._sessions.live_of_device(org_id, device_id)

    async def live_of_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> list[uuid.UUID]:
        return await self._sessions.live_of_member(org_id, member_id)

    async def end_revoked(
        self,
        org_id: uuid.UUID,
        session_ids: Sequence[uuid.UUID],
        reason: EndReason,
        *,
        device_id: uuid.UUID | None = None,
        token_id: uuid.UUID | None = None,
    ) -> RevokedSessions:
        """A revocation ends the live sessions of the revoked device (``device_id``, either reason) or token
        (``token_id``; neither for a revoked family), in the revoking unit: each releases every claim it holds,
        carried ones included, ``device_lost`` or ``token_revoked`` (claims.md P13, ADR 0052 decision 1).

        The locks come in one order (D461, D513): the scopes of all the sessions' claims, sorted, then the session
        rows ``FOR UPDATE`` in id order, the order a single session's end takes them. Under the row locks the scopes
        are read again: a claim that committed in between, in a scope not locked yet, makes the unit start again, so
        its retry locks that scope before the rows. Only the sessions still live once their rows are locked end, so a
        session its host ended meanwhile is left as its host ended it."""
        ids = sorted(set(session_ids))
        if not ids:
            return RevokedSessions(0, 0)
        locked = await self._coordination.lock_scopes_of_sessions(org_id, ids)
        rows = await self._sessions.locked_many(org_id, ids)
        await self._coordination.confirm_scopes_of_sessions(org_id, ids, locked)
        ended = released = 0
        for session in rows:
            if not session.live:
                continue
            _, claims = await self._end(session, reason, Attribution.system(org_id), None, device_id, token_id)
            ended += 1
            released += claims
        return RevokedSessions(ended, released)

    async def end_sessions(self, org_id: uuid.UUID, session_ids: Sequence[uuid.UUID], reason: EndReason) -> int:
        ended = 0
        for session_id in session_ids:
            session = await self._sessions.get(org_id, session_id)
            if session is not None and session.live:
                await self.end_session(session, reason=reason, attribution=Attribution.system(org_id))
                ended += 1
        return ended

    async def sweep(self, org_id: uuid.UUID, limit: int = 500) -> int:
        """The session timers of one organization: idle, stale, then ended after the stale timeout (R27, D28); a stale
        chat session's timeout counts from the later of its staleness and its connector claims' latest lease end
        (claims.md P13, ADR 0040).

        Each project's timers are read once per pass, not once per session: a pass over hundreds of sessions of one
        project otherwise reads the same policy hundreds of times inside the sweep's unit."""
        now = await self._clock.now()
        changed = 0
        timers_of: dict[uuid.UUID | None, SessionTimers] = {}
        for session in await self._sessions.due(org_id, now, limit):
            if not session.live:
                continue
            timers = timers_of.get(session.project_id)
            if timers is None:
                timers = timers_of[session.project_id] = await self.timers(org_id, session.project_id)
            lease_end = None
            if session.state is SessionState.STALE and session.liveness is Liveness.CALLS:
                lease_end = await self._coordination.connector_lease_end(org_id, session.id)
            if session.stale_timeout_reached(now=now, timers=timers, connector_lease_end=lease_end):
                await self.end_session(session, reason=EndReason.STALE_TIMEOUT, attribution=Attribution.system(org_id))
                changed += 1
                continue
            events = session.tick(now=now, timers=timers)
            if events:
                await self._sessions.save(session)
                await self._record(session, events, Attribution.system(org_id))
                changed += 1
        return changed

    async def due_organizations(self) -> list[uuid.UUID]:
        return await self._sessions.due_organizations()

    # -- lanes, status, session log ---------------------------------------------------------------------------------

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
        """A sub-agent of the session (R28.6); the same live host agent id is the same lane."""
        session = await self.acting(principal, session_id)
        if not session.live:
            raise NotFound("session")
        await self.refuse_viewer(principal, session.project_id, "start lanes")
        if step_id is not None:
            await self._require_step_project(principal, session, step_id)
        if host_agent_id is not None:
            existing = await self._lanes.find_live(principal.org_id, session.id, host_agent_id)
            if existing is not None:
                return existing
        for index, pattern in enumerate(scope_patterns):
            try:
                parse_pattern(pattern)
            except InvalidPatternError as error:
                raise ValidationFailed(
                    error.detail, errors=[(f"/scope_patterns/{index}", error.reason)], slug=ProblemType.INVALID_PATTERN
                ) from error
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
        await self._record(session, [event], self.attribution_of(session, principal.trust))
        return lane

    async def end_lane(
        self, principal: Principal, session_id: uuid.UUID, lane_id: uuid.UUID, outcome: LaneOutcome
    ) -> Lane:
        session = await self.acting(principal, session_id)
        lane = await self._lanes.get(principal.org_id, lane_id)
        if lane is None or lane.session_id != session.id:
            raise NotFound("lane")
        await self.refuse_marked_viewer(principal, session.project_id)
        event = lane.end(now=await self._clock.now(), outcome=outcome)
        await self._lanes.save(lane)
        await self._record(session, [event], self.attribution_of(session, principal.trust))
        return lane

    async def end_lane_by_host(
        self, principal: Principal, session: Session, host_agent_id: str, outcome: LaneOutcome
    ) -> Lane | None:
        lane = await self._lanes.find_live(principal.org_id, session.id, host_agent_id)
        if lane is None:
            return None
        event = lane.end(now=await self._clock.now(), outcome=outcome)
        await self._lanes.save(lane)
        await self._record(session, [event], self.attribution_of(session, principal.trust))
        return lane

    async def post_status(self, principal: Principal, session_id: uuid.UUID, text: str) -> StatusBlock:
        session = await self.acting(principal, session_id)
        await self.refuse_marked_viewer(principal, session.project_id)
        block, event = StatusBlock.post(
            org_id=principal.org_id,
            status_id=uuid7(),
            session_id=session.id,
            project_id=session.project_id,
            text=await self._journal.store_text(
                principal.org_id, "status", text, author_member_id=principal.member_id, limit=STATUS_LIMIT
            ),
            now=await self._clock.now(),
        )
        await self._statuses.add(block)
        await self._record(session, [event], self.attribution_of(session, principal.trust))
        return block

    async def write_log_line(
        self,
        principal: Principal,
        *,
        project_id: uuid.UUID,
        outcome: str,
        branch: str | None,
        commits: tuple[str, ...],
        place: WorkPlace | None = None,
    ) -> SessionLogLine:
        """``baton log "…"`` (R27.5): a contributor's line by hand, with agent ``direct`` when no session wrote it;
        ``place`` is where the work was done, a source of the project and a part of it (ADR 0044 decision 11)."""
        await self._projects.require_contributor(principal, project_id)
        if place is not None:
            place = await self._place_in(principal, place, project_id)
        session = await self._sessions.get(principal.org_id, principal.session_id) if principal.session_id else None
        line, event = SessionLogLine.write(
            org_id=principal.org_id,
            line_id=uuid7(),
            project_id=project_id,
            outcome=await self._journal.store_text(
                principal.org_id, "outcome", outcome, author_member_id=principal.member_id, limit=LOG_OUTCOME_LIMIT
            ),
            author_member_id=principal.member_id,
            now=await self._clock.now(),
            session_id=principal.session_id,
            device_id=principal.device_id,
            agent_id=principal.agent_id or (session.agent_id if session else None),
            branch=branch,
            commits=commits,
            place=place,
        )
        await self._log.add(line)
        await self._journal.record(
            principal.org_id, ChainRef.project(project_id), [event], principal.attribution(), project_id=project_id
        )
        return line

    async def session_log(
        self,
        principal: Principal,
        page: PageRequest,
        *,
        project_id: uuid.UUID | None,
        member_id: uuid.UUID | None,
        since: dt.datetime | None,
        until: dt.datetime | None,
        moment: AsOf | None = None,
    ) -> Page[SessionLogLine]:
        """The session log of the projects the reader may see, newest first; as of ``moment``, the lines by then."""
        visible = await self.visible_projects(principal)
        if project_id is not None and project_id not in visible:
            raise NotFound("project")
        found = await self._log.list(
            principal.org_id, page, project_id=project_id, member_id=member_id, since=since, until=until, moment=moment
        )
        return Page([line for line in found.items if line.project_id in visible], found.next_cursor)

    # -- notices -----------------------------------------------------------------------------------------------------

    async def add_notice(
        self, org_id: uuid.UUID, session_id: uuid.UUID, kind: str, summary: str, ref: str | None = None
    ) -> None:
        """``summary`` comes from a baton template whose slots were sanitized or framed by the caller."""
        await self._notices.add(Notice(org_id, uuid7(), session_id, kind, summary[:300], await self._clock.now(), ref))

    async def add_notice_facts(
        self, org_id: uuid.UUID, session_id: uuid.UUID, kind: str, facts: Mapping[str, str], ref: str | None = None
    ) -> None:
        """A notice that names people keeps their ids (``facts``) instead of a text, worded when it is taken (D812)."""
        notice = Notice(org_id, uuid7(), session_id, kind, "", await self._clock.now(), ref, dict(facts))
        await self._notices.add(notice)

    async def take_notices(self, org_id: uuid.UUID, session_id: uuid.UUID) -> list[Notice]:
        """Each pending notice once, in the session's next answer (ADR 0007); one that keeps ids is worded now, and an
        overlap notice is left out once the session's member holds no role in the claim's project (R10.3)."""
        taken = await self._notices.take(org_id, session_id, NOTICES_PER_ANSWER)
        if all(notice.facts is None for notice in taken):
            return taken
        member_id: uuid.UUID | None = None
        if any(notice.kind == OVERLAP for notice in taken):
            session = await self._sessions.get(org_id, session_id)
            member_id = session.member_id if session is not None else None
        return await rendered(org_id, taken, member_id=member_id, identity=self._identity, projects=self._projects)

    async def pending_notices(self, org_id: uuid.UUID, session_id: uuid.UUID) -> int:
        return await self._notices.pending(org_id, session_id)

    # -- presence ----------------------------------------------------------------------------------------------------

    async def direct_writers(
        self, org_id: uuid.UUID, sessions: Sequence[Session], now: dt.datetime, *, moment: AsOf | None = None
    ) -> frozenset[uuid.UUID]:
        """The direct sessions among ``sessions`` (host kind ``direct``, the person herself) that wrote in the last
        idle_after (the organization's ``idle_after_minutes``) before ``now``: a journal entry names the session
        whose subject is not the session itself (a take, a comment, a status), so a sign-in that only read, whose
        calls touch only its own row, never counts. One read of the journal for all of them; as of ``moment``, the
        entries committed by then."""
        direct = [session.id for session in sessions if session.host_kind == DIRECT_HOST]
        if not direct:
            return frozenset()
        organization = await self._identity.organization(org_id)
        since = now - dt.timedelta(minutes=organization.idle_after_minutes)
        position = moment.position if moment is not None else None
        return await self._journal.sessions_that_wrote(org_id, direct, since, position=position)

    async def presence(
        self,
        principal: Principal,
        *,
        project_id: uuid.UUID | None,
        member_id: uuid.UUID | None,
        moment: AsOf | None = None,
    ) -> list[Session]:
        """R27.2, R27.4: the live sessions the caller may see, for grouping by device; only what sessions report. As
        of ``moment``, the sessions live then, each as it stood then; who may see them is decided now."""
        visible = await self.visible_projects(principal)
        if project_id is not None and project_id not in visible:
            raise NotFound("project")
        found: list[Session] = []
        cursor: str | None = None
        while True:
            page = await self._sessions.list(
                principal.org_id,
                SessionFilter(project_id=project_id, member_id=member_id),
                PageRequest.of(500, cursor),
                moment=moment,
            )
            found.extend(s for s in page.items if sees(principal, s.project_id, s.member_id, visible))
            if page.next_cursor is None or len(found) >= 2000:
                return found[:2000]
            cursor = page.next_cursor


def sees(
    principal: Principal, project_id: uuid.UUID | None, member_id: uuid.UUID | None, visible: frozenset[uuid.UUID]
) -> bool:
    """A record of a project or a member: its member, admins and auditors, and readers of its project see it."""
    if member_id is not None and member_id == principal.member_id:
        return True
    if principal.org_role in (OrgRole.ADMIN, OrgRole.AUDITOR):
        return True
    return project_id is not None and project_id in visible and principal.can_see_project(project_id)


def _console_sign_in(principal: Principal, session: Session) -> bool:
    """Whether ``session`` is the execution session behind the caller's console sign-in (``start_console_session``),
    which identity names in the console's principal: it works in no project (D654). A session, device or delegated
    token never carries a console session, so it stays bound to its session's project."""
    return principal.console_session_id is not None and session.id == principal.session_id


_OPEN_STEPS = frozenset({StepState.PENDING, StepState.RUNNING, StepState.BLOCKED, StepState.UNVERIFIED})


def sees_run(principal: Principal, run: ProgressRun, visible: frozenset[uuid.UUID]) -> bool:
    """A run the caller may see (D525, D592), the rule My work's ``run_seen`` reads in SQL: admins and auditors see
    every run; a run of a project, the readers of that project, its owner included only while they read it, so an
    owner removed from the project loses the run; a run in no project, its owner and the people one of its open steps
    names as its responsible person, themselves or beside one of their agents or lanes (an agent keeps its person
    beside it, R54.1). That is worked out from the run as it is at each read, never kept, so the run is out of their
    sight (404) once the step closes or moves. A token limited to some projects sees no other run in no project.
    ``sees`` keeps deciding a member's own sessions and decisions, which stay theirs in a project they left."""
    if principal.org_role in (OrgRole.ADMIN, OrgRole.AUDITOR):
        return True
    if run.project_id is not None:
        return sees(principal, run.project_id, None, visible)
    member = principal.member_id
    if member is not None and member == run.owner_member_id:
        return True
    if principal.project_ids is not None or member is None:
        return False
    return any(
        step.state in _OPEN_STEPS and step.responsible is not None and step.responsible.of_person(member)
        for step in run.steps
    )
