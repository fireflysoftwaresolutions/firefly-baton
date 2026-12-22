"""Leases end on the server's clock, and the next waiter is granted (R4, R7).

Leases run on database time only (AGENTS.md), so these scenarios cannot fast-forward a clock: they set the policy's
shortest lease (2 minutes, R4.2) and the 90-second stale threshold, and wait for the real expiry. Every bound is checked
against the server's own timestamps (the claim's ``lease_end`` and the journal's ``recorded_at``), never the test
machine's clock.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

import pytest

from e2e.harness.api import Api
from e2e.harness.sse import EventStream
from e2e.harness.waiting import eventually
from e2e.harness.world import Acme, Seat
from e2e.scenarios.steps import claim, get_claim, journal, kept_alive, only, session_handle, start_session

SESSIONS = ("identity", "portfolio", "coordination", "execution", "journal")
SHORTEST_LEASE_MINUTES = 2
STALE_AFTER_SECONDS = 90


def _time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def state_is(api: Api, claim_id: str, state: str) -> Callable[[], dict[str, Any] | None]:
    def probe() -> dict[str, Any] | None:
        current = get_claim(api, claim_id)
        return current if current["state"] == state else None

    return probe


@pytest.mark.criteria("AC-12", "AC-13")
def test_an_unrenewed_lease_expires_and_the_next_waiter_is_granted(
    acme: Acme, ana: Seat, ben: Seat, policy: Callable[..., Any]
) -> None:
    policy(lease_minutes=SHORTEST_LEASE_MINUTES)
    lea = acme.members["lea"]
    project = acme.project()
    ana_claim = claim(ana.api, project, ["src/api/**"], session=start_session(ana, project=project))["claim"]
    ben_session = start_session(ben, project=project)
    ben_wait = claim(ben.api, project, ["src/api/users.py"], session=ben_session, wait=True)["claim"]
    lease_end = _time(ana_claim["lease_end"]["at"])
    assert ana_claim["lease_end"]["seconds_remaining"] <= SHORTEST_LEASE_MINUTES * 60  # the policy's lease applies

    budget = ana_claim["lease_end"]["seconds_remaining"] + 5 + 2  # R4.4: expired no later than 5 s after its end
    with kept_alive(ben, ben_session):  # Ben's host heartbeats while he waits; only Ana's lease runs out
        expired = eventually(state_is(ana.api, ana_claim["id"], "expired"), timeout=budget, what="Ana's expiry")
        granted = eventually(state_is(ben.api, ben_wait["id"], "granted"), timeout=5, what="Ben's grant")

    entries = journal(lea.api, project=acme.project().id, type="claim.expired")
    expiry = only([entry for entry in entries if entry["subject"]["id"] == ana_claim["id"]], "expiry of Ana's claim")
    assert _time(expiry["recorded_at"]) <= lease_end + timedelta(seconds=5)
    assert (expired["ended_reason"], granted["fencing_token"] > ana_claim["fencing_token"]) == ("lease", True)
    grants = journal(lea.api, project=acme.project().id, type="claim.granted")
    assert any(entry["subject"]["id"] == ben_wait["id"] for entry in grants)

    stale = ana.api.call(
        "renewClaim", path={"claimId": ana_claim["id"]}, body={"fencing_token": ana_claim["fencing_token"]}
    )
    assert (stale.status, stale.problem) == (409, "claim-no-longer-held")  # AC-13: the old token is rejected
    rejected = journal(lea.api, project=acme.project().id, type="claim.token_rejected")
    assert any(entry["subject"]["id"] == ana_claim["id"] for entry in rejected)


@pytest.mark.criteria("AC-12")
def test_the_expiry_and_the_grant_reach_the_live_stream(
    acme: Acme, ana: Seat, ben: Seat, lea: Seat, policy: Callable[..., Any]
) -> None:
    policy(lease_minutes=SHORTEST_LEASE_MINUTES)
    project = acme.project()
    ana_claim = claim(ana.api, project, ["src/b.py"], session=start_session(ana, project=project))["claim"]
    ben_session = start_session(ben, project=project)
    ben_wait = claim(ben.api, project, ["src/b.py"], session=ben_session, wait=True)["claim"]
    assert ana_claim["lease_end"]["seconds_remaining"] <= SHORTEST_LEASE_MINUTES * 60  # the policy's lease applies
    budget = ana_claim["lease_end"]["seconds_remaining"] + 5 + 2
    with (
        kept_alive(ben, ben_session),
        EventStream(acme.server_url, token=lea.device.login.token, params={"project": project.id}) as stream,
    ):
        stream.wait_for(lambda event: event.type == "claim.expired", timeout=budget, what="claim.expired on the stream")
        granted = stream.wait_for(
            lambda event: event.type == "claim.granted", timeout=10, what="the grant on the stream"
        )
    assert granted.json()["subject"] == f"claim:{ben_wait['id']}"


@pytest.mark.criteria("AC-30")
def test_a_lead_breaks_a_stale_claim(acme: Acme, ana: Seat, ben: Seat) -> None:
    ana_session = start_session(ana)
    held = claim(ana.api, acme.project(), ["src/a.py"], session=ana_session)["claim"]
    ben_session = start_session(ben)
    waiting = claim(ben.api, acme.project(), ["src/a.py"], session=ben_session, wait=True)["claim"]
    reason = "Ana is on leave; Ben takes the refund fix"
    lea = acme.members["lea"]
    with kept_alive(ben, ben_session):  # only Ana's session goes quiet; Ben's host heartbeats while he waits
        eventually(
            lambda: (
                True if ana.api.call("getSession", path={"sessionId": ana_session}).json()["state"] == "stale" else None
            ),
            timeout=STALE_AFTER_SECONDS + 10,
            what="Ana's session to go stale after 90 s without a heartbeat",
        )
        broken = lea.api.call("breakClaim", path={"claimId": held["id"]}, body={"reason": reason}).expect(200).json()
        assert broken["state"] == "broken"
        eventually(state_is(ben.api, waiting["id"], "granted"), timeout=5, what="Ben's grant after the break")
    renew = ana.api.call("renewClaim", path={"claimId": held["id"]}, body={"fencing_token": held["fencing_token"]})
    assert (renew.status, renew.problem) == (409, "claim-no-longer-held")
    inbox = ana.device.owner.api.call("listInbox").expect(200).json()["items"]
    assert any(reason in str(item) for item in inbox), "Ana's inbox has no notice with Lea's reason"
    entry = only(
        [
            e
            for e in journal(lea.api, project=acme.project().id, type="claim.broken")
            if e["subject"]["id"] == held["id"]
        ],
        "claim.broken entry",
    )
    assert entry["attribution"]["member"]["id"] == lea.id
    assert any(text.get("field") == "reason" and reason in str(text) for text in entry["texts"])


@pytest.mark.criteria("AC-61")
@pytest.mark.waits_for(*SESSIONS, "hooks-endpoint-and-live", "packaging")
def test_session_end_releases_the_sessions_claims(acme: Acme, ana: Seat, ben: Seat) -> None:
    codex = ana.host("codex")
    session = session_handle(codex.start())
    held = [
        claim(ana.api, acme.project(), [path], session=session)["claim"]
        for path in ("src/a.py", "src/b.py", "src/api/users.py")
    ]
    waiting = claim(ben.api, acme.project(), ["src/b.py"], session=start_session(ben), wait=True)["claim"]

    codex.end()
    for each in held:
        eventually(state_is(ana.api, each["id"], "released"), timeout=1.0, what=f"release of {each['resource_key']}")
    eventually(state_is(ben.api, waiting["id"], "granted"), timeout=1.0, what="Ben's grant after the session end")
