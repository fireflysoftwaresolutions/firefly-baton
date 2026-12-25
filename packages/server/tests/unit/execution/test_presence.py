"""Presence (R27.2, R27.4): a person's live sessions grouped by device, with her work item locks, as reported."""

import uuid

from baton_protocol.ids import encode
from baton_server.identity.domain.devices import Device, DeviceKind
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

# Every field a session body carries: what the session reported at its start, its heartbeats and its status posts,
# and what baton derived from them. No keystroke, screen or file content has a field.
SESSION_FIELDS = {
    "id",
    "member",
    "service_account",
    "on_behalf_of",
    "agent",
    "device",
    "project",
    "host_kind",
    "host_detected",
    "surface",
    "hooks_state",
    "liveness",
    "enforcement_cap",
    "trust",
    "place",
    "branch",
    "state",
    "started_at",
    "last_seen_at",
    "turn_started_at",
    "lease_end",
    "ended_at",
    "end_reason",
    "lanes",
    "current_activity",
    "latest_status",
    "run",
    "claims_held",
}


async def test_ben_sees_both_of_anas_sessions_on_her_laptop_with_their_fields_and_her_lock_on_t1() -> None:
    """AC-104: Presence shows sessions and locks: Ben reads Ana's presence and sees her 2 live sessions on ana-mbp with
    agent, project, branch, state and last seen, and her lock on T-1, and nothing the sessions did not report."""
    world = World()
    world.identity.known_devices[DEVICE] = Device(
        org_id=ORG, id=DEVICE, kind=DeviceKind.LOCAL, name="ana-mbp", created_at=START, member_id=ANA
    )
    first = (await world.start("host-1")).session
    world.clock.advance(minutes=3)
    second = (await world.start("host-2")).session
    world.clock.advance(minutes=2)
    await world.sessions.heartbeat(session_principal(first.id), first.id, activity=True)
    lock = {"id": "clm_lock", "resource_key": "item:T-1"}
    world.coordination.locks[ANA] = [lock]

    ben = device_principal(BEN, device=uuid.UUID(int=7))
    found = await world.sessions.presence(ben, project_id=None, member_id=ANA)
    body = await world.views.presence(ben, found, world.clock.current)

    (entry,) = body["devices"]
    assert (entry["device"]["name"], entry["member"]["id"]) == ("ana-mbp", encode("mbr", ANA))
    assert entry["locks"] == [lock]
    sessions = {session["id"]: session for session in entry["sessions"]}
    assert set(sessions) == {encode("ses", first.id), encode("ses", second.id)}
    seen = ((first, "2026-12-21T10:05:00.000000Z"), (second, "2026-12-21T10:03:00.000000Z"))
    for session, last_seen in seen:
        shown = sessions[encode("ses", session.id)]
        assert set(shown) == SESSION_FIELDS
        assert shown["agent"] is not None
        assert shown["agent"]["host_kind"] == "claude-code"
        assert shown["project"] is not None
        assert shown["project"]["id"] == encode("prj", PROJECT.project_id)
        assert (shown["branch"], shown["state"]) == ("main", "active")
        assert shown["last_seen_at"] == last_seen
