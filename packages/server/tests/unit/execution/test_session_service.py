"""Session use cases against in-memory ports: start and resume, ownership of handles, heartbeats, the end of a
session with its claims, activities, run, lanes and token, the timers and the reactions to identity facts."""

import datetime as dt
import uuid

import pytest

from baton_protocol.ids import encode
from baton_server.coordination.application.api import LockCause
from baton_server.coordination.domain.events import HolderNotice
from baton_server.execution.application.sessions import (
    SessionQuery,
    SessionStartRequest,
)
from baton_server.execution.domain.sessions import EndReason, SessionState
from baton_server.execution.domain.work import ActivityState, RunMode, RunState
from baton_server.identity.domain.devices import Device, DeviceKind
from baton_server.identity.domain.events import DeviceCompromised, DeviceRevoked
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import Conflict, Forbidden, NotFound, PreconditionRequired
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, Scope, Surface
from packages.server.tests.unit.execution.world import (
    ANA,
    BEN,
    DEVICE,
    ORG,
    PROJECT,
    World,
    device_principal,
    session_principal,
)
from packages.server.tests.unit.shared.clock import START


async def test_a_session_starts_in_the_project_with_a_token_shown_once() -> None:
    world = World()
    started = await world.start()
    assert not started.resumed
    assert started.session.project_id == PROJECT.project_id
    assert started.session.lease_end == START + dt.timedelta(minutes=10)
    assert started.token is not None
    assert started.token.token.session_id == started.session.id
    assert world.types() == ["session.started"]


async def test_the_same_host_session_resumes_and_gets_a_new_token() -> None:
    world = World()
    first = await world.start()
    world.clock.advance(minutes=3)
    again = await world.start()
    assert again.resumed
    assert again.session.id == first.session.id
    assert len(world.identity.issued) == 2
    assert world.types()[-1] == "session.resumed"


async def test_a_session_token_cannot_start_another_session() -> None:
    world = World()
    first = await world.start()
    with pytest.raises(Forbidden):
        await world.sessions.start(session_principal(first.session.id), SessionStartRequest(host_kind="codex"))


async def test_handles_belong_to_their_session_or_device_only() -> None:
    world = World()
    mine = (await world.start()).session
    assert (await world.sessions.own(session_principal(mine.id), mine.id)).id == mine.id
    assert (await world.sessions.own(device_principal(), mine.id)).id == mine.id
    with pytest.raises(NotFound):
        await world.sessions.own(device_principal(BEN, uuid.uuid4()), mine.id)
    with pytest.raises(NotFound):
        await world.sessions.own(session_principal(uuid.uuid4(), BEN), mine.id)


async def test_a_heartbeat_is_one_update_and_a_branch_change_is_journaled() -> None:
    world = World()
    session = (await world.start()).session
    world.clock.advance(minutes=4)
    beat = await world.sessions.heartbeat(session_principal(session.id), session.id, activity=False, branch="feat/x")
    assert beat.lease_end == START + dt.timedelta(minutes=14)
    assert world.state.heartbeats == 1
    assert world.types()[-2:] == ["session.branch_changed", "session.place_changed"]
    assert await world.sessions.renew_locks(session_principal(session.id), beat) == 1
    assert world.coordination.renewed == [(PROJECT.project_id, "feat/x")]


async def test_ending_a_session_ends_its_claims_activities_run_lanes_and_token() -> None:
    world = World()
    session = (await world.start()).session
    principal = session_principal(session.id)
    world.items.add("T-ihu5cyodam75")
    activity = await world.runs.start_activity(principal, item="T-ihu5cyodam75", title="refunds")
    run = await world.runs.start_run(
        principal,
        goal="ship refunds",
        mode=RunMode.AUTO,
        kind_of_work=None,
        estimate_minutes=30,
        project_id=PROJECT.project_id,
        session_id=None,
    )
    await world.sessions.start_lane(principal, session.id, label="reviewer", host_agent_id="agent-7")
    ended = await world.sessions.end(principal, session.id, reason=EndReason.HOST_END)
    assert ended.state is SessionState.ENDED
    assert world.coordination.ended == [session.id]
    assert world.state.sessions[session.id].ended_at == dt.datetime(2026, 12, 21, 11, 0, tzinfo=dt.UTC)
    assert world.state.activities[activity.id].state is ActivityState.ABANDONED
    assert world.state.runs[run.id].state is RunState.ORPHANED
    assert all(lane.outcome is not None for lane in world.state.lanes.values())
    assert world.identity.ended_tokens == [session.id]
    final = next(
        e for entries in world.journal_store.entries_by_chain.values() for e in entries if e.type == "session.ended"
    )
    assert final.payload["claims_released"] == 3
    assert final.payload["waiting_removed"] == 1
    assert final.payload["activities_abandoned"] == 1
    assert final.payload["run_orphaned"] == str(run.id)


async def test_an_admin_ends_another_session_only_with_a_reason() -> None:
    world = World()
    session = (await world.start()).session
    admin = Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ}),
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=BEN,
        org_role=OrgRole.ADMIN,
    )
    with pytest.raises(Exception, match="reason"):
        await world.sessions.end(admin, session.id, reason=EndReason.ADMIN, admin_reason="short")
    await world.sessions.end(
        admin, session.id, reason=EndReason.ADMIN, admin_reason="left the laptop running overnight"
    )
    assert world.state.sessions[session.id].state is SessionState.ENDED


async def test_the_timers_make_a_quiet_session_stale_then_end_it() -> None:
    world = World()
    session = (await world.start()).session
    world.clock.advance(seconds=91)
    assert await world.sessions.sweep(ORG) == 1
    assert world.state.sessions[session.id].state is SessionState.STALE
    world.clock.advance(minutes=60)
    assert await world.sessions.sweep(ORG) == 1
    assert world.state.sessions[session.id].state is SessionState.ENDED
    assert world.state.sessions[session.id].end_reason is EndReason.STALE_TIMEOUT


async def test_a_revoked_device_ends_its_sessions() -> None:
    world = World()
    session = (await world.start()).session
    await world.api.on_device_revoked(DeviceRevoked(ORG, DEVICE, lost=True))
    assert world.state.sessions[session.id].end_reason is EndReason.DEVICE_LOST


async def test_a_compromised_device_ends_its_sessions_and_its_member_hears_which_device() -> None:
    world = World()
    session = (await world.start()).session
    world.identity.known_devices[DEVICE] = Device(
        org_id=ORG, id=DEVICE, kind=DeviceKind.LOCAL, name="ana-mbp\n", created_at=START, member_id=ANA
    )
    await world.api.on_device_compromised(DeviceCompromised(org_id=ORG, device_id=DEVICE, member_id=ANA))
    assert world.state.sessions[session.id].end_reason is EndReason.TOKEN_REVOKED
    assert world.inbox.told == [
        (
            ANA,
            "notice",
            encode("dev", DEVICE),
            "baton revoked the tokens of your device ana-mbp: a copied token was used. Sign in on it again.",
        )
    ]


async def test_notices_are_delivered_once() -> None:
    world = World()
    session = (await world.start()).session
    await world.sessions.add_notice(
        ORG, session.id, "granted_from_queue", "baton: your waiting claim was granted from the queue"
    )
    assert [notice.kind for notice in await world.sessions.take_notices(ORG, session.id)] == ["granted_from_queue"]
    assert await world.sessions.take_notices(ORG, session.id) == []


async def test_one_live_run_per_session_and_guided_decisions_wait() -> None:
    world = World()
    session = (await world.start()).session
    principal = session_principal(session.id)
    run = await world.runs.start_run(
        principal,
        goal="ship",
        mode=RunMode.GUIDED,
        kind_of_work=None,
        estimate_minutes=None,
        project_id=None,
        session_id=None,
    )
    with pytest.raises(Exception, match="already has a live run"):
        await world.runs.start_run(
            principal,
            goal="again",
            mode=RunMode.AUTO,
            kind_of_work=None,
            estimate_minutes=None,
            project_id=None,
            session_id=None,
        )
    decision = await world.runs.open_decision(
        principal,
        question="Empty lines?",
        options=[("A", "Skip"), ("B", "Keep")],
        recommended="A",
        mode=None,
        run_id=run.id,
        project_id=None,
        addressee_member_id=None,
    )
    assert decision.waiting
    assert decision.addressee_member_id == ANA
    with pytest.raises(Conflict, match="1 decision waiting"):
        await world.runs.end_run(principal, run.id, reason=None, base_version=None)
    with pytest.raises(PreconditionRequired):
        await world.runs.decide(principal, decision.id, "A")
    await world.runs.decide(principal, decision.id, "A", base_version=decision.version)
    ended = await world.runs.end_run(principal, run.id, reason=None, base_version=None)
    assert ended.state is RunState.DONE


async def test_an_ended_session_leaves_one_log_line_with_its_done_line_and_its_commits() -> None:
    world = World()
    session = (await world.start()).session
    principal = session_principal(session.id)
    await world.sessions.post_status(principal, session.id, "- **Done:** refund rounding fixed\n- **Check:** ✓ 12")
    world.ledger.commits[session.id] = ["a" * 40, "b" * 40]
    await world.sessions.end(principal, session.id, reason=EndReason.HOST_END)
    (line,) = world.state.log_lines
    assert line.outcome.text == "refund rounding fixed"
    assert (line.session_id, line.member_id, line.device_id, line.branch) == (session.id, ANA, DEVICE, "main")
    assert line.agent_id == session.agent_id
    assert line.commits == ("a" * 40, "b" * 40)
    assert world.types()[-1] == "session.log_written"


async def test_the_outcome_given_at_the_end_wins_over_the_status_block() -> None:
    world = World()
    session = (await world.start()).session
    principal = session_principal(session.id)
    await world.sessions.post_status(principal, session.id, "Done: an older line")
    await world.sessions.end(principal, session.id, reason=EndReason.CLI, outcome="shipped the export")
    assert [line.outcome.text for line in world.state.log_lines] == ["shipped the export"]


async def test_a_session_with_nothing_done_leaves_no_log_line() -> None:
    world = World()
    session = (await world.start()).session
    await world.sessions.post_status(session_principal(session.id), session.id, "- **Check:** nothing yet")
    await world.sessions.end(session_principal(session.id), session.id, reason=EndReason.HOST_END)
    assert world.state.log_lines == []


async def test_a_member_outside_the_project_cannot_read_anothers_session() -> None:
    world = World()
    session = (await world.start()).session
    reader = device_principal(BEN, uuid.uuid4())
    assert (await world.sessions.visible(reader, session.id)).id == session.id
    world.projects.outsiders.add(BEN)
    with pytest.raises(NotFound):
        await world.sessions.visible(reader, session.id)
    assert (await world.sessions.list(reader, SessionQuery(), PageRequest.of(50, None))).items == []


async def test_another_members_session_history_needs_an_admin_or_auditor_with_a_reason() -> None:
    world = World()
    await world.start()
    with pytest.raises(Forbidden):
        await world.sessions.list(
            device_principal(BEN, uuid.uuid4()), SessionQuery(member_id=ANA), PageRequest.of(50, None)
        )
    auditor = Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ}),
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=BEN,
        org_role=OrgRole.AUDITOR,
    )
    found = await world.sessions.list(
        auditor, SessionQuery(member_id=ANA, access_reason="incident review of the outage"), PageRequest.of(50, None)
    )
    assert len(found.items) == 1
    assert world.identity.history_reads == [(ANA, "listSessions", ("member",))]


async def test_an_ended_session_of_another_member_disappears_after_a_day() -> None:
    world = World()
    session = (await world.start()).session
    await world.sessions.end(session_principal(session.id), session.id, reason=EndReason.HOST_END)
    reader = device_principal(BEN, uuid.uuid4())
    ended_at = world.state.sessions[session.id].ended_at
    assert ended_at is not None
    world.clock.current = ended_at + dt.timedelta(hours=24)
    assert (await world.sessions.visible(reader, session.id)).id == session.id
    world.clock.current = ended_at + dt.timedelta(hours=24, seconds=1)
    with pytest.raises(NotFound):
        await world.sessions.visible(reader, session.id)


async def test_the_heartbeat_counts_the_notices_waiting_without_taking_them() -> None:
    world = World()
    session = (await world.start()).session
    await world.sessions.add_notice(ORG, session.id, "broken", "baton: a maintainer broke one of your claims")
    assert await world.sessions.pending_notices(ORG, session.id) == 1
    assert len(await world.sessions.take_notices(ORG, session.id)) == 1
    assert await world.sessions.pending_notices(ORG, session.id) == 0


async def test_a_holder_notice_reaches_the_holders_session_once() -> None:
    world = World()
    session = (await world.start()).session
    claim = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000c1a1a")
    await world.api.on_holder_notice(HolderNotice(ORG, session.id, ANA, claim, "granted_from_queue"))
    await world.api.on_holder_notice(HolderNotice(ORG, session.id, ANA, claim, "unknown_kind"))
    (notice,) = await world.sessions.take_notices(ORG, session.id)
    assert (notice.kind, notice.ref) == ("granted_from_queue", encode("clm", claim))


async def test_a_connector_claims_lease_warning_reaches_its_members_inbox_too() -> None:
    """ADR 0040 decision 4: ten minutes before a connector claim's lease ends, its session's next answer carries a
    lease_warning notice and the member's inbox gets one; the maximum-hold warning stays a session notice."""
    world = World()
    session = (await world.start()).session
    claim = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000c1a1a")
    await world.api.on_holder_notice(HolderNotice(ORG, session.id, ANA, claim, "lease_warning", PROJECT.project_id))
    await world.api.on_holder_notice(HolderNotice(ORG, session.id, ANA, claim, "max_hold_warning", PROJECT.project_id))
    assert [(member, kind, ref) for member, kind, ref, _ in world.inbox.told] == [(ANA, "notice", encode("clm", claim))]
    assert "10 minutes" in world.inbox.told[0][3]
    assert [notice.kind for notice in await world.sessions.take_notices(ORG, session.id)] == [
        "lease_warning",
        "max_hold_warning",
    ]


async def test_a_heartbeat_renews_the_lock_of_an_item_the_session_researches_whatever_its_kind() -> None:
    world = World()
    session = (await world.start()).session
    principal = session_principal(session.id)
    item = world.items.add("MB-ihu5cyodam75")
    activity = await world.runs.start_activity(principal, item="MB-ihu5cyodam75", title="desk research")
    beat = await world.sessions.heartbeat(principal, session.id, activity=True)
    await world.sessions.renew_locks(principal, beat)
    assert world.coordination.worked[-1] == {item: LockCause.ACTIVITY}
    await world.runs.transition_activity(principal, activity.id, "pause")
    await world.sessions.renew_locks(principal, beat)
    assert world.coordination.worked[-1] == {}
