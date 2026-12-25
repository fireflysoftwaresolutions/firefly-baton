"""Execution's and the hook endpoints' beans for a pyfly web slice, with in-memory ports in place of the database
and the other contexts (``tests/web/support.web_client`` starts the slice)."""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from baton_protocol.ids import encode
from baton_server.coordination.application.api import CoordinationApi, LockCause
from baton_server.coordination.application.claims import ClaimService
from baton_server.coordination.application.ports import ClaimFilter
from baton_server.coordination.domain.claims import ClaimState
from baton_server.coordination.domain.policy import CoordinationPolicy
from baton_server.execution.adapters.web.controller import ExecutionController
from baton_server.execution.adapters.web.heartbeat import SessionCallHeartbeat
from baton_server.execution.adapters.web.playbooks import PlaybookRunController
from baton_server.execution.application import handlers
from baton_server.execution.application.assignments import StepAssignments
from baton_server.execution.application.playbooks import PlaybookRuns, PlaybookSessionStops
from baton_server.execution.application.ports import (
    ActivityRepository,
    CheckpointRepository,
    ClientEventLog,
    CoordinationGateway,
    DecisionRepository,
    IdentityGateway,
    InboxGateway,
    ItemDirectory,
    KnowledgeGateway,
    LaneRepository,
    LedgerGateway,
    MessageRepository,
    NoticeQueue,
    PlaybookRegistry,
    ProjectResolver,
    ReplayCounts,
    RunItems,
    RunRepository,
    RunWork,
    SessionLogRepository,
    SessionProject,
    SessionRepository,
    SessionStepRuns,
    StatusRepository,
    TakeGateway,
)
from baton_server.execution.application.procedures import Procedures
from baton_server.execution.application.runs import RunService
from baton_server.execution.application.sessions import SessionService
from baton_server.execution.application.takes import StepTakes
from baton_server.execution.application.views import Representations
from baton_server.execution.domain.sessions import Session
from baton_server.execution.domain.work import ProgressRun
from baton_server.identity.domain.devices import Device, DeviceKind
from baton_server.identity.domain.organization import Organization
from baton_server.identity.domain.tokens import TokenKind
from baton_server.integration.hooks.commands import (
    PostGitEventHandler,
    PostSessionEventHandler,
    ReissueSessionTokenHandler,
    ReplaySessionHandler,
    StartSessionHandler,
)
from baton_server.integration.hooks.controller import HookController
from baton_server.integration.hooks.ports import CommitAuthors, HolderInbox, HookLedger
from baton_server.integration.hooks.refusals import SignInRefusals
from baton_server.integration.hooks.service import HolderLookup, HookService
from baton_server.journal.application.api import Journal
from baton_server.ledger.application.api import EvidenceApproval, EvidenceKind, StepEvidence
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.events import PathMention
from baton_server.shared.kernel.facts import FactBus
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, Scope, Surface
from baton_server.shared.web.as_of import StateReads
from packages.server.tests.unit.coordination.builders import ORG, PROJECT, SOURCE
from packages.server.tests.unit.coordination.fakes import MemoryClaims, MemoryPositions
from packages.server.tests.unit.execution.fakes import (
    Activities,
    Checkpoints,
    Decisions,
    Identity,
    Inbox,
    Items,
    Lanes,
    MemoryExecution,
    Messages,
    Notices,
    Playbooks,
    Projects,
    ReplayDays,
    Runs,
    SessionLog,
    Sessions,
    Statuses,
    Takes,
)
from packages.server.tests.unit.journal.fakes import MemoryJournal
from packages.server.tests.unit.shared.clock import START, FixedClock

INSTALL = "1f" * 32
HANDLERS: tuple[type, ...] = tuple(
    value
    for name, value in vars(handlers).items()
    if isinstance(value, type) and value.__module__ == handlers.__name__ and name.endswith("Handler")
)
EXECUTION_BEANS: tuple[type, ...] = (
    ExecutionController,
    PlaybookRunController,
    SessionCallHeartbeat,
    SessionService,
    RunService,
    PlaybookRuns,
    PlaybookSessionStops,
    Procedures,
    StepAssignments,
    StepTakes,
    Representations,
    handlers.RunViews,
    *HANDLERS,
)
HOOK_BEANS: tuple[type, ...] = (
    HookController,
    HookService,
    HolderLookup,
    StartSessionHandler,
    ReissueSessionTokenHandler,
    PostSessionEventHandler,
    PostGitEventHandler,
    ReplaySessionHandler,
    SignInRefusals,
)


def member(name: str) -> uuid.UUID:
    return uuid.uuid5(uuid.NAMESPACE_URL, f"member:{name}")


def device(name: str) -> uuid.UUID:
    return uuid.uuid5(uuid.NAMESPACE_URL, f"device:{name}")


def device_caller(name: str, *scopes: Scope, role: OrgRole = OrgRole.MEMBER) -> Principal:
    return Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset(scopes or (Scope.READ, Scope.CLAIMS, Scope.WORK, Scope.LEDGER, Scope.INBOX)),
        trust=TrustLevel.DEVICE_HOOK,
        surface=Surface.LOCAL,
        member_id=member(name),
        device_id=device(name),
        token_id=uuid.uuid5(uuid.NAMESPACE_URL, f"token:{name}"),
        token_kind=TokenKind.DEVICE.value,
        org_role=role,
    )


def console_caller(name: str, role: OrgRole) -> Principal:
    """The member signed in to the console, shaped as identity builds it: the principal names its console session
    and the execution session behind the sign-in."""
    return Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ, Scope.CLAIMS, Scope.WORK, Scope.LEDGER, Scope.INBOX}),
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=member(name),
        session_id=uuid.uuid5(uuid.NAMESPACE_URL, f"console-baton-session:{name}"),
        console_session_id=uuid.uuid5(uuid.NAMESPACE_URL, f"console:{name}"),
        org_role=role,
    )


class ClientEvents(ClientEventLog):
    def __init__(self) -> None:
        self.seen_keys: set[tuple[uuid.UUID, int]] = set()
        self.received: dict[tuple[uuid.UUID, int], dt.datetime] = {}

    async def seen(
        self, org_id: uuid.UUID, session_id: uuid.UUID, client_seq: int, kind: str, *, replayed: bool = False
    ) -> bool:
        if (session_id, client_seq) in self.seen_keys:
            return False
        self.seen_keys.add((session_id, client_seq))
        return True

    async def received_before(self, org_id: uuid.UUID, session_id: uuid.UUID, client_seq: int) -> dt.datetime | None:
        earlier = [seq for (session, seq) in self.received if session == session_id and seq < client_seq]
        return self.received[(session_id, max(earlier))] if earlier else None


class HookRecords(HookLedger):
    def __init__(self) -> None:
        self.commits: list[tuple[str, uuid.UUID | None, uuid.UUID | None]] = []
        self.recorders: list[Principal] = []
        """Who recorded each commit, in the order the commits were recorded."""

    async def record_commit(
        self,
        principal: Principal,
        *,
        session: Session | None,
        project_id: uuid.UUID,
        source_id: uuid.UUID,
        branch: str,
        sha: str,
        parents: Sequence[str],
        paths_changed: int,
        author_member_id: uuid.UUID | None,
        session_resolution: str,
        session_candidates: Sequence[uuid.UUID] = (),
        committed: Sequence[PathMention] = (),
        activity_id: uuid.UUID | None = None,
        step_id: uuid.UUID | None = None,
    ) -> None:
        self.commits.append((sha, session.id if session else None, author_member_id))
        self.recorders.append(principal)


class HolderNotices(HolderInbox):
    """The inbox notices of claims' holders, as told: ``(member, claim, summary)``."""

    def __init__(self) -> None:
        self.told: list[tuple[uuid.UUID, uuid.UUID, str]] = []

    async def tell(
        self,
        org_id: uuid.UUID,
        member_id: uuid.UUID,
        *,
        claim_id: uuid.UUID,
        project_id: uuid.UUID | None,
        summary: str,
    ) -> None:
        self.told.append((member_id, claim_id, summary))


class Authors(CommitAuthors):
    async def member_of(self, org_id: uuid.UUID, author_email_sha256: str) -> uuid.UUID | None:
        return None


class Briefings(KnowledgeGateway):
    """The knowledge context's answers as the contract writes them: an empty briefing and no lessons."""

    async def briefing_body(
        self,
        principal: Principal,
        session_id: uuid.UUID,
        *,
        reserve: int = 0,
        adopted: Sequence[uuid.UUID] = (),
        adopting: int = 0,
        recall: bool = False,
    ) -> Mapping[str, Any]:
        return {
            "session": encode("ses", session_id),
            "project": encode("prj", PROJECT),
            "coordinated": True,
            "text": "baton briefing for acme/payments: nothing waits for you.",
            "pending_handoffs": [],
            "now_items": [],
            "locked_by_others": [],
            "live_sessions": [],
            "claims_by_others": [],
            "lessons": [],
            "counts": {},
            "ttl_ms": 30000,
        }

    async def recall_bodies(
        self, principal: Principal, *, session_id: uuid.UUID, paths: Sequence[str], kind_of_work: str | None
    ) -> list[Mapping[str, Any]]:
        return []


class Approvals(LedgerGateway):
    """The ledger's step approvals as the contract writes them; ``commits`` per session for the log line."""

    def __init__(self) -> None:
        self.commits: dict[uuid.UUID, list[str]] = {}
        self.evidence: dict[uuid.UUID, StepEvidence] = {}
        self.answered: dict[uuid.UUID, list[Mapping[str, Any]]] = {}
        """Each step's approvals as ``approve_step`` answered them, oldest first."""
        self.now: Callable[[], dt.datetime] | None = None
        """When an approval is recorded: the step's evidence then holds it, newest first, as the ledger's does."""

    async def step_evidence(self, org_id: uuid.UUID, step_id: uuid.UUID, project_id: uuid.UUID | None) -> StepEvidence:
        return self.evidence.get(step_id, StepEvidence())

    async def record_activity(
        self,
        session: Session,
        *,
        at: dt.datetime,
        item_id: uuid.UUID | None = None,
        activity_id: uuid.UUID | None = None,
        step_id: uuid.UUID | None = None,
    ) -> None:
        """Active time is the ledger's own; no slice reads it."""

    async def step_approvals(
        self, org_id: uuid.UUID, step_ids: Sequence[uuid.UUID]
    ) -> Mapping[uuid.UUID, Sequence[Mapping[str, Any]]]:
        return {step_id: self.answered.get(step_id, []) for step_id in step_ids}

    async def step_marks(
        self, org_id: uuid.UUID, step_id: uuid.UUID, project_id: uuid.UUID | None
    ) -> list[Mapping[str, Any]]:
        return []

    async def approve_step(
        self,
        principal: Principal,
        *,
        run: ProgressRun,
        step_id: uuid.UUID,
        evidence: Sequence[uuid.UUID],
        evidence_kind: EvidenceKind = EvidenceKind.CHECK,
        reason: str | None,
        covers_version: int | None,
        acting_session_id: uuid.UUID | None,
        required_checks: Sequence[str] = (),
    ) -> Mapping[str, Any]:
        body: dict[str, Any] = {
            "id": encode("apr", uuid.uuid5(step_id, "approval")),
            "target_kind": "step",
            "target": encode("stp", step_id),
            "verdict": "approved",
            "covers_version": covers_version,
            "evidence": [encode("chk" if evidence_kind is EvidenceKind.CHECK else "res", item) for item in evidence],
            "reason": None,
            "approver": {
                "member": {"id": encode("mbr", principal.member_id), "display_name": "Ben", "former": False}
                if principal.member_id is not None
                else None,
                "agent": None,
                "device": None,
                "session": None,
                "lane": None,
                "service_account": None,
                "on_behalf_of": None,
                "trust": principal.trust.value,
                "at": "2026-12-21T10:00:00.000000Z",
            },
            "self_approved_single_member": False,
            "approver_wrote": None,
            "created_at": "2026-12-21T10:00:00.000000Z",
        }
        self.answered.setdefault(step_id, []).append(body)
        if principal.member_id is not None and self.now is not None:
            found = self.evidence.get(step_id, StepEvidence())
            given = EvidenceApproval(uuid.uuid4(), "approved", principal.member_id, self.now())
            self.evidence[step_id] = dataclasses.replace(found, approvals=(given, *found.approvals))
        return body

    async def commits_of_session(self, org_id: uuid.UUID, session_id: uuid.UUID, limit: int = 100) -> list[str]:
        return self.commits.get(session_id, [])[:limit]


class ClaimsAndLocks(CoordinationGateway):
    """Coordination as execution sees it: the real claims on memory, and members' item locks as given bodies
    (the claim representations are coordination's to render)."""

    def __init__(self, coordination: CoordinationApi, locks: Mapping[uuid.UUID, Sequence[Mapping[str, Any]]]) -> None:
        self._coordination = coordination
        self._locks = locks

    async def lock_scopes_of_sessions(self, org_id: uuid.UUID, session_ids: Collection[uuid.UUID]) -> frozenset[str]:
        return await self._coordination.lock_scopes_of_sessions(org_id, session_ids)

    async def confirm_scopes_of_sessions(
        self, org_id: uuid.UUID, session_ids: Collection[uuid.UUID], locked: Collection[str]
    ) -> None:
        await self._coordination.confirm_scopes_of_sessions(org_id, session_ids, locked)

    async def end_session(
        self,
        org_id: uuid.UUID,
        session_id: uuid.UUID,
        *,
        reason: str,
        attribution: Attribution,
        first_batch: Callable[[dt.datetime], Awaitable[None]] | None = None,
        device_id: uuid.UUID | None = None,
        token_id: uuid.UUID | None = None,
    ) -> tuple[int, int]:
        return await self._coordination.end_session(
            org_id,
            session_id,
            reason=reason,
            attribution=attribution,
            first_batch=first_batch,
            device_id=device_id,
            token_id=token_id,
        )

    async def renew_locks_of_session(
        self,
        principal: Principal,
        *,
        project_id: uuid.UUID,
        branch: str | None,
        worked: Mapping[uuid.UUID, LockCause],
        activity_items: Mapping[uuid.UUID, uuid.UUID],
    ) -> int:
        return await self._coordination.renew_locks_of_session(
            principal, project_id=project_id, branch=branch, worked=worked, activity_items=activity_items
        )

    async def member_locks(
        self, principal: Principal, member_ids: Collection[uuid.UUID], *, moment: Any = None
    ) -> Mapping[uuid.UUID, Sequence[Mapping[str, Any]]]:
        return {member_id: self._locks[member_id] for member_id in member_ids if member_id in self._locks}

    async def _granted(self, principal: Principal, session_id: uuid.UUID) -> list[Any]:
        found = ClaimFilter(session_id=session_id, states=(ClaimState.GRANTED,))
        return list((await self._coordination.claims_of(principal.org_id, found, PageRequest.of(500, None))).items)

    async def claim_kinds_of_session(self, principal: Principal, session_id: uuid.UUID) -> frozenset[str]:
        return frozenset(claim.kind.value for claim in await self._granted(principal, session_id))

    async def claim_ids_of_session(self, principal: Principal, session_id: uuid.UUID) -> list[uuid.UUID]:
        return sorted(claim.id for claim in await self._granted(principal, session_id))

    async def held_claim_ids(self, org_id: uuid.UUID, session_id: uuid.UUID) -> list[uuid.UUID]:
        found = ClaimFilter(session_id=session_id, states=(ClaimState.GRANTED,))
        return sorted(
            claim.id for claim in (await self._coordination.claims_of(org_id, found, PageRequest.of(500, None))).items
        )

    async def renew_connector_claims(self, org_id: uuid.UUID, session_id: uuid.UUID, attribution: Attribution) -> int:
        return await self._coordination.renew_connector_claims(org_id, session_id, attribution)

    async def connector_lease_end(self, org_id: uuid.UUID, session_id: uuid.UUID) -> dt.datetime | None:
        return await self._coordination.connector_lease_end(org_id, session_id)


@dataclass
class Slice:
    """The ports a slice runs on, kept by the test to arrange and inspect state."""

    policy: CoordinationPolicy = field(default_factory=CoordinationPolicy)
    clock: FixedClock = field(default_factory=FixedClock)
    state: MemoryExecution = field(default_factory=MemoryExecution)
    journal_store: MemoryJournal = field(default_factory=MemoryJournal)
    client_events: ClientEvents = field(default_factory=ClientEvents)
    records: HookRecords = field(default_factory=HookRecords)
    holder_notices: HolderNotices = field(default_factory=HolderNotices)
    approvals: Approvals = field(default_factory=Approvals)
    inbox: Inbox = field(default_factory=Inbox)
    items: Items = field(default_factory=Items)
    locks: dict[uuid.UUID, list[dict[str, Any]]] = field(default_factory=dict[uuid.UUID, list[dict[str, Any]]])
    playbooks: Playbooks = field(default_factory=Playbooks)
    takes: Takes = field(default_factory=Takes)

    def __post_init__(self) -> None:
        self.approvals.now = lambda: self.clock.current
        self.replay_counts = ReplayDays(self.clock)
        self.claims_store = MemoryClaims(self.clock, self.policy)
        self.journal = Journal(
            self.journal_store,
            self.clock,
            reader=self.journal_store,
            texts=self.journal_store,
            text_writer=self.journal_store,
        )
        service = ClaimService(
            self.claims_store,
            self.claims_store,
            self.claims_store,
            self.claims_store,
            self.journal,
            FactBus(),
            self.clock,
        )
        self.coordination = CoordinationApi(service, self.claims_store, self.clock)
        organization, _ = Organization.found(
            org_id=ORG, slug="acme", name="Acme", default_team_id=uuid.uuid4(), now=START
        )
        self.identity = Identity(organization, lambda: self.clock.current)
        self.projects = Projects(SessionProject(PROJECT, SOURCE, "acme/payments", dt.timedelta(minutes=10)))
        for name in ("ana", "ben"):
            self.identity.names[member(name)] = name.capitalize()
            self.identity.known_devices[device(name)] = Device(
                org_id=ORG,
                id=device(name),
                kind=DeviceKind.LOCAL,
                name=f"{name}-mbp",
                created_at=START,
                member_id=member(name),
                platform="macos",
                install_id_hash=bytes.fromhex(INSTALL),
            )

    def overrides(self) -> dict[type, Any]:
        return {
            SessionRepository: Sessions(self.state),
            LaneRepository: Lanes(self.state),
            ActivityRepository: Activities(self.state),
            RunRepository: Runs(self.state, self.journal_store),
            DecisionRepository: Decisions(self.state),
            MessageRepository: Messages(self.state),
            StatusRepository: Statuses(self.state),
            SessionLogRepository: SessionLog(self.state),
            NoticeQueue: Notices(self.state),
            ClientEventLog: self.client_events,
            ReplayCounts: self.replay_counts,
            ProjectResolver: self.projects,
            IdentityGateway: self.identity,
            CoordinationGateway: ClaimsAndLocks(self.coordination, self.locks),
            ItemDirectory: self.items,
            RunWork: self.items,
            RunItems: self.items,
            CoordinationApi: self.coordination,
            LedgerGateway: self.approvals,
            InboxGateway: self.inbox,
            KnowledgeGateway: Briefings(),
            HookLedger: self.records,
            HolderInbox: self.holder_notices,
            CommitAuthors: Authors(),
            Journal: self.journal,
            DatabaseClock: self.clock,
            PlaybookRegistry: self.playbooks,
            CheckpointRepository: Checkpoints(self.state),
            SessionStepRuns: Runs(self.state),
            TakeGateway: self.takes,
            StateReads: StateReads(Journal(self.journal_store, self.clock, positions=MemoryPositions())),
        }

    def types(self) -> list[str]:
        return [entry.type for entries in self.journal_store.entries_by_chain.values() for entry in entries]
