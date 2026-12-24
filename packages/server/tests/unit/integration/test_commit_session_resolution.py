"""AC-46 (R13.4): a commit whose session the host does not name, made while two or more of the member's sessions are
live in that checkout, is recorded with no session, resolution "ambiguous" and the live sessions as candidates; every
commit the post-commit hook records says how its session was resolved (contracts/hooks.md "Git hooks")."""

import uuid
from typing import Any

from baton_protocol.ids import encode
from baton_server.coordination.application.claims import ClaimSpec
from baton_server.coordination.domain.claims import Mode, ResourceKind
from baton_server.coordination.domain.policy import CoordinationPolicy, Enforcement
from baton_server.execution.application.sessions import SessionStartRequest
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
