"""A host process that crashes and comes back resumes its baton session (R52.6, contracts/hooks.md "Fail open, fail
closed, the outage buffer and replay").

Ana's CLI reaches baton through the fault proxy of test_fail_open.py. Her Claude Code holds ``src/a.py``; while baton
is unreachable it makes three edits, which wait in the device's outage buffer; then the host process dies without its
``SessionEnd`` hook and Claude Code resumes the same host session 40 seconds later.
"""

# ruff: noqa: F811 (the scenario takes the fixture it imports from test_fail_open)
from __future__ import annotations

from datetime import datetime

import pytest

from e2e.harness.hosts import SimulatedHost
from e2e.harness.proxy import FaultProxy
from e2e.harness.waiting import eventually
from e2e.harness.world import Acme, Seat
from e2e.scenarios.steps import journal, session_handle
from e2e.scenarios.test_fail_open import REPLAY_SECONDS, cut_off, drive_replay  # noqa: F401

RESTART_SECONDS = 40


def held_by(acme: Acme, seat: Seat, session: str, path: str) -> list[dict[str, object]]:
    live = seat.api.call("listClaims", query={"project": acme.project().id, "live": "true"}).expect(200).json()
    # An item lock is held by its member with no session, so it is never this session's claim.
    return [
        one
        for one in live["items"]
        if (one["holder"]["session"] or {}).get("id") == session and path in one["resource_key"]
    ]


def server_now(acme: Acme) -> datetime:
    return datetime.fromisoformat(acme.admin.api.call("getMeta").expect(200).json()["time"].replace("Z", "+00:00"))


def live_after(acme: Acme, seat: Seat, session: str, since: datetime, seconds: int) -> bool | None:
    """True once ``seconds`` have passed on the server's clock since ``since`` while the session is still live: the
    restart comes before the session ends (a session ended meanwhile fails the scenario)."""
    state = seat.api.call("getSession", path={"sessionId": session}).expect(200).json()["state"]
    assert state != "ended", "the session ended before the host came back"
    return True if (server_now(acme) - since).total_seconds() >= seconds else None


@pytest.mark.criteria("AC-253")
def test_a_host_restarted_40_seconds_after_a_crash_resumes_its_session_its_claim_and_replays_its_buffer(
    acme: Acme, cut_off: tuple[Seat, FaultProxy]
) -> None:
    ana, proxy = cut_off
    agent = ana.host("claude-code")
    session = session_handle(agent.start())
    first = agent.edit("src/a.py", "A = 1", "A = 2")  # reachable: the edit claims src/a.py for the session
    assert first.applied
    (held,) = held_by(acme, ana, session, "src/a.py")

    proxy.blackhole()
    buffered = [agent.edit("src/a.py", f"A = {n}", f"A = {n + 1}") for n in (2, 3, 4)]
    assert all(call.applied for call in buffered)
    acme.hosts.remove(agent)  # the process dies: no SessionEnd, so the session is still live on the server
    proxy.forward()
    crashed_at = server_now(acme)
    eventually(
        lambda: live_after(acme, ana, session, crashed_at, RESTART_SECONDS),
        timeout=RESTART_SECONDS + 20,
        interval=2.0,
        what=f"{RESTART_SECONDS} s on the server's clock with the session still live",
    )

    restarted = SimulatedHost(agent.kind, agent.machine, agent.root, session_id=agent.session_id)
    acme.hosts.append(restarted)
    resumed = session_handle(restarted.start(source="resume"))
    assert resumed == session, "the restart resumes the same baton session"
    (still,) = held_by(acme, ana, session, "src/a.py")
    assert (still["id"], still["fencing_token"]) == (held["id"], held["fencing_token"])

    replayed = eventually(
        drive_replay(acme, ana, restarted, session, expected=3),
        timeout=REPLAY_SECONDS,
        interval=2.0,
        what="the three buffered edits in the journal after the restart",
    )
    in_chain_order = sorted(replayed, key=lambda entry: entry["seq"])
    client_order = [entry["client"]["seq"] for entry in in_chain_order]
    assert client_order == sorted(client_order), "replayed in the order the session made them"
    assert len(client_order) == 3
    resumes = journal(ana.api, project=acme.project().id, session=session, type="session.resumed")
    assert resumes, "the session was resumed, not started again"
