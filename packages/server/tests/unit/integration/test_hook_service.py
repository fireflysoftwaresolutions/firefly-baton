"""The hook endpoints through the real session and claim services: edit intents (warn and deny), edit records,
git checks and outage replay (contracts/hooks.md; claims.md P1, P2, P11, P15)."""

import datetime as dt
import uuid
from collections.abc import Collection

from baton_server.coordination.application.api import CoordinationApi
from baton_server.coordination.application.claims import ClaimService, ClaimSpec
from baton_server.coordination.domain.claims import ClaimState, Mode, ResourceKind
from baton_server.coordination.domain.policy import CoordinationPolicy, Enforcement
from baton_server.execution.application.ports import SessionProject
from baton_server.execution.application.sessions import SessionService, SessionStartRequest
from baton_server.identity.application.api import Device, MemberStatus, MemberSummary
from baton_server.identity.domain.organization import Organization
from baton_server.identity.domain.tokens import TokenKind
from baton_server.integration.hooks.service import HolderLookup, HookService
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.facts import FactBus
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, Scope, Surface
from packages.server.tests.unit.coordination.builders import ORG, PROJECT, SOURCE
from packages.server.tests.unit.coordination.fakes import MemoryClaims
from packages.server.tests.unit.execution.fakes import (
    Activities,
    Identity,
    Lanes,
    MemoryExecution,
    Notices,
    Runs,
    SessionLog,
    Sessions,
    Statuses,
)
from packages.server.tests.unit.journal.fakes import MemoryJournal
from packages.server.tests.unit.shared.clock import START, FixedClock

DEVICE = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000dede0")


class Names:
    def __init__(self) -> None:
        self.names: dict[uuid.UUID, str] = {}

    async def members(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, MemberSummary]:
        return {m: MemberSummary(m, self.names.get(m, "Ben"), "ben", MemberStatus.ACTIVE) for m in member_ids}

    async def device(self, org_id: uuid.UUID, device_id: uuid.UUID) -> Device | None:
        return None


class Projects:
    async def resolve(self, org_id: uuid.UUID, remote_url: str | None, path: str | None) -> SessionProject | None:
        return SessionProject(PROJECT, SOURCE, "acme/payments", dt.timedelta(minutes=10)) if remote_url else None

    async def lease_time(self, org_id: uuid.UUID, project_id: uuid.UUID | None) -> dt.timedelta:
        return dt.timedelta(minutes=10)


def device_principal(member: str) -> Principal:
    return Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ, Scope.CLAIMS}),
        trust=TrustLevel.DEVICE_HOOK,
        surface=Surface.LOCAL,
        member_id=uuid.uuid5(uuid.NAMESPACE_URL, member),
        device_id=uuid.uuid5(uuid.NAMESPACE_URL, f"device:{member}"),
        token_kind=TokenKind.DEVICE.value,
        org_role=OrgRole.MEMBER,
    )


def session_principal(base: Principal, session_id: uuid.UUID) -> Principal:
    return Principal(
        org_id=ORG,
        kind=base.kind,
        scopes=base.scopes,
        trust=base.trust,
        surface=base.surface,
        member_id=base.member_id,
        device_id=base.device_id,
        session_id=session_id,
        token_kind=TokenKind.SESSION.value,
        org_role=OrgRole.MEMBER,
    )


class World:
    def __init__(self, policy: CoordinationPolicy) -> None:
        self.clock = FixedClock()
        self.claims_store = MemoryClaims(self.clock, policy)
        self.journal_store = MemoryJournal()
        journal = Journal(
            self.journal_store,
            self.clock,
            reader=self.journal_store,
            texts=self.journal_store,
            text_writer=self.journal_store,
        )
        facts = FactBus()
        service = ClaimService(
            self.claims_store, self.claims_store, self.claims_store, self.claims_store, journal, facts, self.clock
        )
        self.coordination = CoordinationApi(service, self.claims_store, self.clock)
        organization, _ = Organization.found(
            org_id=ORG, slug="acme", name="Acme", default_team_id=uuid.uuid4(), now=START
        )
        state = MemoryExecution()
        self.sessions = SessionService(
            Sessions(state),
            Lanes(state),
            Activities(state),
            Runs(state),
            Statuses(state),
            SessionLog(state),
            Notices(state),
            Projects(),
            Identity(organization, lambda: self.clock.current),
            self.coordination,
            journal,
            self.clock,
        )
        self.names = Names()
        self.hooks = HookService(self.sessions, self.coordination, journal, HolderLookup(self.names, self.sessions))

    async def session_of(self, member: str) -> Principal:
        base = device_principal(member)
        started = await self.sessions.start(
            base,
            SessionStartRequest(
                host_kind="claude-code", host_session_id=member, remote="github.com/acme/payments", branch="main"
            ),
        )
        return session_principal(base, started.session.id)

    def types(self) -> list[str]:
        return [entry.type for entries in self.journal_store.entries_by_chain.values() for entry in entries]


def edit_intent(path: str) -> dict[str, object]:
    return {
        "v": 1,
        "event": "edit.intent",
        "host": {"kind": "claude-code"},
        "repo": {"branch": "main"},
        "paths": [{"path": path, "op": "modify"}],
    }


async def test_an_edit_intent_on_a_free_path_claims_it_automatically() -> None:
    world = World(CoordinationPolicy())
    ana = await world.session_of("ana")
    assert ana.session_id is not None
    answer = await world.hooks.handle(ana, ana.session_id, edit_intent("src/a.py"))
    wire = answer.wire()
    assert wire["decision"] == "allow"
    assert [g["path"] for g in wire["granted"]] == ["src/a.py"]
    assert wire["session"]["id"].startswith("ses_")
    assert wire["policy"]["auto_mode"] == "exclusive"


async def test_an_edit_inside_a_foreign_claim_warns_in_advise_and_denies_in_enforce() -> None:
    for enforcement, decision in ((Enforcement.ADVISE, "warn"), (Enforcement.ENFORCE, "deny")):
        world = World(CoordinationPolicy(enforcement=enforcement))
        ben = await world.session_of("ben")
        await world.coordination.claims.request(
            ben, ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("src/**",), reason="refund refactor")
        )
        ana = await world.session_of("ana")
        assert ana.session_id is not None
        wire = (await world.hooks.handle(ana, ana.session_id, edit_intent("src/a.py"))).wire()
        assert wire["decision"] == decision
        assert "is held by Ben" in wire["text"]
        assert "«refund refactor»" in wire["text"]
        assert wire["options"] == ["wait", "request_handoff", "pick_other_work"]
        if enforcement is Enforcement.ENFORCE:
            assert "edit.inside_foreign_claim" in world.types()


async def test_an_edit_record_holds_paths_and_hashes_and_a_move_extends_the_claim() -> None:
    world = World(CoordinationPolicy())
    ana = await world.session_of("ana")
    assert ana.session_id is not None
    claimed = await world.coordination.claims.request(
        ana, ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("src/api/**",))
    )
    done = {
        "v": 1,
        "event": "edit.done",
        "host": {"kind": "claude-code", "tool_use_id": "toolu_1"},
        "tool": {"name": "Edit", "kind": "move"},
        "paths": [{"path": "src/api/old.py", "op": "move_from"}, {"path": "lib/new.py", "op": "move_to"}],
        "done": {
            "outcome": "ok",
            "duration_ms": 12,
            "content_hashes": {"lib/new.py": "a" * 40},
            "moves": [{"from": "src/api/old.py", "to": "lib/new.py"}],
        },
        "client": {"seq": 3, "time": "2026-12-21T10:00:00.000000Z"},
    }
    await world.hooks.handle(ana, ana.session_id, done)
    recorded = next(
        e for entries in world.journal_store.entries_by_chain.values() for e in entries if e.type == "tool.recorded"
    )
    assert recorded.payload["paths"] == ["lib/new.py"]
    assert recorded.payload["content_hashes"] == ["a" * 40]
    assert recorded.client.seq == 3
    assert [p.text for p in world.claims_store.rows[claimed.claim.id].patterns] == ["src/api/**", "lib/new.py"]


async def test_a_pre_commit_check_denies_paths_others_hold_in_enforce() -> None:
    world = World(CoordinationPolicy(enforcement=Enforcement.ENFORCE))
    ben = await world.session_of("ben")
    await world.coordination.claims.request(
        ben, ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("docs/**",), mode=Mode.EXCLUSIVE)
    )
    ana = await world.session_of("ana")
    session = await world.sessions.own(ana, ana.session_id)  # type: ignore[arg-type]
    answer = await world.hooks.git_event(
        ana,
        {"event": "commit.intent", "repo": {"branch": "main"}, "paths": [{"path": "docs/a.md", "op": "modify"}]},
        session,
    )
    assert answer.decision == "deny"


async def test_a_replay_never_claims_and_reports_edits_inside_claims_granted_during_the_outage() -> None:
    world = World(CoordinationPolicy())
    ana = await world.session_of("ana")
    session = await world.sessions.own(ana, ana.session_id)  # type: ignore[arg-type]
    outage_from = world.clock.current
    world.clock.advance(minutes=1)
    ben = await world.session_of("ben")
    await world.coordination.claims.request(
        ben, ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("src/**",))
    )
    events = [
        {
            "event": "edit.done",
            "tool": {"name": "Write"},
            "paths": [{"path": "src/a.py", "op": "modify"}],
            "done": {"outcome": "ok"},
            "client": {"seq": 9},
        }
    ]
    replayed = await world.hooks.replay(ana, session, events, outage_from=outage_from)
    assert replayed == 1
    assert "conflict.after_outage" in world.types()
    held_by_ana = [
        c
        for c in world.claims_store.rows.values()
        if c.holder.session_id == ana.session_id and c.state is ClaimState.GRANTED
    ]
    assert held_by_ana == []
    replayed_entry = next(
        e for entries in world.journal_store.entries_by_chain.values() for e in entries if e.type == "tool.recorded"
    )
    assert replayed_entry.attribution.trust is TrustLevel.REPLAYED
    assert replayed_entry.client.outage
