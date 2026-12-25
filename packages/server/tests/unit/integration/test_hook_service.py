"""The hook endpoints through the real session and claim services on in-memory stores: edit intents (warn and
deny), edit records, git checks, commits, the end of a session, unknown hosts and outage replay (contracts/hooks.md;
claims.md P1, P2, P11, P15). Every answer is checked against the contract's ``HookAnswer``."""

import datetime as dt
import uuid
from collections.abc import Callable, Sequence
from typing import cast

import pytest

from baton_protocol.canonical import format_time
from baton_protocol.ids import decode, encode
from baton_server.coordination.application.api import CoordinationApi
from baton_server.coordination.application.claims import ClaimService, ClaimSpec
from baton_server.coordination.domain.claims import ClaimState, Mode, ResourceKind
from baton_server.coordination.domain.policy import CoordinationPolicy, Enforcement
from baton_server.execution.application.ports import SessionProject
from baton_server.execution.application.sessions import SessionService, SessionStartRequest
from baton_server.execution.domain.sessions import EndReason, Session, SessionState
from baton_server.execution.domain.work import Activity
from baton_server.identity.domain.devices import Device, DeviceKind, DeviceStatus
from baton_server.identity.domain.organization import Organization
from baton_server.identity.domain.tokens import TokenKind
from baton_server.integration.hooks.service import HolderLookup, HookService, client_time
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import Forbidden, NotFound, RateLimited, ValidationFailed
from baton_server.shared.kernel.events import PathMention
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
    ReplayDays,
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
    """The client event log with each sequence's arrival in database time, as ``client_events.received_at``, and
    whether a replay brought it, as ``client_events.replayed``."""

    def __init__(self, clock: FixedClock) -> None:
        self.clock = clock
        self.received: dict[tuple[uuid.UUID, int], dt.datetime] = {}
        self.replayed: set[tuple[uuid.UUID, int]] = set()

    async def seen(
        self, org_id: uuid.UUID, session_id: uuid.UUID, client_seq: int, kind: str, *, replayed: bool = False
    ) -> bool:
        key = (session_id, client_seq)
        if key in self.received:
            return False
        self.received[key] = await self.clock.now()
        if replayed:
            self.replayed.add(key)
        return True

    async def received_before(self, org_id: uuid.UUID, session_id: uuid.UUID, client_seq: int) -> dt.datetime | None:
        earlier = [
            seq
            for session, seq in self.received
            if session == session_id and seq < client_seq and (session, seq) not in self.replayed
        ]
        return self.received[(session_id, max(earlier))] if earlier else None


class HookRecords:
    def __init__(self) -> None:
        self.commits: list[tuple[str, uuid.UUID | None, uuid.UUID | None]] = []
        self.resolutions: list[tuple[str, tuple[uuid.UUID, ...]]] = []
        """Each commit's session resolution and candidates, in the order the commits were recorded."""
        self.committed: list[PathMention] = []
        self.works: list[tuple[uuid.UUID | None, uuid.UUID | None]] = []
        """Each commit's activity and run step, in the order the commits were recorded."""
        self.queued: list[tuple[uuid.UUID, uuid.UUID, str, str]] = []
        """Each commit a push named that no record holds: (project, source, branch, sha), each sha once."""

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
        self.resolutions.append((session_resolution, tuple(session_candidates)))
        self.committed.extend(committed)
        self.works.append((activity_id, step_id))

    async def queue_pushed_commits(
        self, principal: Principal, *, project_id: uuid.UUID, source_id: uuid.UUID, branch: str, shas: Sequence[str]
    ) -> None:
        known = {sha for sha, _, _ in self.commits} | {queued[3] for queued in self.queued}
        for sha in shas:
            if sha not in known:
                self.queued.append((project_id, source_id, branch, sha))
                known.add(sha)


class HolderNotes:
    """The inbox notices the hooks send claim holders: (member, claim, project, summary)."""

    def __init__(self) -> None:
        self.told: list[tuple[uuid.UUID, uuid.UUID, uuid.UUID | None, str]] = []

    async def tell(
        self,
        org_id: uuid.UUID,
        member_id: uuid.UUID,
        *,
        claim_id: uuid.UUID,
        project_id: uuid.UUID | None,
        summary: str,
    ) -> None:
        self.told.append((member_id, claim_id, project_id, summary))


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
        self.ledger = Ledger()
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
            self.ledger,
            journal,
            self.clock,
        )
        self.client_events = ClientEvents(self.clock)
        self.records = HookRecords()
        self.authors = Authors()
        self.inbox = HolderNotes()
        self.replay_days = ReplayDays(self.clock)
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
            self.inbox,
            self.clock,
            self.replay_days,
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
    assert [counted[0] for counted in world.ledger.counted] == [ana.session_id]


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
        assert "edit.inside_foreign_claim" in world.types(), "both levels journal the edit (R8.3)"


async def test_a_denied_edit_names_its_path_so_the_journal_finds_it_by_path() -> None:
    world = World(CoordinationPolicy(enforcement=Enforcement.ENFORCE))
    ben = await world.session_of("ben")
    await world.coordination.claims.request(
        ben, ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("src/**",))
    )
    ana = await world.session_of("ana")
    assert ana.session_id is not None

    await world.hooks.handle(ana, ana.session_id, event("edit.intent", "src/API/Users.py"))

    (denied,) = world.entries("edit.inside_foreign_claim")
    assert [(p.source_id, p.path, p.path_key, p.role) for p in denied.paths] == [  # type: ignore[attr-defined]
        (SOURCE, "src/API/Users.py", "src/api/users.py", "edited")
    ]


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


async def test_an_edit_is_journaled_with_its_tool_path_hash_outcome_and_duration_only() -> None:
    """AC-57: the record of Ana's edit of src/a.py holds the tool name, the path, the content hash after the edit,
    the outcome and the duration, and nothing of the tool's input or output."""
    world = World(CoordinationPolicy())
    ana = await world.session_of("ana")
    assert ana.session_id is not None
    done = event(
        "edit.done",
        "src/a.py",
        seq=2,
        tool={"name": "Edit", "kind": "modify"},
        done={"outcome": "error", "duration_ms": 37, "content_hashes": {"src/a.py": "b" * 40}, "moves": []},
    )

    await world.hooks.handle(ana, ana.session_id, done)

    (recorded,) = world.entries("tool.recorded")
    assert recorded.payload == {  # type: ignore[attr-defined]
        "tool": "Edit",
        "paths": ["src/a.py"],
        "content_hashes": ["b" * 40],
        "outcome": "error",
        "duration_ms": 37,
        "tool_use_id": None,
        "moves": [],
        "branch": "main",
    }


async def test_the_session_end_hook_ends_the_session() -> None:
    world = World(CoordinationPolicy())
    ana = await world.session_of("ana")
    assert ana.session_id is not None
    wire = (await world.hooks.handle(ana, ana.session_id, event("session.end"))).wire()
    assert wire["session"]["state"] == "ended"
    assert world.state.sessions[ana.session_id].state is SessionState.ENDED


async def test_an_unknown_host_reports_its_key_names_never_their_values() -> None:
    """AC-482: Adapters are tested on recorded payloads, and an unknown shape lets the action through."""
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
    """AC-481: A shell command that writes a file is caught at commit."""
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


def push_batch(paths: list[dict[str, str]]) -> dict[str, object]:
    return {
        "v": 1,
        "event": "push.intent",
        "repo": {"remote": "github.com/acme/payments", "branch": "main"},
        "session_hint": {"session": None},
        "paths": paths,
        "batch": {"index": 0, "count": 1},
        "client": {"idempotency_key": "git:push:0"},
    }


async def test_a_push_batch_answers_its_conflicts_in_the_order_sent_a_moves_source_among_them() -> None:
    world = World(CoordinationPolicy(enforcement=Enforcement.ENFORCE))
    ben = await world.session_of("ben")
    held = {}
    for path in ("docs/a.md", "docs/b.md", "docs/c.md"):
        result = await world.coordination.claims.request(
            ben, ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=(path,), mode=Mode.EXCLUSIVE)
        )
        held[path] = encode("clm", result.claim.id)
    batch = push_batch(
        [
            {"path": "docs/c.md", "op": "modify"},
            {"path": "docs/b.md", "op": "move_from"},
            {"path": "lib/b.md", "op": "move_to"},
            {"path": "docs/c.md", "op": "modify"},
            {"path": "docs/a.md", "op": "create"},
        ]
    )
    wire = (await world.hooks.git_event(device_principal("ana"), batch)).wire()
    assert wire["decision"] == "deny"
    assert [item["claim"] for item in wire["conflicts"]] == [held["docs/c.md"], held["docs/b.md"], held["docs/a.md"]]


async def test_a_push_batch_with_a_name_that_is_not_a_wire_path_is_refused_naming_its_place() -> None:
    world = World(CoordinationPolicy())
    batch = push_batch([{"path": "docs/a.md", "op": "modify"}, {"path": "docs//b.md", "op": "create"}])
    with pytest.raises(ValidationFailed) as refused:
        await world.hooks.git_event(device_principal("ana"), batch)
    assert refused.value.slug == "invalid-path"
    assert refused.value.extensions["errors"] == [{"pointer": "/paths/1/path", "message": "empty-segment"}]


async def test_a_pre_commit_check_tells_the_session_its_claim_was_broken_and_when() -> None:
    """AC-485: pre-commit tells a session whose claim ended: its claim on the committed path, why and when."""
    world = World(CoordinationPolicy(enforcement=Enforcement.ENFORCE))
    ana = await world.session_of("ana")
    held = await world.coordination.claims.request(
        ana, ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("src/a.py",), mode=Mode.EXCLUSIVE)
    )
    lea = await world.session_of("lea")
    world.claims_store.roles[lea.member_id] = ProjectRole.MAINTAINER  # type: ignore[index]
    await world.coordination.claims.break_claim(
        lea, held.claim.id, reason="the refund release cannot wait", confirm_active=True
    )  # 10:00
    world.clock.advance(minutes=5)
    commit = {
        "v": 1,
        "event": "commit.intent",
        "repo": {"remote": "github.com/acme/payments", "branch": "main"},
        "session_hint": {"session": encode("ses", ana.session_id), "host_kind": "claude-code"},  # type: ignore[arg-type]
        "paths": [{"path": "src/a.py", "op": "modify"}],
        "held_tokens": [{"claim": encode("clm", held.claim.id), "fencing_token": held.claim.fencing_token}],
        "batch": {"index": 0, "count": 1},
        "client": {"idempotency_key": "git:2:0"},
    }
    wire = (await world.hooks.git_event(device_principal("ana"), commit)).wire()
    validate(wire, schema_named("HookAnswer"))
    assert [(item["claim"], item["reason"], item["at"], item["patterns"]) for item in wire["lost"]] == [
        (encode("clm", held.claim.id), "broken", format_time(START), ["src/a.py"])
    ]
    assert f"your claim on src/a.py ({encode('clm', held.claim.id)}) broken at 10:00" in wire["text"]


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


def delegated_principal(name: str) -> Principal:
    """A service account's delegated token acting for ``name``: no device and no session of its own."""
    return Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ, Scope.CLAIMS}),
        trust=TrustLevel.SERVICE,
        surface=Surface.API_TOKENS,
        member_id=member(name),
        service_account_id=uuid.uuid5(uuid.NAMESPACE_URL, "service-account:reporting"),
        on_behalf_of=member(name),
        token_kind=TokenKind.DELEGATED.value,
    )


def console_principal(name: str) -> Principal:
    """The person signed in to the console, with no baton session."""
    return Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ, Scope.CLAIMS}),
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=member(name),
        console_session_id=uuid.uuid5(uuid.NAMESPACE_URL, f"console:{name}"),
        org_role=OrgRole.MEMBER,
    )


DEVICELESS = pytest.mark.parametrize(
    "caller", [delegated_principal("ana"), console_principal("ana")], ids=["delegated", "console"]
)


def commit_done(hint: str | None) -> dict[str, object]:
    return {
        "v": 1,
        "event": "commit.done",
        "repo": {"remote": "github.com/acme/payments", "branch": "main"},
        "session_hint": {"session": hint},
        "paths": [{"path": "src/a.py", "op": "modify"}],
        "commit": {"sha": "e" * 40, "parents": ["d" * 40]},
        "batch": {"index": 0, "count": 1},
        "client": {"idempotency_key": "git:3:0"},
    }


@DEVICELESS
async def test_a_deviceless_caller_cannot_post_a_hook_event_into_its_members_laptop_session(caller: Principal) -> None:
    """A delegated token or the console naming Ana's laptop session is refused like an unknown id: the session is not
    renewed and nothing is journaled, so the journal never names the laptop's agent for what the caller did."""
    world = World(CoordinationPolicy())
    ana = await world.session_of("ana")
    assert ana.session_id is not None
    before = (world.types(), world.state.sessions[ana.session_id].last_heartbeat_at)
    world.clock.advance(minutes=1)
    with pytest.raises(NotFound):
        await world.hooks.handle(caller, ana.session_id, event("edit.intent", "src/a.py"))
    laptop = world.state.sessions[ana.session_id]
    assert (world.types(), laptop.last_heartbeat_at) == before
    assert world.ledger.counted == []


async def test_the_devices_own_hook_event_still_acts_in_its_session() -> None:
    world = World(CoordinationPolicy())
    ana = await world.session_of("ana")
    assert ana.session_id is not None
    wire = (await world.hooks.handle(device_principal("ana"), ana.session_id, event("edit.intent", "src/a.py"))).wire()
    validate(wire, schema_named("HookAnswer"))
    assert [counted[0] for counted in world.ledger.counted] == [ana.session_id]
    assert "claim.granted" in world.types()


PAYOUTS, RESEARCH_STEP = uuid.UUID(int=0xA1), uuid.UUID(int=0xA2)


def working(world: World, session_id: uuid.UUID, started: dt.datetime) -> Activity:
    """The session's activity on the research step of the payouts task, started at ``started``, server time."""
    activity, _ = Activity.start(
        org_id=ORG,
        activity_id=uuid.uuid4(),
        session_id=session_id,
        item_id=PAYOUTS,
        title="Compare the regional programmes",
        now=started,
        step_id=RESEARCH_STEP,
    )
    world.state.activities[activity.id] = activity
    return activity


async def test_a_hook_event_counts_to_the_item_activity_and_step_its_session_runs() -> None:
    """R36.1: a session's time inside an activity is that activity's, its item's and its step's. Ana's session runs an
    activity on the research step of the payouts task, so her prompt's interval carries all three."""
    world = World(CoordinationPolicy())
    ana = await world.session_of("ana")
    assert ana.session_id is not None
    activity = working(world, ana.session_id, world.clock.current)

    await world.hooks.handle(ana, ana.session_id, event("turn.start"))

    assert [counted[2:] for counted in world.ledger.counted] == [(PAYOUTS, activity.id, RESEARCH_STEP)]


@pytest.mark.parametrize("state", ["paused", "started after the event"])
async def test_a_hook_event_counts_to_the_project_only_when_no_activity_ran_at_its_server_time(state: str) -> None:
    """An interval takes the work running at its event's server time. A paused activity's time stops, as its own
    active time does; and an activity whose unit committed while the event's was open started after the event, when
    its step's run may not have started either. Either way Ana's prompt counts to the session's project only."""
    world = World(CoordinationPolicy())
    ana = await world.session_of("ana")
    assert ana.session_id is not None
    if state == "paused":
        working(world, ana.session_id, world.clock.current).transition("pause", world.clock.current)
    else:
        working(world, ana.session_id, world.clock.current + dt.timedelta(seconds=1))

    await world.hooks.handle(ana, ana.session_id, event("turn.start"))

    assert [counted[2:] for counted in world.ledger.counted] == [(None, None, None)]


def buffered(seq: int, at: dt.datetime | None) -> dict[str, object]:
    """A prompt Ana's CLI buffered at ``at`` during an outage; with no ``client.time`` when it kept none."""
    client: dict[str, object] = {"seq": seq, "idempotency_key": f"buffered:{seq}"}
    if at is not None:
        client["time"] = at.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    return {**event("turn.start", seq=seq), "client": client}


async def test_a_replayed_event_counts_at_the_time_its_device_buffered_it_and_never_after_the_replay() -> None:
    """R36.1 over an outage: Ana's laptop buffered her prompts while baton was away. One buffered half an hour ago,
    inside her activity, counts then to the activity, its item and its step; one whose time is ahead of the server's
    clock counts at the replay's arrival, never after it; one the CLI kept no time for counts nothing, since no moment
    is known for it."""
    world = World(CoordinationPolicy())
    ana = await world.session_of("ana")
    assert ana.session_id is not None
    now = world.clock.advance(hours=3)
    activity = working(world, ana.session_id, now - dt.timedelta(hours=1))
    prompts = (
        buffered(1, now - dt.timedelta(minutes=30)),
        buffered(2, now + dt.timedelta(minutes=3)),
        buffered(3, None),
    )

    await world.hooks.replay(device_principal("ana"), replay_batch(ana.session_id, *prompts))

    work = (PAYOUTS, activity.id, RESEARCH_STEP)
    assert world.ledger.counted == [
        (ana.session_id, now - dt.timedelta(minutes=30), *work),
        (ana.session_id, now, *work),
    ]


async def test_a_replayed_event_buffered_before_its_activity_started_counts_to_the_project_only() -> None:
    """An event counts to the work running at its time, for a replayed one the time its device buffered it, not the
    replay's arrival: Ana started her activity an hour ago, so the prompt her laptop buffered two hours ago counts to
    her session's project alone, and the one half an hour ago counts to the activity, its item and its step."""
    world = World(CoordinationPolicy())
    ana = await world.session_of("ana")
    assert ana.session_id is not None
    now = world.clock.advance(hours=3)
    activity = working(world, ana.session_id, now - dt.timedelta(hours=1))
    prompts = (buffered(1, now - dt.timedelta(hours=2)), buffered(2, now - dt.timedelta(minutes=30)))

    await world.hooks.replay(device_principal("ana"), replay_batch(ana.session_id, *prompts))

    assert [counted[2:] for counted in world.ledger.counted] == [
        (None, None, None),
        (PAYOUTS, activity.id, RESEARCH_STEP),
    ]


async def test_a_replay_that_names_an_ended_session_counts_only_the_times_it_lived() -> None:
    """A buffered time counts only while its session lived, from its start to its end. Ana's session lived ten
    minutes and ended; a replay that names it brings a prompt from an hour before it started, one from inside its life,
    one from after its end and one ahead of the server's clock, which would count at the replay's arrival. Only the one
    inside its life counts."""
    world = World(CoordinationPolicy())
    ana = await world.session_of("ana")
    assert ana.session_id is not None
    started = world.clock.current
    world.state.sessions[ana.session_id].end(now=world.clock.advance(minutes=10), reason=EndReason.HOST_END)
    arrival = world.clock.advance(hours=1)
    prompts = (
        buffered(1, started - dt.timedelta(hours=1)),
        buffered(2, started + dt.timedelta(minutes=5)),
        buffered(3, started + dt.timedelta(minutes=30)),
        buffered(4, arrival + dt.timedelta(minutes=3)),
    )

    await world.hooks.replay(device_principal("ana"), replay_batch(ana.session_id, *prompts))

    assert [counted[:2] for counted in world.ledger.counted] == [(ana.session_id, started + dt.timedelta(minutes=5))]


async def test_a_replay_counts_the_buffered_start_of_the_session_it_creates_and_nothing_before_it() -> None:
    """A session a replay creates lived from the start its device buffered, not from the replay's arrival: Ana's
    laptop buffered a session's start two hours ago, a prompt an hour before that start and one an hour after it. The
    session starts at the arrival, yet its start counts at the time the laptop buffered it, as every start counts, and
    so does the prompt after it; the one before counts nothing."""
    world = World(CoordinationPolicy())
    await world.session_of("ana")
    arrival = world.clock.advance(hours=4)
    born = arrival - dt.timedelta(hours=2)
    prompts = [
        {
            **event("turn.start", seq=seq, host=OFFLINE_HOST),
            "client": {"seq": seq, "idempotency_key": f"k:{seq}", "time": format_time(at)},
        }
        for seq, at in ((2, born - dt.timedelta(hours=1)), (3, born + dt.timedelta(hours=1)))
    ]

    created = (
        await world.hooks.replay(device_principal("ana"), offline_batch(prompts, start=born_offline_start(born)))
    ).wire()["sessions"]

    session_id = decode(created[0]["session"], "ses")
    assert [counted[:2] for counted in world.ledger.counted] == [
        (session_id, born),
        (session_id, born + dt.timedelta(hours=1)),
    ]


async def test_a_replayed_session_end_adds_no_active_time() -> None:
    """A session's end is no work, live or replayed: Ana's laptop replays a prompt buffered ten minutes ago and her
    session's end buffered five minutes ago, each with its time. The prompt counts; the end adds nothing, and ends the
    session."""
    world = World(CoordinationPolicy())
    ana = await world.session_of("ana")
    assert ana.session_id is not None
    now = world.clock.advance(hours=1)
    end = {
        **event("session.end", seq=2),
        "client": {"seq": 2, "idempotency_key": "buffered:2", "time": format_time(now - dt.timedelta(minutes=5))},
    }

    await world.hooks.replay(
        device_principal("ana"), replay_batch(ana.session_id, buffered(1, now - dt.timedelta(minutes=10)), end)
    )

    assert [counted[:2] for counted in world.ledger.counted] == [(ana.session_id, now - dt.timedelta(minutes=10))]
    assert not world.state.sessions[ana.session_id].live


@DEVICELESS
@pytest.mark.parametrize("hinted", [True, False], ids=["hinted", "left-out"])
async def test_a_deviceless_callers_commit_is_never_its_members_laptop_sessions(
    caller: Principal, hinted: bool
) -> None:
    """The hinted laptop session is not the caller's, and a deviceless caller has no session on this device to take
    as the only match (contracts/hooks.md "Session resolution"): the commit is recorded with no session."""
    world = World(CoordinationPolicy())
    ana = await world.session_of("ana")
    assert ana.session_id is not None
    hint = encode("ses", ana.session_id) if hinted else None
    await world.hooks.git_event(caller, commit_done(hint))
    assert world.records.commits == [("e" * 40, None, None)]


async def test_a_commit_names_each_valid_file_once_as_committed_with_the_projects_path_key() -> None:
    world = World(CoordinationPolicy())
    await world.session_of("ana")
    done = {
        "v": 1,
        "event": "commit.done",
        "repo": {"remote": "github.com/acme/payments", "branch": "main"},
        "session_hint": {"session": None},
        "paths": [
            {"path": "Docs/Guide.md", "op": "modify"},
            {"path": "Docs/Guide.md", "op": "modify"},
            {"path": "../outside.md", "op": "add"},
            {"path": "src/b.py", "op": "add"},
        ],
        "commit": {"sha": "e" * 40, "parents": [], "author_email_sha256": None},
        "batch": {"index": 0, "count": 1},
        "client": {"idempotency_key": "git:3:0"},
    }
    await world.hooks.git_event(device_principal("ana"), done)
    assert [(m.source_id, m.path, m.path_key, m.role) for m in world.records.committed] == [
        (SOURCE, "Docs/Guide.md", "docs/guide.md", "committed"),
        (SOURCE, "src/b.py", "src/b.py", "committed"),
    ]


def commit_of(*names: str) -> dict[str, object]:
    return {
        "v": 1,
        "event": "commit.done",
        "repo": {"remote": "github.com/acme/payments", "branch": "main"},
        "session_hint": {"session": None},
        "paths": [{"path": name, "op": "add"} for name in names],
        "commit": {"sha": "f" * 40, "parents": [], "author_email_sha256": None},
        "batch": {"index": 0, "count": 1},
        "client": {"idempotency_key": "git:4:0"},
    }


async def test_names_that_differ_only_by_case_are_one_committed_path_where_case_does_not_count() -> None:
    world = World(CoordinationPolicy())  # case-insensitive, the default: both names have the key readme.md
    await world.session_of("ana")

    await world.hooks.git_event(device_principal("ana"), commit_of("README.md", "readme.md"))

    assert [(m.path, m.path_key) for m in world.records.committed] == [("README.md", "readme.md")]


async def test_names_that_differ_only_by_case_stay_two_committed_paths_where_case_counts() -> None:
    world = World(CoordinationPolicy(case_sensitive=True))
    await world.session_of("ana")

    await world.hooks.git_event(device_principal("ana"), commit_of("README.md", "readme.md"))

    assert [(m.path, m.path_key) for m in world.records.committed] == [
        ("README.md", "README.md"),
        ("readme.md", "readme.md"),
    ]


def replay_batch(session_id: uuid.UUID, *events: dict[str, object], install: str = INSTALL) -> dict[str, object]:
    return {
        "install_id_hash": install,
        "sessions": [{"local_key": "local-1", "server_session": encode("ses", session_id), "events": list(events)}],
    }


async def test_a_replay_never_claims_and_reports_edits_inside_claims_granted_during_the_outage() -> None:
    """AC-390: A replay reports every claim granted during the outage, and one granted just before it."""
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


async def test_the_holders_member_hears_in_the_inbox_which_path_was_edited_inside_the_claim_during_the_outage() -> None:
    world = World(CoordinationPolicy())
    ana = await world.session_of("ana")
    assert ana.session_id is not None
    world.clock.advance(minutes=1)
    ben = await world.session_of("ben")
    held = await world.coordination.claims.request(
        ben, ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("src/**",))
    )

    await world.hooks.replay(device_principal("ana"), replay_batch(ana.session_id, *offline_edit("src/a.py", 9)))

    # A session that ends or goes quiet never reads its notices; the person still hears of it (D331).
    assert world.inbox.told == [
        (
            member("ben"),
            held.claim.id,
            PROJECT,
            "baton: a session edited src/a.py inside your claim while it was offline",
        )
    ]


def offline_edit(path: str, seq: int) -> list[dict[str, object]]:
    """The buffered pair of one edit made while baton was unreachable."""
    intent = event("edit.intent", path, seq=seq, tool={"name": "Write", "kind": "modify"})
    done = event("edit.done", path, seq=seq + 1, tool={"name": "Write", "kind": "modify"}, done={"outcome": "ok"})
    return [intent, done]


async def test_the_holder_hears_of_one_replays_edits_inside_one_claim_in_one_inbox_notice() -> None:
    world = World(CoordinationPolicy())
    ana = await world.session_of("ana")
    assert ana.session_id is not None
    world.clock.advance(minutes=1)
    ben = await world.session_of("ben")
    held = await world.coordination.claims.request(
        ben, ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("src/**",))
    )
    buffered = [*offline_edit("src/a.py", 9), *offline_edit("src/b.py", 11), *offline_edit("src/a.py", 13)]

    await world.hooks.replay(device_principal("ana"), replay_batch(ana.session_id, *buffered))

    summary = "baton: a session edited src/a.py and src/b.py inside your claim while it was offline"
    assert world.inbox.told == [(member("ben"), held.claim.id, PROJECT, summary)]  # not one per edit (OQ-121)


async def test_a_replay_of_five_files_inside_one_claim_journals_each_and_tells_its_holder_once() -> None:
    """AC-390, AC-399: five files edited in this order inside the holder's claim, replayed in one call: one
    ``conflict.after_outage`` entry per file, one inbox notice that names the first three and counts the rest, and the
    holder keeps the claim."""
    world = World(CoordinationPolicy())
    ana = await world.session_of("ana")
    assert ana.session_id is not None
    world.clock.advance(minutes=5)
    bens = await world.session_of("ben")
    held = await world.coordination.claims.request(
        bens, ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("interviews/**",))
    )
    files = ["interviews/de-01.md", "interviews/de-02.md", "interviews/fr-01.md", "interviews/it-01.md"]
    files.append("interviews/es-01.md")
    buffered = [edit for seq, path in enumerate(files) for edit in offline_edit(path, 9 + 2 * seq)]

    await world.hooks.replay(device_principal("ana"), replay_batch(ana.session_id, *buffered))

    entries = world.entries("conflict.after_outage")
    assert sorted(str(entry.payload["path"]) for entry in entries) == sorted(files)  # type: ignore[attr-defined]
    summary = (
        "baton: a session edited interviews/de-01.md, interviews/de-02.md, interviews/fr-01.md and 2 more inside your "
        "claim while it was offline"
    )
    assert world.inbox.told == [(member("ben"), held.claim.id, PROJECT, summary)]
    assert world.claims_store.rows[held.claim.id].state.value == "granted"  # Ben still holds it


async def test_a_replay_in_three_calls_tells_the_holder_once_per_call_naming_that_calls_files() -> None:
    """AC-406 (D354): the CLI sends at most 500 events a call; each call that carries edits inside the holder's claim
    is one notice naming that call's files, the first three then how many more, and one entry per file."""
    world = World(CoordinationPolicy())
    ana = await world.session_of("ana")
    assert ana.session_id is not None
    world.clock.advance(minutes=5)
    bens = await world.session_of("ben")
    held = await world.coordination.claims.request(
        bens, ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("interviews/**",))
    )
    calls = [
        [f"interviews/de-0{n}.md" for n in range(1, 6)],
        [f"interviews/fr-0{n}.md" for n in range(1, 5)],
        ["interviews/it-01.md"],
    ]
    seq = 9
    for paths in calls:
        world.clock.advance(minutes=1)
        buffered = []
        for path in paths:
            buffered += offline_edit(path, seq)
            seq += 2
        await world.hooks.replay(device_principal("ana"), replay_batch(ana.session_id, *buffered))

    tail = " inside your claim while it was offline"
    assert world.inbox.told == [
        (member("ben"), held.claim.id, PROJECT, "baton: a session edited " + listed + tail)
        for listed in (
            "interviews/de-01.md, interviews/de-02.md, interviews/de-03.md and 2 more",
            "interviews/fr-01.md, interviews/fr-02.md, interviews/fr-03.md and 1 more",
            "interviews/it-01.md",
        )
    ]
    assert len(world.entries("conflict.after_outage")) == 10
    assert world.claims_store.rows[held.claim.id].state.value == "granted"


async def test_the_outage_starts_at_the_last_event_before_the_buffered_ones_whatever_reached_baton_since() -> None:
    """AC-390: A replay reports every claim granted during the outage, and one granted just before it."""
    world = World(CoordinationPolicy())
    ana = await world.session_of("ana")
    ben = await world.session_of("ben")
    assert ana.session_id is not None
    world.clock.advance(minutes=1)
    await world.coordination.claims.request(  # granted before Ana's last contact: she could know of it
        ben, ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("docs/**",))
    )
    world.clock.advance(minutes=1)
    await world.hooks.handle(ana, ana.session_id, event("turn.start", seq=7))  # Ana's last contact
    world.clock.advance(minutes=1)
    meanwhile = await world.coordination.claims.request(
        ben, ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("src/**",))
    )
    world.clock.advance(minutes=1)
    await world.hooks.handle(ana, ana.session_id, event("turn.start", seq=12))  # the call whose probe ended it
    buffered = [*offline_edit("docs/guide.md", 8), *offline_edit("src/a.py", 10)]

    result = (await world.hooks.replay(device_principal("ana"), replay_batch(ana.session_id, *buffered))).wire()

    assert result["conflicts_after_outage"] == [{"path": "src/a.py", "claims": [encode("clm", meanwhile.claim.id)]}]


async def test_a_replay_split_over_three_calls_counts_the_outage_from_the_last_live_event_in_each_call() -> None:
    """The CLI sends at most 500 events per call: the events an earlier call of the same replay brought are not a
    contact, so the last call still finds the claim granted during the outage (D367)."""
    world = World(CoordinationPolicy())
    ana = await world.session_of("ana")
    ben = await world.session_of("ben")
    assert ana.session_id is not None
    await world.hooks.handle(ana, ana.session_id, event("turn.start", seq=7))  # Ana's last contact
    last_contact = world.clock.current
    world.clock.advance(minutes=1)
    meanwhile = await world.coordination.claims.request(
        ben, ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("src/**",))
    )
    calls = [offline_edit("docs/a.md", 8), offline_edit("docs/b.md", 10), offline_edit("src/a.py", 12)]

    results: list[dict[str, object]] = []
    for buffered in calls:
        world.clock.advance(minutes=1)
        replayed = await world.hooks.replay(device_principal("ana"), replay_batch(ana.session_id, *buffered))
        results.append(replayed.wire())

    assert [result["conflicts_after_outage"] for result in results] == [
        [],
        [],
        [{"path": "src/a.py", "claims": [encode("clm", meanwhile.claim.id)]}],
    ]
    (conflict,) = world.entries("conflict.after_outage")
    assert conflict.payload["outage_from"] == format_time(last_contact)  # type: ignore[attr-defined]


async def test_the_holders_session_hears_once_per_claim_however_many_replayed_paths_fall_inside_it() -> None:
    world = World(CoordinationPolicy())
    ana = await world.session_of("ana")
    assert ana.session_id is not None
    world.clock.advance(minutes=1)
    ben = await world.session_of("ben")
    assert ben.session_id is not None
    held = await world.coordination.claims.request(
        ben, ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("src/**",))
    )
    buffered = [*offline_edit("src/a.py", 9), *offline_edit("src/b.py", 11), *offline_edit("src/c.py", 13)]

    await world.hooks.replay(device_principal("ana"), replay_batch(ana.session_id, *buffered))

    notices = await world.sessions.take_notices(ORG, ben.session_id)
    assert [(n.kind, n.ref) for n in notices] == [("conflict_after_outage", encode("clm", held.claim.id))]
    assert len(world.entries("conflict.after_outage")) == 3, "the journal still names each path"


async def test_a_replay_in_three_calls_tells_the_holder_once_per_call_naming_the_files_that_call_carried() -> None:
    """AC-406: Ben holds interviews/** while Ana's laptop is offline; the CLI replays in three calls, each with edits
    under it, and Ben's inbox gets one notice per call, naming that call's files, the first three then "and N more"."""
    world = World(CoordinationPolicy())
    ana = await world.session_of("ana")
    assert ana.session_id is not None
    world.clock.advance(minutes=1)
    bens = await world.session_of("ben")
    held = await world.coordination.claims.request(
        bens, ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("interviews/**",))
    )
    calls = [
        [*offline_edit("interviews/fr-01.md", 9), *offline_edit("interviews/fr-02.md", 11)],
        [event for n in range(1, 6) for event in offline_edit(f"interviews/de-0{n}.md", 13 + 2 * n)],
        [*offline_edit("interviews/it-01.md", 31)],
    ]

    for buffered in calls:
        await world.hooks.replay(device_principal("ana"), replay_batch(ana.session_id, *buffered))

    told = [(claim, summary) for _, claim, _, summary in world.inbox.told]
    assert [claim for claim, _ in told] == [held.claim.id] * 3
    assert "interviews/fr-01.md" in told[0][1]
    assert "interviews/de-01.md" not in told[0][1]
    assert "and 2 more" in told[1][1]
    assert "interviews/it-01.md" in told[2][1]
    assert world.claims_store.rows[held.claim.id].state is ClaimState.GRANTED, "he still holds it"


async def test_the_holders_session_hears_once_for_each_of_its_claims_the_replay_edited_inside() -> None:
    world = World(CoordinationPolicy())
    ana = await world.session_of("ana")
    assert ana.session_id is not None
    world.clock.advance(minutes=1)
    ben = await world.session_of("ben")
    assert ben.session_id is not None
    code = await world.coordination.claims.request(
        ben, ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("src/**",))
    )
    guide = await world.coordination.claims.request(
        ben, ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("docs/**",))
    )
    buffered = [*offline_edit("src/a.py", 9), *offline_edit("docs/guide.md", 11)]

    await world.hooks.replay(device_principal("ana"), replay_batch(ana.session_id, *buffered))

    notices = await world.sessions.take_notices(ORG, ben.session_id)
    assert sorted((n.kind, n.ref) for n in notices) == sorted(
        [
            ("conflict_after_outage", encode("clm", code.claim.id)),
            ("conflict_after_outage", encode("clm", guide.claim.id)),
        ]
    ), "one notice per claim, not one per session"


async def test_the_outage_starts_before_the_lowest_buffered_sequence_of_the_call() -> None:
    """The buffered events of one call need not be the newest: one may come after a live event (seq 13 after 12).
    The outage starts at the last live event before the lowest buffered one (seq 7), so the claim granted after seq 7
    is one Ana could not know of when she made the seq 8 edit."""
    world = World(CoordinationPolicy())
    ana = await world.session_of("ana")
    ben = await world.session_of("ben")
    assert ana.session_id is not None
    await world.hooks.handle(ana, ana.session_id, event("turn.start", seq=7))
    world.clock.advance(minutes=1)
    meanwhile = await world.coordination.claims.request(
        ben, ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("src/**",))
    )
    world.clock.advance(minutes=1)
    await world.hooks.handle(ana, ana.session_id, event("turn.start", seq=12))
    buffered = [*offline_edit("src/a.py", 8), *offline_edit("docs/b.md", 13)]

    result = (await world.hooks.replay(device_principal("ana"), replay_batch(ana.session_id, *buffered))).wire()

    assert result["conflicts_after_outage"] == [{"path": "src/a.py", "claims": [encode("clm", meanwhile.claim.id)]}]


async def test_a_replay_of_many_long_paths_names_three_shortened_and_counts_the_rest_within_the_inbox_limit() -> None:
    """The inbox keeps 300 characters of a summary: each named path is shortened so the count of the others and the
    end of the sentence always fit, as the handoff notices do."""
    world = World(CoordinationPolicy())
    ana = await world.session_of("ana")
    assert ana.session_id is not None
    world.clock.advance(minutes=1)
    ben = await world.session_of("ben")
    held = await world.coordination.claims.request(
        ben, ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("src/**",))
    )
    deep = "src/" + "/".join(["quarterly-revenue-analysis"] * 6)
    buffered = [edit for n in range(5) for edit in offline_edit(f"{deep}/part-{n}.md", 9 + 2 * n)]

    await world.hooks.replay(device_principal("ana"), replay_batch(ana.session_id, *buffered))

    ((who, claim_id, project, summary),) = world.inbox.told
    assert (who, claim_id, project) == (member("ben"), held.claim.id, PROJECT)
    assert len(summary) <= 300
    assert summary.startswith("baton: a session edited src/quarterly")
    assert summary.endswith(" and 2 more inside your claim while it was offline")
    assert summary.count("src/") == 3, "three paths named"


async def test_a_conflict_after_the_outage_names_its_path_so_the_journal_finds_it_by_path() -> None:
    """AC-390 (in part: notices, outage start): A replay journals the conflict after the outage."""
    world = World(CoordinationPolicy())
    ana = await world.session_of("ana")
    assert ana.session_id is not None
    world.clock.advance(minutes=1)
    ben = await world.session_of("ben")
    await world.coordination.claims.request(
        ben, ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("src/**",))
    )

    await world.hooks.replay(device_principal("ana"), replay_batch(ana.session_id, *offline_edit("src/API/A.py", 9)))

    (conflict,) = world.entries("conflict.after_outage")
    assert [(p.source_id, p.path, p.path_key, p.role) for p in conflict.paths] == [  # type: ignore[attr-defined]
        (SOURCE, "src/API/A.py", "src/api/a.py", "edited")
    ]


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


OFFLINE_HOST = {"kind": "claude-code", "detected_by": "payload", "event_name": "PreToolUse", "session_id": "offline"}


def born_offline_start(at: dt.datetime, *, remote: str = "github.com/acme/payments") -> dict[str, object]:
    """The buffered start of a host session that began while baton was unreachable, at ``at`` on the device."""
    return event(
        "session.start",
        seq=1,
        host={**OFFLINE_HOST, "event_name": "SessionStart"},
        repo={"remote": remote, "branch": "main"},
        client={"seq": 1, "idempotency_key": "k:1", "time": format_time(at)},
    )


def offline_session_edit(path: str, seq: int, at: dt.datetime) -> list[dict[str, object]]:
    """``offline_edit`` in the session born offline, made at ``at`` on the device."""
    tool = {"name": "Write", "kind": "modify"}

    def client(number: int) -> dict[str, object]:
        return {"seq": number, "idempotency_key": f"k:{number}", "time": format_time(at)}

    intent = event("edit.intent", path, seq=seq, tool=tool, host=OFFLINE_HOST, client=client(seq))
    done = event("edit.done", path, tool=tool, done={"outcome": "ok"}, host=OFFLINE_HOST, client=client(seq + 1))
    return [intent, done]


def offline_batch(
    events: Sequence[dict[str, object]],
    *,
    start: dict[str, object] | None = None,
    server_session: str | None = None,
    install: str = INSTALL,
) -> dict[str, object]:
    """A replay call of the session born offline as the CLI builds it: its buffered records keep the server session
    they had, none for a session that never reached baton, and only the first call holds the start."""
    entry = {"local_key": "offline", "server_session": server_session, "start": start, "events": list(events)}
    return {"install_id_hash": install, "sessions": [entry]}


@pytest.mark.parametrize("names_the_session", [False, True], ids=["as-the-cli-sends-it", "naming-the-session"])
async def test_every_call_of_a_split_replay_of_a_session_born_offline_counts_the_outage_from_its_buffered_start(
    names_the_session: bool,
) -> None:
    """A session that started while baton was unreachable has no live event before its replay, and the calls after
    the first bring no start: they count the outage from the start the first call kept (D456, AC-426)."""
    world = World(CoordinationPolicy())
    await world.session_of("ana")
    ben = await world.session_of("ben")
    born = world.clock.advance(minutes=2)  # a session starts on Ana's laptop, offline
    world.clock.advance(minutes=1)
    meanwhile = await world.coordination.claims.request(
        ben, ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("src/**",))
    )
    edited = world.clock.advance(minutes=2)
    world.clock.advance(minutes=6)  # baton answers again
    first = offline_batch(offline_session_edit("docs/a.md", 2, edited), start=born_offline_start(born))
    created = (await world.hooks.replay(device_principal("ana"), first)).wire()["sessions"]
    world.clock.advance(minutes=1)
    named = created[0]["session"] if names_the_session else None

    second = (
        await world.hooks.replay(
            device_principal("ana"), offline_batch(offline_session_edit("src/a.py", 4, edited), server_session=named)
        )
    ).wire()

    assert second["sessions"] == created
    assert second["conflicts_after_outage"] == [{"path": "src/a.py", "claims": [encode("clm", meanwhile.claim.id)]}]
    (conflict,) = world.entries("conflict.after_outage")
    assert conflict.payload["outage_from"] == format_time(born)  # type: ignore[attr-defined]


async def test_a_later_call_of_a_split_replay_finds_its_session_without_renewing_or_resuming_it() -> None:
    """A replay never extends a session's lease (P15): the calls after the first bring no start and no server
    session, and they find the session the first call created as it is, with no ``session.resumed``."""
    world = World(CoordinationPolicy())
    await world.session_of("ana")
    born = world.clock.advance(minutes=2)  # a session starts on Ana's laptop, offline
    edited = world.clock.advance(minutes=2)
    world.clock.advance(minutes=6)  # baton answers again
    first = offline_batch(offline_session_edit("docs/a.md", 2, edited), start=born_offline_start(born))
    created = (await world.hooks.replay(device_principal("ana"), first)).wire()["sessions"]
    session = world.state.sessions[decode(created[0]["session"], "ses")]
    lease_end = session.lease_end
    world.clock.advance(minutes=4)

    second = (
        await world.hooks.replay(device_principal("ana"), offline_batch(offline_session_edit("src/a.py", 4, edited)))
    ).wire()

    assert second["sessions"] == created
    assert world.state.sessions[session.id].lease_end == lease_end
    assert world.entries("session.resumed") == []


@pytest.mark.parametrize(
    "written",
    [
        lambda at: at.strftime("%Y-%m-%dT%H:%M:%SZ"),
        lambda at: at.strftime("%Y-%m-%dT%H:%M:%S.") + f"{at.microsecond // 1000:03d}Z",
        lambda at: at.astimezone(dt.timezone(dt.timedelta(hours=1))).isoformat(),
        lambda at: at.strftime("%Y-%m-%dt%H:%M:%Sz"),
        lambda at: at.strftime("%Y-%m-%dT%H:%M:%S.") + f"{at.microsecond:06d}0000Z",
    ],
    ids=["whole-seconds", "milliseconds", "with-an-offset", "lower-case-t-and-z", "ten-fraction-digits"],
)
async def test_a_session_born_offline_counts_its_outage_from_a_start_time_written_as_rfc_3339_allows(
    written: Callable[[dt.datetime], str],
) -> None:
    """``client.time`` is an RFC 3339 date-time (contracts/openapi.yaml ``HookEvent``), not only baton's canonical
    six-digit form: a buffered start that writes its time another way is still the session's outage start, so a
    claim granted after it is found in the replay's one call (R8.12, D643)."""
    world = World(CoordinationPolicy())
    await world.session_of("ana")
    ben = await world.session_of("ben")
    born = world.clock.advance(minutes=2)  # a session starts on Ana's laptop, offline
    world.clock.advance(minutes=1)
    meanwhile = await world.coordination.claims.request(
        ben, ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("src/**",))
    )
    edited = world.clock.advance(minutes=2)
    world.clock.advance(minutes=6)  # baton answers again
    start = born_offline_start(born)
    start["client"] = {**cast(dict[str, object], start["client"]), "time": written(born)}

    result = (
        await world.hooks.replay(
            device_principal("ana"), offline_batch(offline_session_edit("src/a.py", 2, edited), start=start)
        )
    ).wire()

    assert result["conflicts_after_outage"] == [{"path": "src/a.py", "claims": [encode("clm", meanwhile.claim.id)]}]
    (conflict,) = world.entries("conflict.after_outage")
    assert conflict.payload["outage_from"] == format_time(born)  # type: ignore[attr-defined]


NO_MOMENT = pytest.mark.parametrize(
    "written",
    [
        lambda at: at.strftime("%Y-%m-%dT%H:%M:%S"),
        lambda _: "9999-12-31T23:59:59-23:59",
        lambda _: "0001-01-01T00:00:00+00:01",
    ],
    ids=["without-an-offset", "past-the-last-moment", "before-year-one"],
)


@NO_MOMENT
async def test_a_buffered_start_time_that_names_no_moment_is_no_outage_start(
    written: Callable[[dt.datetime], str],
) -> None:
    """A laptop's local time is not read as UTC, and a time whose moment in UTC falls outside the years 1 to 9999 is
    no time either: the outage then counts from the session's start on baton, and a claim granted before that is
    not reported."""
    world = World(CoordinationPolicy())
    await world.session_of("ana")
    ben = await world.session_of("ben")
    born = world.clock.advance(minutes=2)
    world.clock.advance(minutes=1)
    await world.coordination.claims.request(
        ben, ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("src/**",))
    )
    edited = world.clock.advance(minutes=2)
    world.clock.advance(minutes=6)
    start = born_offline_start(born)
    start["client"] = {**cast(dict[str, object], start["client"]), "time": written(born)}

    result = (
        await world.hooks.replay(
            device_principal("ana"), offline_batch(offline_session_edit("src/a.py", 2, edited), start=start)
        )
    ).wire()

    assert result["conflicts_after_outage"] == []
    assert world.entries("conflict.after_outage") == []


@pytest.mark.parametrize("sent", ["9999-12-31T23:59:59-23:59", "0001-01-01T00:00:00+00:01"])
def test_a_client_time_whose_moment_in_utc_falls_outside_the_calendar_is_no_time(sent: str) -> None:
    assert client_time(sent) is None


async def test_a_session_born_offline_counts_a_later_outage_from_its_last_live_event() -> None:
    """The kept outage start is only the fallback of a session with no live event: once the session born offline
    reaches baton live, its next outage counts from that contact, and a claim granted before it is not reported."""
    world = World(CoordinationPolicy())
    await world.session_of("ana")
    ben = await world.session_of("ben")
    born = world.clock.advance(minutes=2)
    world.clock.advance(minutes=1)
    await world.coordination.claims.request(  # granted during the first outage, before Ana's live contact
        ben, ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("src/**",))
    )
    world.clock.advance(minutes=8)
    first = offline_batch(offline_session_edit("docs/a.md", 2, born), start=born_offline_start(born))
    (created,) = (await world.hooks.replay(device_principal("ana"), first)).wire()["sessions"]
    session_id = decode(created["session"], "ses")
    world.clock.advance(minutes=1)
    live = session_principal(device_principal("ana"), session_id)
    await world.hooks.handle(live, session_id, event("turn.start", seq=6, host=OFFLINE_HOST))  # the last contact
    last_contact = world.clock.current
    world.clock.advance(minutes=1)
    meanwhile = await world.coordination.claims.request(
        ben, ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("docs/**",))
    )
    edited = world.clock.advance(minutes=1)
    world.clock.advance(minutes=5)
    buffered = [*offline_session_edit("src/b.py", 7, edited), *offline_session_edit("docs/b.md", 9, edited)]

    result = (
        await world.hooks.replay(device_principal("ana"), offline_batch(buffered, server_session=created["session"]))
    ).wire()

    assert result["conflicts_after_outage"] == [{"path": "docs/b.md", "claims": [encode("clm", meanwhile.claim.id)]}]
    (conflict,) = world.entries("conflict.after_outage")
    assert conflict.payload["outage_from"] == format_time(last_contact)  # type: ignore[attr-defined]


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


def offline_prompts(*seqs: int, at: dt.datetime) -> list[dict[str, object]]:
    """Prompts of the session born offline, buffered at ``at``."""
    return [
        {
            **event("turn.start", seq=seq, host=OFFLINE_HOST),
            "client": {"seq": seq, "idempotency_key": f"k:{seq}", "time": format_time(at)},
        }
        for seq in seqs
    ]


async def test_a_replay_counts_its_start_and_new_events_to_the_devices_day_but_not_its_duplicates() -> None:
    """Ana's laptop replays a session born offline, its start and two prompts, then the same two prompts again, as
    a retry after a lost answer would: the device's day counts the start and the two prompts once."""
    world = World(CoordinationPolicy())
    await world.session_of("ana")
    laptop = device_principal("ana")
    born = world.clock.current
    world.clock.advance(minutes=30)
    first = (
        await world.hooks.replay(laptop, offline_batch(offline_prompts(2, 3, at=born), start=born_offline_start(born)))
    ).wire()
    named = first["sessions"][0]["session"]

    await world.hooks.replay(laptop, offline_batch(offline_prompts(2, 3, at=born), server_session=named))

    assert laptop.device_id is not None
    assert await world.replay_days.today(ORG, laptop.device_id) == 3


async def test_a_device_at_its_days_replay_limit_is_refused_before_its_replay_writes_anything() -> None:
    """Ana's laptop has replayed 10,000 events today. Its next replay, a session born offline, is refused with the
    seconds until midnight UTC, before it starts the session or records an event."""
    world = World(CoordinationPolicy())
    await world.session_of("ana")
    laptop = device_principal("ana")
    assert laptop.device_id is not None
    await world.replay_days.add(ORG, laptop.device_id, 10_000)
    born = world.clock.current - dt.timedelta(hours=1)
    midnight = dt.datetime.combine(world.clock.current.date() + dt.timedelta(days=1), dt.time(), dt.UTC)

    with pytest.raises(RateLimited) as refused:
        await world.hooks.replay(laptop, offline_batch(offline_prompts(2, at=born), start=born_offline_start(born)))

    assert refused.value.retry_after_seconds == int((midnight - world.clock.current).total_seconds())
    assert [session for session in world.state.sessions.values() if session.host_session_id == "offline"] == []
    assert await world.replay_days.today(ORG, laptop.device_id) == 10_000
