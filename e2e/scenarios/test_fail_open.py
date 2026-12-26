"""When baton is unreachable, a fail-open project keeps agents working, and the replay never grants back in time.

Ana's CLI reaches the server through the fault proxy, so her laptop can be cut off while the server keeps serving Ben
(R8.10 to R8.12, contracts/hooks.md "Fail open, fail closed, the outage buffer and replay").
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from baton_protocol.ids import decode
from e2e.harness.hosts import SimulatedHost
from e2e.harness.proxy import FaultProxy
from e2e.harness.waiting import eventually
from e2e.harness.world import Acme, Seat
from e2e.scenarios.steps import claim, get_claim, journal, session_handle, start_session

UNREACHABLE = "baton unreachable: working uncoordinated"
ANSWERED = "baton debug: answered in "  # the hook's own clock under BATON_DEBUG, from its process's start
DECISION_SECONDS = 0.05
NETWORK_SKIP_SECONDS = 30  # after a failure the CLI skips the network for 30 s, then probes once
REPLAY_SECONDS = NETWORK_SKIP_SECONDS + 30


@pytest.fixture
def cut_off(acme: Acme, tmp_path: Path) -> Iterator[tuple[Seat, FaultProxy]]:
    """Ana's laptop, whose CLI talks to baton through a proxy the scenario can switch off."""
    port = int(acme.server_url.rsplit(":", 1)[1])
    with FaultProxy(port) as proxy:
        device = acme.device("ana", "ana-mbp", platform="macos", root=tmp_path / "ana-mbp", client_url=proxy.url)
        checkout = acme.checkout(device, tmp_path / "ana-mbp" / "payments")
        checkout.write("src/a.py", "A = 1\n")
        checkout.git("add", "--all")
        checkout.git("commit", "--no-verify", "--message", "chore: a file to edit")
        seat = Seat(acme, device, checkout)
        yield seat, proxy
        acme.close_hosts(device)  # while the proxy runs: her heartbeats reach baton only through it
    device.owner.api.call(
        "revokeDevice", path={"deviceId": device.login.device_id}, body={"reason": "end of the scenario"}
    )


@pytest.mark.criteria("AC-40")
def test_fail_open_allows_warns_once_and_replays_in_order(acme: Acme, cut_off: tuple[Seat, FaultProxy]) -> None:
    ana, proxy = cut_off
    agent = ana.host("claude-code")
    agent.machine.extra["BATON_DEBUG"] = "1"
    session = session_handle(agent.start())  # reachable: the CLI caches the project's policy (fail open)

    proxy.blackhole()
    calls = [agent.edit("src/a.py", f"A = {n}", f"A = {n + 1}") for n in (1, 2, 3)]
    connections_after_first = proxy.connections

    assert all(call.applied for call in calls)
    assert calls[0].pre[0].completed.seconds <= 1.5
    # The criterion bounds the hook's decision from its own start, on top of the process start budget that the CLI's
    # start-time tests hold; the wall time here also counts the host's shell and this machine's load.
    decisions = [decision_seconds(call.pre[0].completed.stderr_text) for call in calls[1:]]
    assert [seconds <= DECISION_SECONDS for seconds in decisions] == [True, True], (
        f"decisions {[round(s * 1000, 1) for s in decisions]} ms from the hook's start; whole processes "
        f"{[round(call.pre[0].completed.seconds * 1000) for call in calls[1:]]} ms"
    )
    assert proxy.connections == connections_after_first  # the next two never touched the network
    assert sum(text.count(UNREACHABLE) for text in agent.model_context) == 1

    proxy.forward()
    replayed = eventually(
        drive_replay(acme, ana, agent, session, expected=3),
        timeout=REPLAY_SECONDS,
        interval=2.0,
        what="the three buffered edits in the journal after the outage",
    )
    in_chain_order = sorted(replayed, key=lambda entry: entry["seq"])
    client_order = [entry["client"]["seq"] for entry in in_chain_order]
    assert client_order == sorted(client_order)  # recorded in the order the session made them
    assert all(entry["client"]["outage"] for entry in replayed)  # flagged "recorded during an outage"
    assert {entry["attribution"]["trust"] for entry in replayed} == {"replayed"}


def decision_seconds(stderr: str) -> float:
    """When the hook answered, in seconds from its process's start, as it says under BATON_DEBUG."""
    answered = [line for line in stderr.splitlines() if line.startswith(ANSWERED)]
    assert answered, f"the hook did not say when it answered: {stderr!r}"
    return float(answered[-1].removeprefix(ANSWERED).split()[0]) / 1000


def drive_replay(
    acme: Acme, seat: Seat, agent: SimulatedHost, session: str, *, expected: int
) -> Callable[[], list[dict[str, Any]] | None]:
    """A probe that makes one hook call (a prompt) and then reads the session's records made during the outage.

    The CLI reaches the server again only on a hook call after its 30-second back-off; that call probes, and the
    probe's success starts the replay (contracts/hooks.md, "Timeouts and budgets").
    """

    def probe() -> list[dict[str, Any]] | None:
        agent.prompt()
        # Ana reads her own session's records: a session filter on another member's session is refused (D51).
        recorded = journal(seat.api, project=acme.project().id, session=session, type="tool.recorded")
        outage = [entry for entry in recorded if entry["client"]["outage"]]
        return outage if len(outage) >= expected else None

    return probe


@pytest.mark.criteria("AC-41", "AB-30")
def test_a_replay_never_grants_back_in_time(acme: Acme, cut_off: tuple[Seat, FaultProxy], ben: Seat) -> None:
    ana, proxy = cut_off
    agent = ana.host("claude-code")
    session_handle(agent.start())
    proxy.blackhole()

    bens = claim(ben.api, acme.project(), ["src/a.py"], session=start_session(ben))["claim"]  # granted meanwhile
    edit = agent.edit("src/a.py", "A = 1", "A = 2")  # fail open: allowed and buffered
    assert edit.applied

    proxy.forward()

    def conflict_found() -> list[dict[str, Any]] | None:
        agent.prompt()  # the hook call after the back-off probes and replays
        return journal(ben.api, project=acme.project().id, path="src/a.py", type="conflict.after_outage") or None

    conflicts = eventually(conflict_found, timeout=REPLAY_SECONDS, interval=2.0, what="conflict.after_outage")
    assert str(decode(bens["id"], "clm")) in conflicts[0]["payload"]["claims"]  # payload ids are UUIDs (events.md)
    assert get_claim(ben.api, bens["id"])["state"] == "granted"  # Ben still holds it
    inbox = ben.device.owner.api.call("listInbox").expect(200).json()["items"]
    assert any("src/a.py" in str(item) for item in inbox), "Ben was not told of the edit made during the outage"
