"""The hook endpoints through the real session and claim services on in-memory stores: edit intents (warn and
deny), edit records, git checks, commits, the end of a session, unknown hosts and outage replay (contracts/hooks.md;
claims.md P1, P2, P11, P15). Every answer is checked against the contract's ``HookAnswer``."""

import datetime as dt
import uuid
from collections.abc import Sequence

import pytest

from baton_protocol.ids import encode
from baton_server.coordination.application.api import CoordinationApi
from baton_server.coordination.application.claims import ClaimService, ClaimSpec
from baton_server.coordination.domain.claims import ClaimState, Mode, ResourceKind
from baton_server.coordination.domain.policy import CoordinationPolicy, Enforcement
from baton_server.execution.application.ports import SessionProject
from baton_server.execution.application.sessions import SessionService, SessionStartRequest
from baton_server.execution.domain.sessions import Session, SessionState
from baton_server.identity.domain.devices import Device, DeviceKind, DeviceStatus
from baton_server.identity.domain.organization import Organization
from baton_server.identity.domain.tokens import TokenKind
from baton_server.integration.hooks.service import HolderLookup, HookService
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import Forbidden
from baton_server.shared.kernel.facts import FactBus
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, ProjectRole, Scope, Surface
from packages.server.tests.unit.coordination.builders import ORG, PROJECT, SOURCE
from packages.server.tests.unit.coordination.fakes import MemoryClaims
from packages.server.tests.unit.execution.fakes import (
    Activities,
    Identity,
    Knowledge,
    Lanes,
    Ledger,
    MemoryExecution,
    Notices,
    Projects,
    Runs,
    SessionLog,
    Sessions,
    Statuses,
)
from packages.server.tests.unit.execution.slices import ClaimsAndLocks
from packages.server.tests.unit.journal.fakes import MemoryJournal
from packages.server.tests.unit.shared.clock import START, FixedClock
from packages.server.tests.web.support import schema_named, validate

INSTALL = "1f" * 32


class ClientEvents:
    def __init__(self) -> None:
        self.seen_keys: set[tuple[uuid.UUID, int]] = set()

    async def seen(self, org_id: uuid.UUID, session_id: uuid.UUID, client_seq: int, kind: str) -> bool:
        key = (session_id, client_seq)
        if key in self.seen_keys:
            return False
        self.seen_keys.add(key)
        return True


class HookRecords:
    def __init__(self) -> None:
        self.activity: list[uuid.UUID] = []
        self.commits: list[tuple[str, uuid.UUID | None, uuid.UUID | None]] = []

    async def record_activity(self, session: Session, *, item_id: uuid.UUID | None, at: dt.datetime) -> None:
        self.activity.append(session.id)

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
    ) -> None:
        self.commits.append((sha, session.id if session else None, author_member_id))


class Authors:
    def __init__(self) -> None:
        self.known: dict[str, uuid.UUID] = {}

    async def member_of(self, org_id: uuid.UUID, author_email_sha256: str) -> uuid.UUID | None:
        return self.known.get(author_email_sha256)


def member(name: str) -> uuid.UUID:
    return uuid.uuid5(uuid.NAMESPACE_URL, name)


def device_principal(name: str) -> Principal:
    return Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ, Scope.CLAIMS}),
        trust=TrustLevel.DEVICE_HOOK,
        surface=Surface.LOCAL,
        member_id=member(name),
        device_id=uuid.uuid5(uuid.NAMESPACE_URL, f"device:{name}"),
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
        service = ClaimService(
            self.claims_store, self.claims_store, self.claims_store, self.claims_store, journal, FactBus(), self.clock
        )
        self.coordination = CoordinationApi(service, self.claims_store, self.clock)
        organization, _ = Organization.found(
            org_id=ORG, slug="acme", name="Acme", default_team_id=uuid.uuid4(), now=START
        )
        self.state = MemoryExecution()
        self.identity = Identity(organization, lambda: self.clock.current)
        self.identity.names.update({member("ana"): "Ana", member("ben"): "Ben"})
        project = SessionProject(PROJECT, SOURCE, "acme/payments", dt.timedelta(minutes=10))
        self.sessions = SessionService(
            Sessions(self.state),
            Lanes(self.state),
            Activities(self.state),
            Runs(self.state),
            Statuses(self.state),
            SessionLog(self.state),
            Notices(self.state),
            Projects(project),
            self.identity,
            ClaimsAndLocks(self.coordination, {}),
            Ledger(),
            journal,
            self.clock,
        )
        self.client_events = ClientEvents()
        self.records = HookRecords()
        self.authors = Authors()
        self.hooks = HookService(
            self.sessions,
            self.coordination,
            journal,
            HolderLookup(self.identity, Sessions(self.state)),
            self.identity,
            self.client_events,
            Knowledge(),
            self.records,
            self.authors,
            self.clock,
        )

    async def session_of(self, name: str) -> Principal:
        base = device_principal(name)
        self.identity.known_devices[base.device_id] = Device(  # type: ignore[index]
            org_id=ORG,
            id=base.device_id,  # type: ignore[arg-type]
            kind=DeviceKind.LOCAL,
            name=f"{name}-mbp",
            created_at=START,
            member_id=base.member_id,
            install_id_hash=bytes.fromhex(INSTALL),
        )
        started = await self.sessions.start(
            base,
            SessionStartRequest(
                host_kind="claude-code", host_session_id=name, remote="github.com/acme/payments", branch="main"
            ),
        )
        return session_principal(base, started.session.id)

    def entries(self, kind: str) -> list[object]:
        return [e for entries in self.journal_store.entries_by_chain.values() for e in entries if e.type == kind]

    def types(self) -> list[str]:
        return [entry.type for entries in self.journal_store.entries_by_chain.values() for entry in entries]


def event(name: str, *paths: str, seq: int = 1, **fields: object) -> dict[str, object]:
    return {
        "v": 1,
        "event": name,
        "host": {"kind": "claude-code", "detected_by": "payload", "event_name": "PreToolUse", "session_id": "ana"},
        "repo": {"branch": "main"},
        "paths": [{"path": path, "op": "modify"} for path in paths],
        "client": {"seq": seq, "idempotency_key": f"k:{seq}", "time": "2026-12-21T10:00:00.000000Z"},
        **fields,
    }


async def test_an_edit_intent_on_a_free_path_claims_it_automatically() -> None:
    world = World(CoordinationPolicy())
    ana = await world.session_of("ana")
    assert ana.session_id is not None
    wire = (await world.hooks.handle(ana, ana.session_id, event("edit.intent", "src/a.py"))).wire()
    validate(wire, schema_named("HookAnswer"))
    assert wire["decision"] == "allow"
    assert [g["path"] for g in wire["granted"]] == ["src/a.py"]
    assert wire["session"]["id"] == encode("ses", ana.session_id)
    assert wire["policy"]["auto_mode"] == "exclusive"
    assert world.records.activity == [ana.session_id]


async def test_an_edit_inside_a_foreign_claim_warns_in_advise_and_denies_in_enforce() -> None:
    for enforcement, decision in ((Enforcement.ADVISE, "warn"), (Enforcement.ENFORCE, "deny")):
        world = World(CoordinationPolicy(enforcement=enforcement))
        ben = await world.session_of("ben")
        await world.coordination.claims.request(
            ben, ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("src/**",), reason="refund refactor")
        )
        ana = await world.session_of("ana")
        assert ana.session_id is not None
        wire = (await world.hooks.handle(ana, ana.session_id, event("edit.intent", "src/a.py"))).wire()
        validate(wire, schema_named("HookAnswer"))
        assert wire["decision"] == decision
        assert "is held by Ben (Claude Code on ben-mbp)" in wire["text"]
        assert "«refund refactor»" in wire["text"]
        assert wire["options"] == ["wait", "request_handoff", "pick_other_work"]
        (conflict,) = wire["conflicts"]
        assert conflict["holder"]["member"]["display_name"] == "Ben"
        assert conflict["holder"]["session"]["id"] == encode("ses", ben.session_id)  # type: ignore[arg-type]
        assert ("edit.inside_foreign_claim" in world.types()) is (enforcement is Enforcement.ENFORCE)


async def test_a_viewers_edit_intent_claims_nothing_and_answers_as_a_refused_claim() -> None:
    for enforcement, decision in ((Enforcement.ADVISE, "warn"), (Enforcement.ENFORCE, "deny")):
        world = World(CoordinationPolicy(enforcement=enforcement))
        world.claims_store.roles[member("ana")] = ProjectRole.VIEWER
        ana = await world.session_of("ana")
        assert ana.session_id is not None
        wire = (await world.hooks.handle(ana, ana.session_id, event("edit.intent", "src/a.py"))).wire()
        validate(wire, schema_named("HookAnswer"))
        assert wire["decision"] == decision
        assert wire["granted"] == []
        assert "You view this project, so you cannot claim in it." in wire["text"]
        assert world.claims_store.rows == {}


async def test_a_denied_edit_names_how_many_wait_already_and_where_the_caller_would_queue() -> None:
    world = World(CoordinationPolicy(enforcement=Enforcement.ENFORCE))
    world.identity.names.update({member("cai"): "Cai", member("dia"): "Dia"})
    ben = await world.session_of("ben")
    await world.coordination.claims.request(
        ben, ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("reports/**",), reason="quarterly figures")
    )
    for name in ("cai", "dia"):
        waiter = await world.session_of(name)
        spec = ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("reports/q3-summary.md",), wait=True)
        assert (await world.coordination.claims.request(waiter, spec)).claim.state is ClaimState.WAITING
    ana = await world.session_of("ana")
    assert ana.session_id is not None
    wire = (await world.hooks.handle(ana, ana.session_id, event("edit.intent", "reports/q3-summary.md"))).wire()
    validate(wire, schema_named("HookAnswer"))
    (conflict,) = wire["conflicts"]
    assert conflict["queue_length"] == 2
    assert "Options: wait (you would be 3rd)" in wire["text"]


async def test_an_edit_record_holds_paths_and_hashes_and_a_move_extends_the_claim() -> None:
    world = World(CoordinationPolicy())
    ana = await world.session_of("ana")
    assert ana.session_id is not None
    claimed = await world.coordination.claims.request(
        ana, ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("src/api/**",))
    )
    done = event(
        "edit.done",
        seq=3,
        tool={"name": "Edit", "kind": "move"},
        done={
            "outcome": "ok",
            "duration_ms": 12,
            "content_hashes": {"lib/new.py": "a" * 40},
            "moves": [{"from": "src/api/old.py", "to": "lib/new.py"}],
        },
    )
    done["paths"] = [{"path": "src/api/old.py", "op": "move_from"}, {"path": "lib/new.py", "op": "move_to"}]
    await world.hooks.handle(ana, ana.session_id, done)
    (recorded,) = world.entries("tool.recorded")
    assert recorded.payload["paths"] == ["lib/new.py"]  # type: ignore[attr-defined]
    assert recorded.payload["content_hashes"] == ["a" * 40]  # type: ignore[attr-defined]
    assert recorded.client.seq == 3  # type: ignore[attr-defined]
    assert [p.text for p in world.claims_store.rows[claimed.claim.id].patterns] == ["src/api/**", "lib/new.py"]


async def test_the_session_end_hook_ends_the_session() -> None:
    world = World(CoordinationPolicy())
    ana = await world.session_of("ana")
    assert ana.session_id is not None
    wire = (await world.hooks.handle(ana, ana.session_id, event("session.end"))).wire()
    assert wire["session"]["state"] == "ended"
    assert world.state.sessions[ana.session_id].state is SessionState.ENDED


async def test_an_unknown_host_reports_its_key_names_never_their_values() -> None:
    world = World(CoordinationPolicy())
    ana = await world.session_of("ana")
    assert ana.session_id is not None
    unknown = event("turn.start", unknown_keys=["prompt", "cwd"])
    unknown["host"] = {"kind": "unknown", "detected_by": "declared", "event_name": "Odd", "session_id": "x"}
    await world.hooks.handle(ana, ana.session_id, unknown)
    (reported,) = world.entries("hook.unknown_payload")
    assert reported.payload == {"host_kind": "unknown", "event": "Odd", "keys": ["prompt", "cwd"]}  # type: ignore[attr-defined]
    assert world.state.sessions[ana.session_id].turn_started_at == world.clock.current


async def test_a_pre_commit_check_denies_paths_others_hold_in_enforce() -> None:
    world = World(CoordinationPolicy(enforcement=Enforcement.ENFORCE))
    ben = await world.session_of("ben")
    await world.coordination.claims.request(
        ben, ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("docs/**",), mode=Mode.EXCLUSIVE)
    )
    ana = await world.session_of("ana")
    commit = {
        "v": 1,
        "event": "commit.intent",
        "repo": {"remote": "github.com/acme/payments", "branch": "main"},
        "session_hint": {"session": encode("ses", ana.session_id), "host_kind": "claude-code"},  # type: ignore[arg-type]
        "paths": [{"path": "docs/a.md", "op": "modify"}],
        "batch": {"index": 0, "count": 1},
        "client": {"idempotency_key": "git:1:0"},
    }
    wire = (await world.hooks.git_event(device_principal("ana"), commit)).wire()
    validate(wire, schema_named("HookAnswer"))
    assert wire["decision"] == "deny"
    assert "is held by Ben" in wire["text"]


async def test_a_commit_hook_records_the_commit_with_its_author_and_never_the_email_hash() -> None:
    world = World(CoordinationPolicy())
    ana = await world.session_of("ana")
    digest = "ab" * 32
    world.authors.known[digest] = member("ana")
    done = {
        "v": 1,
        "event": "commit.done",
        "repo": {"remote": "github.com/acme/payments", "branch": "main"},
        "session_hint": {"session": None},
        "paths": [{"path": "src/a.py", "op": "modify"}],
        "commit": {"sha": "c" * 40, "parents": ["d" * 40], "author_email_sha256": digest},
        "batch": {"index": 0, "count": 1},
        "client": {"idempotency_key": "git:2:0"},
    }
    await world.hooks.git_event(device_principal("ana"), done)
    assert world.records.commits == [("c" * 40, ana.session_id, member("ana"))]
    assert digest not in str(world.journal_store.entries_by_chain)


def replay_batch(session_id: uuid.UUID, *events: dict[str, object], install: str = INSTALL) -> dict[str, object]:
    return {
        "install_id_hash": install,
        "sessions": [{"local_key": "local-1", "server_session": encode("ses", session_id), "events": list(events)}],
    }


async def test_a_replay_never_claims_and_reports_edits_inside_claims_granted_during_the_outage() -> None:
    world = World(CoordinationPolicy())
    ana = await world.session_of("ana")
    assert ana.session_id is not None
    lease_before = world.state.sessions[ana.session_id].lease_end
    world.clock.advance(minutes=1)
    ben = await world.session_of("ben")
    claim = await world.coordination.claims.request(
        ben, ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("src/**",))
    )
    edit = event("edit.done", "src/a.py", seq=9, tool={"name": "Write", "kind": "modify"}, done={"outcome": "ok"})
    result = (await world.hooks.replay(device_principal("ana"), replay_batch(ana.session_id, edit))).wire()
    validate(result, schema_named("ReplayResult"))
    assert (result["accepted"], result["duplicates"]) == (1, 0)
    assert result["sessions"] == [{"local_key": "local-1", "session": encode("ses", ana.session_id)}]
    assert result["conflicts_after_outage"] == [{"path": "src/a.py", "claims": [encode("clm", claim.claim.id)]}]
    held_by_ana = [
        c
        for c in world.claims_store.rows.values()
        if c.holder.session_id == ana.session_id and c.state is ClaimState.GRANTED
    ]
    assert held_by_ana == []
    assert world.state.sessions[ana.session_id].lease_end == lease_before
    (recorded,) = world.entries("tool.recorded")
    assert recorded.attribution.trust is TrustLevel.REPLAYED  # type: ignore[attr-defined]
    assert recorded.client.outage  # type: ignore[attr-defined]
    assert ben.session_id is not None
    notices = await world.sessions.take_notices(ORG, ben.session_id)
    assert [n.kind for n in notices] == ["conflict_after_outage"]


async def test_each_client_sequence_is_recorded_once_live_or_replayed() -> None:
    world = World(CoordinationPolicy())
    ana = await world.session_of("ana")
    assert ana.session_id is not None
    edit = event("edit.done", "src/a.py", seq=4, tool={"name": "Write", "kind": "modify"}, done={"outcome": "ok"})
    await world.hooks.handle(ana, ana.session_id, edit)
    again = event("edit.done", "src/b.py", seq=5, tool={"name": "Write", "kind": "modify"}, done={"outcome": "ok"})
    first = (await world.hooks.replay(device_principal("ana"), replay_batch(ana.session_id, edit, again))).wire()
    assert (first["accepted"], first["duplicates"]) == (1, 1)
    second = (await world.hooks.replay(device_principal("ana"), replay_batch(ana.session_id, edit, again))).wire()
    assert (second["accepted"], second["duplicates"]) == (0, 2)
    assert len(world.entries("tool.recorded")) == 2


async def test_a_local_session_the_server_never_saw_is_started_by_its_replay() -> None:
    world = World(CoordinationPolicy())
    await world.session_of("ana")
    start = event("session.start", seq=1)
    start["host"] = {"kind": "codex", "detected_by": "payload", "event_name": "SessionStart", "session_id": "offline"}
    start["repo"] = {"remote": "github.com/acme/payments", "branch": "main"}
    batch = {"install_id_hash": INSTALL, "sessions": [{"local_key": "offline", "start": start, "events": []}]}
    result = (await world.hooks.replay(device_principal("ana"), batch)).wire()
    (created,) = result["sessions"]
    assert created["local_key"] == "offline"
    started = [s for s in world.state.sessions.values() if s.host_session_id == "offline"]
    assert [encode("ses", s.id) for s in started] == [created["session"]]


async def test_a_replay_from_another_installation_is_refused() -> None:
    world = World(CoordinationPolicy())
    ana = await world.session_of("ana")
    with pytest.raises(Forbidden) as refused:
        await world.hooks.replay(device_principal("ana"), replay_batch(ana.session_id, install="0e" * 32))  # type: ignore[arg-type]
    assert refused.value.aftermath is not None
    await refused.value.aftermath()
    (journaled,) = world.entries("access.refused")
    assert journaled.payload["operation"] == "replaySession"  # type: ignore[attr-defined]


async def test_a_replay_from_a_revoked_device_is_refused() -> None:
    world = World(CoordinationPolicy())
    ana = await world.session_of("ana")
    device = world.identity.known_devices[device_principal("ana").device_id]  # type: ignore[index]
    device.status = DeviceStatus.REVOKED
    with pytest.raises(Forbidden, match="revoked device"):
        await world.hooks.replay(device_principal("ana"), replay_batch(ana.session_id))  # type: ignore[arg-type]
