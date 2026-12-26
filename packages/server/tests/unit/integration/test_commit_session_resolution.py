"""AC-46 (R13.4): a commit whose session the host does not name, made while two or more of the member's sessions are
live in that checkout, is recorded with no session, resolution "ambiguous" and the live sessions as candidates; every
commit the post-commit hook records says how its session was resolved (contracts/hooks.md "Git hooks")."""

import dataclasses
import uuid
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.coordination.application.claims import ClaimSpec
from baton_server.coordination.application.ports import PathProject
from baton_server.coordination.domain.claims import Mode, ResourceKind
from baton_server.coordination.domain.policy import CoordinationPolicy, Enforcement
from baton_server.execution.application.sessions import SessionService, SessionStartRequest
from baton_server.execution.domain.sessions import EndReason
from packages.server.tests.unit.coordination.builders import PROJECT, SOURCE
from packages.server.tests.unit.execution.fakes import Projects
from packages.server.tests.unit.integration.test_hook_service import World, commit_done, device_principal

DOCS = uuid.uuid5(uuid.NAMESPACE_URL, "source:ledger-docs")
HANDBOOK = uuid.uuid5(uuid.NAMESPACE_URL, "project:handbook")


async def start(world: World, host_kind: str, host_session_id: str) -> uuid.UUID:
    """Another live session of Ana's on her laptop, in the payments repository on main, one second after the last."""
    world.clock.advance(seconds=1)
    started = await world.sessions.start(
        device_principal("ana"),
        SessionStartRequest(
            host_kind=host_kind, host_session_id=host_session_id, remote="github.com/acme/payments", branch="main"
        ),
    )
    return started.session.id


async def test_an_unnamed_commit_with_two_live_sessions_is_recorded_as_ambiguous_with_both_candidates() -> None:
    world = World(CoordinationPolicy())
    claude = (await world.session_of("ana")).session_id
    codex = await start(world, "codex", "ana-codex")

    await world.hooks.git_event(device_principal("ana"), commit_done(None))

    assert world.records.commits == [("e" * 40, None, None)]
    assert world.records.resolutions == [("ambiguous", (claude, codex))]


async def test_the_candidates_are_the_twenty_sessions_started_last_oldest_first() -> None:
    world = World(CoordinationPolicy())
    await world.session_of("ana")
    started = [await start(world, "codex", f"ana-codex-{n}") for n in range(20)]

    await world.hooks.git_event(device_principal("ana"), commit_done(None))

    assert world.records.resolutions == [("ambiguous", tuple(started))]


async def test_an_unnamed_commit_with_one_live_session_is_that_sessions_only_live_commit() -> None:
    world = World(CoordinationPolicy())
    claude = (await world.session_of("ana")).session_id

    await world.hooks.git_event(device_principal("ana"), commit_done(None))

    assert world.records.commits == [("e" * 40, claude, None)]
    assert world.records.resolutions == [("only_live", ())]


async def test_a_commit_whose_host_names_one_of_two_live_sessions_is_that_sessions_named_commit() -> None:
    world = World(CoordinationPolicy())
    await world.session_of("ana")
    codex = await start(world, "codex", "ana-codex")

    await world.hooks.git_event(device_principal("ana"), commit_done(encode("ses", codex)))

    assert world.records.commits == [("e" * 40, codex, None)]
    assert world.records.resolutions == [("named", ())]


async def test_a_session_of_the_member_on_another_repository_is_no_candidate() -> None:
    """Ana's second session works in another repository of the project: the commit is her payments session's."""
    world = World(CoordinationPolicy())
    claude = (await world.session_of("ana")).session_id
    elsewhere = await start(world, "codex", "ana-codex")
    world.state.sessions[elsewhere].source_id = uuid.uuid5(uuid.NAMESPACE_URL, "source:ledger-docs")

    await world.hooks.git_event(device_principal("ana"), commit_done(None))

    assert world.records.commits == [("e" * 40, claude, None)]
    assert world.records.resolutions == [("only_live", ())]


async def test_a_session_of_another_member_on_the_same_checkout_is_no_candidate() -> None:
    world = World(CoordinationPolicy())
    claude = (await world.session_of("ana")).session_id
    await world.session_of("ben")

    await world.hooks.git_event(device_principal("ana"), commit_done(None))

    assert world.records.commits == [("e" * 40, claude, None)]
    assert world.records.resolutions == [("only_live", ())]


async def test_a_session_of_the_member_on_another_device_is_no_candidate() -> None:
    """AB-98: Ana's session on her desktop works in payments on main too, but her commit comes from her laptop, so only
    the laptop's two sessions are its candidates."""
    world = World(CoordinationPolicy())
    claude = (await world.session_of("ana")).session_id
    codex = await start(world, "codex", "ana-codex")
    world.clock.advance(seconds=1)
    desktop = dataclasses.replace(device_principal("ana"), device_id=uuid.uuid5(uuid.NAMESPACE_URL, "device:ana-desk"))
    await world.sessions.start(
        desktop,
        SessionStartRequest(
            host_kind="claude-code", host_session_id="ana-desk", remote="github.com/acme/payments", branch="main"
        ),
    )

    await world.hooks.git_event(device_principal("ana"), commit_done(None))

    assert world.records.commits == [("e" * 40, None, None)]
    assert world.records.resolutions == [("ambiguous", (claude, codex))]


async def test_a_commit_with_no_live_session_is_recorded_with_resolution_none() -> None:
    world = World(CoordinationPolicy())
    ana = await world.session_of("ana")
    assert ana.session_id is not None
    await world.sessions.end(device_principal("ana"), ana.session_id, reason=EndReason.CLI)

    await world.hooks.git_event(device_principal("ana"), commit_done(None))

    assert world.records.commits == [("e" * 40, None, None)]
    assert world.records.resolutions == [("none", ())]


async def elsewhere_of(world: World) -> uuid.UUID:
    """A live session of Ana's on her laptop in another repository, of another project."""
    elsewhere = await start(world, "codex", "ana-codex")
    world.state.sessions[elsewhere].source_id = DOCS
    world.state.sessions[elsewhere].project_id = HANDBOOK
    return elsewhere


def where_recorded(world: World) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """The project and source of each commit the hooks record, in order."""
    found: list[tuple[uuid.UUID, uuid.UUID]] = []
    record = world.records.record_commit

    async def recorded(principal: Any, **fields: Any) -> None:
        found.append((fields["project_id"], fields["source_id"]))
        await record(principal, **fields)

    world.records.record_commit = recorded
    return found


async def test_a_hint_naming_the_members_session_in_another_repository_does_not_move_the_commit() -> None:
    """C-AI-13, AB-99: the commit belongs to its own source. The hint naming Ana's session in the docs repository is
    ignored, and the commit is her payments session's, recorded in payments' project and source."""
    world = World(CoordinationPolicy())
    claude = (await world.session_of("ana")).session_id
    elsewhere = await elsewhere_of(world)
    found = where_recorded(world)

    await world.hooks.git_event(device_principal("ana"), commit_done(encode("ses", elsewhere)))

    assert world.records.commits == [("e" * 40, claude, None)]
    assert world.records.resolutions == [("only_live", ())]
    assert found == [(PROJECT, SOURCE)]


async def test_a_hint_naming_a_session_in_another_repository_does_not_pass_another_members_claim() -> None:
    """In enforce, Ben holds docs/** exclusively in payments; Ana's commit there is denied whichever session of hers
    the hint names."""
    world = World(CoordinationPolicy(enforcement=Enforcement.ENFORCE))
    ben = await world.session_of("ben")
    await world.coordination.claims.request(
        ben, ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("docs/**",), mode=Mode.EXCLUSIVE)
    )
    elsewhere = await elsewhere_of(world)
    commit = {
        "v": 1,
        "event": "commit.intent",
        "repo": {"remote": "github.com/acme/payments", "branch": "main"},
        "session_hint": {"session": encode("ses", elsewhere)},
        "paths": [{"path": "docs/a.md", "op": "modify"}],
        "batch": {"index": 0, "count": 1},
        "client": {"idempotency_key": "git:9:0"},
    }

    wire = (await world.hooks.git_event(device_principal("ana"), commit)).wire()

    assert wire["decision"] == "deny"
    assert "is held by Ben" in wire["text"]


async def test_a_commit_in_a_repository_baton_does_not_coordinate_records_nothing_whatever_the_hint() -> None:
    """Ana's diary is bound to no project: her commit there records and journals nothing, even when the hint names her
    live payments session."""
    world = World(CoordinationPolicy())
    claude = (await world.session_of("ana")).session_id
    assert claude is not None
    projects = world.sessions._projects
    assert isinstance(projects, Projects)
    projects.project = None
    before = world.types()
    diary = commit_done(encode("ses", claude))
    diary["repo"] = {"remote": "github.com/ana/diary", "branch": "main"}
    diary["paths"] = [{"path": "2026/12-notes.md", "op": "add"}]

    wire = (await world.hooks.git_event(device_principal("ana"), diary)).wire()

    assert wire["coordinated"] is False
    assert world.records.commits == []
    assert world.types() == before


WEB = uuid.uuid5(uuid.NAMESPACE_URL, "project:web")


def monorepo(world: World) -> None:
    """Payments' repository becomes a monorepo (R2.3): payments binds ``services/pay``, web binds ``web``, nothing
    binds it whole. The sessions already started keep the project and source their start resolved."""
    projects = world.sessions._projects
    assert isinstance(projects, Projects)
    projects.prefixes = {"services/pay": PROJECT, "web": WEB}
    projects.also_visible.add(WEB)


def results_of(world: World) -> list[tuple[uuid.UUID, uuid.UUID | None, int, list[str]]]:
    """Each commit result the hooks record, in order: its project, its session, ``paths_changed`` and the paths it
    names."""
    found: list[tuple[uuid.UUID, uuid.UUID | None, int, list[str]]] = []
    record = world.records.record_commit

    async def recorded(principal: Any, **fields: Any) -> None:
        session = fields["session"]
        names = [mention.path for mention in fields["committed"]]
        found.append((fields["project_id"], session.id if session else None, fields["paths_changed"], names))
        await record(principal, **fields)

    world.records.record_commit = recorded
    return found


def monorepo_commit(hint: str | None, *paths: str) -> dict[str, object]:
    done = commit_done(hint)
    done["paths"] = [{"path": path, "op": "modify"} for path in paths]
    return done


async def test_a_commit_in_a_prefix_bound_repository_with_its_own_sessions_hint_is_checked_there() -> None:
    """In enforce, Ben holds services/pay/** exclusively. Ana's commit from her session in the monorepo, the hint
    naming that session, is denied: the remote finds the source though nothing binds it whole."""
    world = World(CoordinationPolicy(enforcement=Enforcement.ENFORCE))
    ben = await world.session_of("ben")
    await world.coordination.claims.request(
        ben, ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("services/pay/**",), mode=Mode.EXCLUSIVE)
    )
    ana = (await world.session_of("ana")).session_id
    assert ana is not None
    monorepo(world)
    commit = monorepo_commit(encode("ses", ana), "services/pay/a.py")
    commit["event"] = "commit.intent"

    wire = (await world.hooks.git_event(device_principal("ana"), commit)).wire()

    assert wire["coordinated"] is True
    assert wire["decision"] == "deny"
    assert "is held by Ben" in wire["text"]


async def test_a_named_commit_in_a_prefix_bound_repository_is_recorded_in_the_sessions_project() -> None:
    """The result is the session's, in its project, and names the paths a binding covers; README.md at the root lies
    outside every prefix."""
    world = World(CoordinationPolicy())
    ana = (await world.session_of("ana")).session_id
    assert ana is not None
    monorepo(world)
    found = results_of(world)

    commit = monorepo_commit(encode("ses", ana), "services/pay/a.py", "web/b.ts", "README.md")
    wire = (await world.hooks.git_event(device_principal("ana"), commit)).wire()

    assert wire["coordinated"] is True
    assert found == [(PROJECT, ana, 3, ["services/pay/a.py", "web/b.ts"])]
    assert world.records.resolutions == [("named", ())]


async def test_an_unattributed_commit_in_a_prefix_bound_repository_is_recorded_once_per_covering_project() -> None:
    """With no live session, each project whose prefix covers some of the commit's paths gets its own result naming
    only its paths; README.md, which no prefix covers, is recorded in none."""
    world = World(CoordinationPolicy())
    ana = await world.session_of("ana")
    assert ana.session_id is not None
    await world.sessions.end(device_principal("ana"), ana.session_id, reason=EndReason.CLI)
    monorepo(world)
    found = results_of(world)

    commit = monorepo_commit(None, "web/b.ts", "services/pay/a.py", "README.md", "web/c.ts")
    wire = (await world.hooks.git_event(device_principal("ana"), commit)).wire()

    assert wire["coordinated"] is True
    assert found == [(WEB, None, 2, ["web/b.ts", "web/c.ts"]), (PROJECT, None, 1, ["services/pay/a.py"])]
    assert world.records.resolutions == [("none", ()), ("none", ())]


async def test_an_unattributed_commit_no_prefix_covers_records_nothing() -> None:
    world = World(CoordinationPolicy())
    ana = await world.session_of("ana")
    assert ana.session_id is not None
    await world.sessions.end(device_principal("ana"), ana.session_id, reason=EndReason.CLI)
    monorepo(world)

    wire = (await world.hooks.git_event(device_principal("ana"), monorepo_commit(None, "README.md"))).wire()

    assert wire["coordinated"] is True
    assert world.records.commits == []


async def test_an_ignored_hint_never_answers_its_sessions_claims_as_lost() -> None:
    """The hint names Ana's session in the docs repository and the CLI sent that session's token: the commit is her
    payments session's, so the token is dropped unread and no claim of the docs session comes back as released."""
    world = World(CoordinationPolicy())
    await world.session_of("ana")
    elsewhere = await elsewhere_of(world)
    acting = SessionService.acting_in(device_principal("ana"), world.state.sessions[elsewhere])
    held = await world.coordination.claims.request(
        acting, ClaimSpec(kind=ResourceKind.PATH, source_id=DOCS, patterns=("docs/**",), mode=Mode.EXCLUSIVE)
    )
    commit = monorepo_commit(encode("ses", elsewhere), "docs/a.md")
    commit["event"] = "commit.intent"
    commit["held_tokens"] = [{"claim": encode("clm", held.claim.id), "fencing_token": held.claim.fencing_token}]

    wire = (await world.hooks.git_event(device_principal("ana"), commit)).wire()

    assert wire["lost"] == []
    assert "your claim" not in wire["text"]


def enforcing(world: World, *, web: Enforcement, pay: Enforcement) -> None:
    """The monorepo with each project under its own enforcement, as the check reads a path's project and policy and
    as the hooks read a project's policy."""
    monorepo(world)
    prefixes = {"services/pay": (PROJECT, pay), "web": (WEB, web)}
    store = world.claims_store

    async def project_of_path(org_id: uuid.UUID, source_id: uuid.UUID, path: str) -> PathProject | None:
        covering = [prefix for prefix in prefixes if path == prefix or path.startswith(f"{prefix}/")]
        if not covering:
            return None
        project, enforcement = prefixes[max(covering, key=len)]
        return PathProject(project, dataclasses.replace(store.policy, enforcement=enforcement))

    store.project_of_path = project_of_path
    read_policy = world.coordination.policy_for

    async def policy_for(org_id: uuid.UUID, project_id: uuid.UUID | None) -> CoordinationPolicy:
        policy = await read_policy(org_id, project_id)
        level = {WEB: web, PROJECT: pay}.get(project_id) if project_id is not None else None
        return policy if level is None else dataclasses.replace(policy, enforcement=level)

    world.coordination.policy_for = policy_for


async def ben_holds_payments(world: World) -> None:
    ben = await world.session_of("ben")
    await world.coordination.claims.request(
        ben, ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("services/pay/**",), mode=Mode.EXCLUSIVE)
    )


def intent(hint: str | None, *paths: str) -> dict[str, object]:
    commit = monorepo_commit(hint, *paths)
    commit["event"] = "commit.intent"
    return commit


@pytest.mark.parametrize(
    "paths",
    [("web/b.ts", "services/pay/a.py"), ("services/pay/a.py", "web/b.ts"), ("README.md", "services/pay/a.py")],
    ids=["advising-project-first", "enforcing-project-first", "uncovered-path-first"],
)
async def test_an_unattributed_commit_is_denied_on_a_conflict_in_an_enforcing_project_whatever_comes_first(
    paths: tuple[str, ...],
) -> None:
    """Web advises, payments enforces and Ben holds services/pay/** there: the answer's policy is the first covered
    path's project, but a conflict in an enforcing project denies the commit in any order (hooks.md "Git hooks")."""
    world = World(CoordinationPolicy(enforcement=Enforcement.ENFORCE))
    await ben_holds_payments(world)
    ana = await world.session_of("ana")
    assert ana.session_id is not None
    await world.sessions.end(device_principal("ana"), ana.session_id, reason=EndReason.CLI)
    enforcing(world, web=Enforcement.ADVISE, pay=Enforcement.ENFORCE)

    wire = (await world.hooks.git_event(device_principal("ana"), intent(None, *paths))).wire()

    assert wire["decision"] == "deny"
    assert "is held by Ben" in wire["text"]


async def test_a_session_in_an_advising_project_is_denied_a_conflict_in_an_enforcing_one() -> None:
    """Ana's session works in web, which advises; the path she commits lies in payments, which enforces."""
    world = World(CoordinationPolicy(enforcement=Enforcement.ENFORCE))
    await ben_holds_payments(world)
    ana = (await world.session_of("ana")).session_id
    assert ana is not None
    world.state.sessions[ana].project_id = WEB
    enforcing(world, web=Enforcement.ADVISE, pay=Enforcement.ENFORCE)

    commit = intent(encode("ses", ana), "services/pay/a.py")

    wire = (await world.hooks.git_event(device_principal("ana"), commit)).wire()

    assert wire["decision"] == "deny"


async def test_a_conflict_in_an_advising_project_only_warns_even_where_the_answers_policy_enforces() -> None:
    """Ana's session works in payments, which enforces; Ben's claim is on web, which advises."""
    world = World(CoordinationPolicy(enforcement=Enforcement.ENFORCE))
    ben = await world.session_of("ben")
    await world.coordination.claims.request(
        ben, ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=("web/**",), mode=Mode.EXCLUSIVE)
    )
    ana = (await world.session_of("ana")).session_id
    assert ana is not None
    enforcing(world, web=Enforcement.ADVISE, pay=Enforcement.ENFORCE)

    wire = (await world.hooks.git_event(device_principal("ana"), intent(encode("ses", ana), "web/b.ts"))).wire()

    assert wire["decision"] == "warn"
