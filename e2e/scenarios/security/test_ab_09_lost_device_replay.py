"""AB-09 and AC-62: a device marked lost stops working everywhere within 5 seconds, its replay included."""

from __future__ import annotations

import time

import pytest

from e2e.harness.waiting import eventually
from e2e.harness.world import Acme, Seat
from e2e.scenarios.steps import claim, get_claim, hook_event, journal, replay_batch, start_session

BOUND_SECONDS = 5.0


@pytest.mark.criteria("AB-09", "AC-62")
@pytest.mark.waits_for("identity", "coordination", "execution", "journal", "hooks-endpoint-and-live")
def test_a_lost_device_stops_working_within_five_seconds(acme: Acme, ben: Seat, cara: Seat) -> None:
    ben_session = start_session(ben)
    held = claim(ben.api, acme.project(), ["src/b.py"], session=ben_session)["claim"]
    waiting = claim(cara.api, acme.project(), ["src/b.py"], session=start_session(cara), wait=True)["claim"]
    owner = ben.device.owner.api

    owner.call(
        "revokeDevice", path={"deviceId": ben.device.login.device_id}, body={"lost": True, "reason": "left on a train"}
    ).expect(200)
    deadline = time.monotonic() + BOUND_SECONDS

    def remaining() -> float:
        return max(0.0, deadline - time.monotonic())

    eventually(lambda: True if ben.api.call("getMe").status == 401 else None, timeout=remaining(), what="token failure")
    eventually(
        lambda: True if owner.call("getSession", path={"sessionId": ben_session}).json()["state"] == "ended" else None,
        timeout=remaining(),
        what="the device's session to end",
    )
    eventually(
        lambda: True if get_claim(cara.api, waiting["id"])["state"] == "granted" else None,
        timeout=remaining(),
        what="Cara's grant",
    )

    event = hook_event("edit.done", host_session_id="ben-codex", seq=1, paths=["src/b.py"], outage=True)
    batch = replay_batch(ben.device.login.install_id_hash, local_key="ben-codex", events=[event])
    replay = ben.api.call("replaySession", body=batch)
    assert replay.status == 403
    refused = journal(owner, type="access.refused")
    assert any(entry["payload"]["operation"] == "replaySession" for entry in refused)
    assert get_claim(owner, held["id"])["state"] == "released"
    outage_records = [e for e in journal(owner, session=ben_session, type="tool.recorded") if e["client"]["outage"]]
    assert outage_records == []  # no event of the batch was recorded
