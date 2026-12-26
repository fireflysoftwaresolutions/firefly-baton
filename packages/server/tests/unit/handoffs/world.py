"""A handoff service on the real claim service (coordination's in-memory ports), with every other port in memory."""

from __future__ import annotations

import uuid
from typing import Any, cast

from pyfly.container import Provider

from baton_server.coordination.application.api import CoordinationApi, HeldToken
from baton_server.coordination.application.claims import ClaimSpec
from baton_server.coordination.application.views import ClaimViews
from baton_server.coordination.domain.claims import ResourceKind
from baton_server.handoffs.application.ports import RunFacts, SessionFacts
from baton_server.handoffs.application.services import HandoffService, HandoffSpec, ReceiverSpec
from baton_server.handoffs.domain.events import HandoffAccepted
from baton_server.handoffs.domain.handoffs import ReceiverKind
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, Scope, Surface
from packages.server.tests.unit.coordination.builders import ORG, PROJECT, SOURCE
from packages.server.tests.unit.coordination.fakes import MemoryClaimHistory, MemoryItems
from packages.server.tests.unit.coordination.test_claim_service import World as ClaimWorld
from packages.server.tests.unit.handoffs.fakes import (
    MemoryHandoffHistory,
    MemoryHandoffItems,
    MemoryHandoffs,
    MemoryInbox,
    MemoryPeople,
    MemoryProjects,
    MemorySessions,
)
from packages.server.tests.web.support import FakeReferences

SCOPES = frozenset({Scope.READ, Scope.CLAIMS, Scope.WORK, Scope.HANDOFFS})


def person(session: str | None, member: str, *, role: OrgRole = OrgRole.MEMBER) -> Principal:
    """A member's session token, or with no ``session`` the member signed in to the console, shaped as identity
    builds it: the console's principal names its console session and the execution session behind the sign-in."""
    return Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=SCOPES,
        trust=TrustLevel.DEVICE_HOOK if session else TrustLevel.CONSOLE,
        surface=Surface.LOCAL if session else Surface.CONSOLE,
        member_id=uuid.uuid5(uuid.NAMESPACE_URL, f"member:{member}"),
        session_id=uuid.uuid5(uuid.NAMESPACE_URL, f"session:{session or f'console:{member}'}"),
        console_session_id=None if session else uuid.uuid5(uuid.NAMESPACE_URL, f"console-session:{member}"),
        org_role=role,
    )


ANA = person("ana", "ana")
BEN = person("ben-code", "ben")
BEN_CONSOLE = person(None, "ben")
CAI = person("cai-code", "cai")
DIA = person(None, "dia")
ADMIN = person(None, "admin", role=OrgRole.ADMIN)
TEAM = uuid.uuid5(uuid.NAMESPACE_URL, "team:payments")


def member(who: Principal) -> uuid.UUID:
    assert who.member_id is not None
    return who.member_id


def session(who: Principal) -> uuid.UUID:
    assert who.session_id is not None
    return who.session_id


class Views:
    """``Provider[ClaimViews]`` as the container would hand it to the coordination api."""

    def __init__(self, views: ClaimViews) -> None:
        self._views = views

    def get(self) -> ClaimViews:
        return self._views


class World:
    def __init__(self) -> None:
        self.claims = ClaimWorld()
        self.clock = self.claims.clock
        self.references = FakeReferences()
        for who, name in ((ANA, "Ana"), (BEN, "Ben"), (CAI, "Cai"), (DIA, "Dia"), (ADMIN, "Ada")):
            self.references.person(member(who), name)
        self.claim_history = MemoryClaimHistory(self.claims.store)
        claim_views = ClaimViews(
            self.references,
            self.claims.store,
            MemoryItems(),
            self.clock,
            self.claim_history,
            projects=self.claims.store,
        )
        self.coordination = CoordinationApi(
            self.claims.service,
            self.claims.store,
            self.clock,
            views=cast("Provider[ClaimViews]", Views(claim_views)),
            history=self.claim_history,
        )
        self.handoffs = MemoryHandoffs()
        self.history = MemoryHandoffHistory(self.handoffs)
        self.people = MemoryPeople()
        self.people.member_ids |= {member(who) for who in (ANA, BEN, CAI, DIA, ADMIN)}
        self.people.teams[TEAM] = ("Payments", [member(BEN), member(CAI)])
        self.sessions = MemorySessions()
        self.items = MemoryHandoffItems()
        self.projects = MemoryProjects(PROJECT)
        self.inbox = MemoryInbox()
        self.accepted: list[HandoffAccepted] = []
        self.claims.facts.subscribe(HandoffAccepted, self._accepted)
        self.service = HandoffService(
            self.handoffs,
            self.coordination,
            self.people,
            self.sessions,
            self.items,
            self.projects,
            self.inbox,
            self.claims.journal,
            self.claims.facts,
            self.references,
            self.clock,
            history=self.history,
        )
        self.live(ANA, "claude-code")

    def record(self, position: int) -> None:
        """The handoffs and the claims as they stand, for reads as of ``position``."""
        self.history.record(position)
        self.claim_history.record(position)

    async def _accepted(self, fact: HandoffAccepted) -> None:
        self.accepted.append(fact)

    def live(self, who: Principal, host_kind: str, *, project: uuid.UUID | None = PROJECT) -> None:
        """A live session of ``who`` in the project (execution's and coordination's views of it)."""
        self.claims.store.add_session(who, host_kind)
        self.sessions.sessions[session(who)] = SessionFacts(session(who), who.member_id, project)

    def end(self, who: Principal) -> None:
        self.claims.store.ended_sessions.add(session(who))

    def run(self, owner: Principal) -> uuid.UUID:
        run_id = uuid.uuid4()
        self.sessions.run_rows[run_id] = RunFacts(run_id, owner.member_id, PROJECT)
        return run_id

    async def claim(self, who: Principal, *patterns: str, wait: bool = False, reason: str | None = None) -> Any:
        spec = ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=patterns, wait=wait, reason=reason)
        return await self.claims.service.request(who, spec)

    async def hand(
        self,
        sender: Principal,
        *,
        to: Principal | None = None,
        kind: ReceiverKind = ReceiverKind.MEMBER,
        agent: uuid.UUID | None = None,
        claims: tuple[uuid.UUID, ...] = (),
        items: tuple[str, ...] = (),
        runs: tuple[uuid.UUID, ...] = (),
        context: dict[str, str] | None = None,
        **extra: Any,
    ):
        receiver = ReceiverSpec(
            kind,
            member_id=member(to) if to is not None and kind is ReceiverKind.MEMBER else None,
            session_id=session(to) if to is not None and kind is ReceiverKind.SESSION else None,
            agent_id=agent if kind is ReceiverKind.AGENT else None,
            team_id=TEAM if kind is ReceiverKind.TEAM else None,
        )
        spec = HandoffSpec(
            receiver=receiver,
            context=context if context is not None else {"next_steps": "finish the refund tests"},
            claims=tuple(self._held(claim_id) for claim_id in claims),
            item_human_ids=items,
            run_ids=runs,
            **extra,
        )
        return await self.service.propose(sender, spec)

    def _held(self, claim_id: uuid.UUID) -> HeldToken:
        return HeldToken(claim_id, self.claims.store.rows[claim_id].fencing_token or 0)

    def types(self) -> list[str]:
        return self.claims.types()

    def entries(self, type_: str) -> list[Any]:
        return [
            entry
            for entries in self.claims.journal_store.entries_by_chain.values()
            for entry in entries
            if entry.type == type_
        ]
