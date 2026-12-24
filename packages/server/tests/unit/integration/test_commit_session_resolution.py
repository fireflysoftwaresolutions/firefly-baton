"""AC-46 (R13.4): a commit whose session the host does not name, made while two or more of the member's sessions are
live in that checkout, is recorded with no session, resolution "ambiguous" and the live sessions as candidates; every
commit the post-commit hook records says how its session was resolved (contracts/hooks.md "Git hooks")."""

import uuid

from baton_protocol.ids import encode
from baton_server.coordination.domain.policy import CoordinationPolicy
from baton_server.execution.application.sessions import SessionStartRequest
from baton_server.execution.domain.sessions import EndReason
from packages.server.tests.unit.integration.test_hook_service import World, commit_done, device_principal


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
