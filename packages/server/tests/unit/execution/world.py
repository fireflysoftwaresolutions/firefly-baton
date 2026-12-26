"""The execution services on in-memory ports, as the service tests build them."""

import datetime as dt
import uuid

from baton_server.execution.application.api import ExecutionApi
from baton_server.execution.application.assignments import StepAssignments
from baton_server.execution.application.playbooks import PlaybookRuns, PlaybookSessionStops
from baton_server.execution.application.ports import SessionProject
from baton_server.execution.application.procedures import Procedures
from baton_server.execution.application.runs import RunService
from baton_server.execution.application.sessions import (
    SessionService,
    SessionStartRequest,
    StartedSession,
)
from baton_server.execution.application.takes import StepTakes
from baton_server.execution.application.views import Representations
from baton_server.identity.application.authentication import SURFACE_OF_KIND, TRUST_OF_KIND
from baton_server.identity.application.authentication import console_principal as identity_console_principal
from baton_server.identity.application.device_login import ADMIN_SCOPES
from baton_server.identity.domain.console import ConsoleSession
from baton_server.identity.domain.organization import Organization
from baton_server.identity.domain.tokens import TokenKind
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, Scope, Surface
from packages.server.tests.unit.execution.fakes import (
    Activities,
    Checkpoints,
    Coordination,
    Decisions,
    Identity,
    Inbox,
    Items,
    Lanes,
    Ledger,
    MemoryExecution,
    Messages,
    Notices,
    Playbooks,
    Projects,
    Runs,
    SessionLog,
    Sessions,
    Statuses,
    Takes,
)
from packages.server.tests.unit.journal.fakes import MemoryJournal
from packages.server.tests.unit.shared.clock import START, FixedClock

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")
BEN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000beef")
DEVICE = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000dede0")
PROJECT = SessionProject(uuid.uuid4(), uuid.uuid4(), "acme/payments", dt.timedelta(minutes=10))


def device_principal(member: uuid.UUID = ANA, device: uuid.UUID = DEVICE) -> Principal:
    return Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ, Scope.CLAIMS, Scope.WORK}),
        trust=TrustLevel.DEVICE_HOOK,
        surface=Surface.LOCAL,
        member_id=member,
        device_id=device,
        token_kind=TokenKind.DEVICE.value,
        org_role=OrgRole.MEMBER,
    )


def session_principal(session_id: uuid.UUID, member: uuid.UUID = ANA) -> Principal:
    base = device_principal(member)
    return Principal(
        org_id=ORG,
        kind=base.kind,
        scopes=base.scopes,
        trust=base.trust,
        surface=base.surface,
        member_id=member,
        device_id=DEVICE,
        session_id=session_id,
        token_kind=TokenKind.SESSION.value,
        org_role=OrgRole.MEMBER,
    )


def console_principal(
    member: uuid.UUID = ANA, role: OrgRole = OrgRole.MEMBER, *, baton_session: uuid.UUID | None = None
) -> Principal:
    """The person signed in to the console, as identity builds her (``authentication.console_principal``): the
    principal names both the console session and the execution session behind the sign-in (``session_id``, never
    empty: ``console_sessions.baton_session_id`` is not nullable). ``World.console`` starts that execution session;
    without ``baton_session`` the id names one the test does not need. It acts as the person (``channel_of``)."""
    console, _, _ = ConsoleSession.open(
        org_id=ORG,
        session_id=uuid.uuid5(uuid.NAMESPACE_URL, f"console:{member}"),
        member_id=member,
        baton_session_id=baton_session or uuid.uuid5(uuid.NAMESPACE_URL, f"console-baton-session:{member}"),
        now=START,
        auth_time=START,
    )
    return identity_console_principal(console, role)


def admin_token_principal(member: uuid.UUID, device: uuid.UUID, role: OrgRole = OrgRole.ADMIN) -> Principal:
    """An admin token as ``authenticate_bearer`` reads it: the member it was issued to after a step-up and the device
    it was issued on (``device_login``), kind ``admin``, its own token id, no session and no service account."""
    return Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=ADMIN_SCOPES,
        trust=TRUST_OF_KIND[TokenKind.ADMIN],
        surface=SURFACE_OF_KIND[TokenKind.ADMIN],
        member_id=member,
        device_id=device,
        token_id=uuid.uuid5(uuid.NAMESPACE_URL, f"admin-token:{member}:{device}"),
        token_kind=TokenKind.ADMIN.value,
        org_role=role,
        step_up_until=START + dt.timedelta(minutes=15),
    )


class World:
    def __init__(self) -> None:
        self.clock = FixedClock()
        self.state = MemoryExecution()
        self.journal_store = MemoryJournal()
        journal = Journal(
            self.journal_store,
            self.clock,
            reader=self.journal_store,
            texts=self.journal_store,
            text_writer=self.journal_store,
        )
        self.journal = journal
        organization, _ = Organization.found(
            org_id=ORG, slug="acme", name="Acme", default_team_id=uuid.uuid4(), now=START
        )
        self.identity = Identity(organization, lambda: self.clock.current)
        self.coordination = Coordination()
        self.ledger = Ledger()
        self.inbox = Inbox()
        self.items = Items()
        self.projects = Projects(PROJECT)
        self.playbooks_registry = Playbooks()
        self.ledger.now = lambda: self.clock.current
        self.procedures = Procedures(self.playbooks_registry, self.ledger, self.coordination, self.items, self.projects)
        self.stops = _Stops()
        self.sessions = SessionService(
            Sessions(self.state),
            Lanes(self.state),
            Activities(self.state),
            Runs(self.state),
            Statuses(self.state),
            SessionLog(self.state),
            Notices(self.state),
            self.projects,
            self.identity,
            self.coordination,
            self.ledger,
            journal,
            self.clock,
            step_stops=self.stops,  # pyright: ignore[reportArgumentType] - a Provider's get() is all it uses
            inbox=self.inbox,
        )
        self.runs = RunService(
            self.sessions,
            Activities(self.state),
            Runs(self.state),
            Decisions(self.state),
            Messages(self.state),
            self.items,
            self.ledger,
            self.inbox,
            journal,
            self.clock,
            StepAssignments(self.identity, self.projects, Sessions(self.state), Lanes(self.state)),
            self.projects,
            self.procedures,
            identity=self.identity,
        )
        self.playbooks = PlaybookRuns(
            self.runs,
            self.sessions,
            Runs(self.state),
            Decisions(self.state),
            self.playbooks_registry,
            self.procedures,
            StepAssignments(self.identity, self.projects, Sessions(self.state), Lanes(self.state)),
            self.identity,
            self.projects,
            self.items,
            self.ledger,
            self.coordination,
            self.inbox,
            journal,
            self.clock,
            run_work=self.items,
            checkpoints=Checkpoints(self.state),
            step_runs=Runs(self.state),
        )
        self.takes = Takes()
        self.step_takes = StepTakes(
            self.runs,
            StepAssignments(self.identity, self.projects, Sessions(self.state), Lanes(self.state)),
            self.projects,
            self.takes,
        )
        self.stops.playbooks = PlaybookSessionStops(_Given(self.playbooks))  # pyright: ignore[reportArgumentType]
        self.views = Representations(
            self.identity,
            self.projects,
            self.coordination,
            Sessions(self.state),
            Lanes(self.state),
            Activities(self.state),
            Statuses(self.state),
            Runs(self.state, self.journal_store),
            self.items,
            self.ledger,
            run_items=self.items,
        )
        self.api = ExecutionApi(
            self.sessions,
            self.runs,
            Sessions(self.state),
            Lanes(self.state),
            Activities(self.state),
            Runs(self.state),
            Decisions(self.state),
            Statuses(self.state),
            SessionLog(self.state),
            self.views,
            self.clock,
            inbox=self.inbox,
            member_sessions=Sessions(self.state),
            running_steps=Runs(self.state),
            plan_runs=Runs(self.state),
            identity=self.identity,
            item_runs=Runs(self.state),
            playbooks=self.playbooks,
        )

    def types(self) -> list[str]:
        return [entry.type for entries in self.journal_store.entries_by_chain.values() for entry in entries]

    async def start(self, host_session_id: str = "host-1") -> StartedSession:
        request = SessionStartRequest(
            host_kind="claude-code", host_session_id=host_session_id, remote="github.com/acme/payments", branch="main"
        )
        return await self.sessions.start(device_principal(), request)

    async def console(self, member: uuid.UUID = ANA, role: OrgRole = OrgRole.MEMBER) -> Principal:
        """The member signed in to the console now: her sign-in's execution session started as identity starts it
        (``start_console_session``) and the principal identity builds on it."""
        baton_session = await self.sessions.start_console_session(ORG, member)
        return console_principal(member, role, baton_session=baton_session)


class _Given[T]:
    """A ``Provider`` of one built object."""

    def __init__(self, value: T) -> None:
        self._value = value

    def get(self) -> T:
        return self._value


class _Stops:
    """The session service's lazy ``Provider[SessionStepStops]``: the playbook runs are built after it."""

    playbooks: PlaybookSessionStops | None = None

    def get(self) -> PlaybookSessionStops:
        assert self.playbooks is not None
        return self.playbooks
