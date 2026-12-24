"""A handoff accepted with no coding session parks its claims for the receiver's next session in the project
(R35.13 to R35.15, D413): others read them as parked, wait behind them, and the receiver's next session adopts them
with new tokens, or they lapse at the project's maximum hold.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from baton_protocol import ids
from e2e.harness.api import Api
from e2e.harness.postgres import BatonDatabase
from e2e.harness.waiting import eventually
from e2e.harness.world import Acme, Project, Seat
from e2e.scenarios.steps import claim, get_claim, journal, kept_alive, only, start_session

BEN = "Ben Okafor"
EIGHT_HOURS = 8 * 60


def _time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _clock(value: str) -> str:
    """A moment as baton's texts write it: "16:00 UTC"."""
    return _time(value).astimezone(UTC).strftime("%H:%M UTC")


def handed_to(sender: Seat, receiver: Seat, project: Project, held: dict[str, Any]) -> dict[str, Any]:
    return (
        sender.api.call(
            "createHandoff",
            body={
                "receiver": {"kind": "member", "member": receiver.device.owner.id},
                "project": project.id,
                "claims": [{"claim": held["id"], "fencing_token": held["fencing_token"]}],
                "context": {"next_steps": "the refund endpoints are half moved"},
            },
        )
        .expect(201)
        .json()
    )


def parked_for(api: Api, project: Project, handoff_id: str) -> dict[str, Any]:
    live = api.call("listClaims", query={"project": project.id, "live": "true"}).expect(200).json()["items"]
    return only(
        [one for one in live if one.get("parked_from_handoff") == handoff_id],
        "claim parked from the handoff",
    )


def adopted_by_a_session(api: Api, project: Project, resource_key: str) -> dict[str, Any] | None:
    live = api.call("listClaims", query={"project": project.id, "live": "true"}).expect(200).json()["items"]
    found = [
        one
        for one in live
        if one["resource_key"] == resource_key
        and one["lease_class"] == "session"
        and one["holder"]["member"]["display_name"] == BEN
    ]
    return found[0] if len(found) == 1 else None


@pytest.mark.criteria("AC-193")
def test_a_claim_parked_for_ben_waits_for_his_next_coding_session_and_cara_stays_first(
    acme: Acme, ana: Seat, ben: Seat, cara: Seat, policy: Any
) -> None:
    policy(max_hold_minutes=EIGHT_HOURS)
    project = acme.project()
    held = claim(ana.api, project, ["src/api/**"], session=start_session(ana, project=project))["claim"]
    handoff = handed_to(ana, ben, project, held)

    accepted = ben.api.call("acceptHandoff", path={"handoffId": handoff["id"]}, body={}).expect(200).json()
    parked = parked_for(ben.api, project, handoff["id"])
    until = accepted["claims_parked_until"]
    assert (parked["lease_class"], parked["holder"]["member"]["display_name"]) == ("parked", BEN)
    # The parked claim gets a new token no session holds (docs/architecture/claims.md, "Fencing tokens"); the
    # criterion's "no token" reads that no session can write with one.
    assert parked["fencing_token"] > held["fencing_token"]
    assert (_time(until) - _time(accepted["decided_at"])).total_seconds() == EIGHT_HOURS * 60
    stale = ana.api.call("renewClaim", path={"claimId": held["id"]}, body={"fencing_token": held["fencing_token"]})
    assert (stale.status, stale.problem) == (409, "claim-no-longer-held")

    caras_session = start_session(cara, project=project)
    with kept_alive(cara, caras_session):
        waiting = claim(cara.api, project, ["src/api/users.py"], session=caras_session, wait=True)
        assert waiting["claim"]["state"] == "waiting"
        words = f"is parked for {BEN}'s next session in Payments, until {_clock(until)}"
        assert words in waiting["text"], waiting["text"]
        assert "You are 1st in the queue" in waiting["text"], waiting["text"]

        started = ben.host("claude-code").start()
        first_line = next(text for run in started for text in run.model_text if text.strip()).splitlines()[0]
        assert "this session adopted 1 claim parked for you" in first_line, first_line
        adopted = eventually(
            lambda: adopted_by_a_session(ben.api, project, parked["resource_key"]),
            timeout=10,
            what="Ben's session adopting the parked claim",
        )
        assert get_claim(ben.api, parked["id"])["state"] == "transferred"
        assert adopted["fencing_token"] > parked["fencing_token"] > held["fencing_token"]
        assert _time(adopted["lease_end"]["at"]) <= _time(until), "adoption keeps the end set at the acceptance"
        still = get_claim(cara.api, waiting["claim"]["id"])
        assert (still["state"], still["queue_position"]) == ("waiting", 1)
    grants = journal(ben.api, project=project.id, type="claim.granted")
    assert [entry["subject"]["id"] for entry in grants if entry["payload"].get("via") == "adoption"] == [adopted["id"]]


SHORTEST_MAX_HOLD = 15  # minutes: the policy's least maximum hold (ProjectPolicyDocument.max_hold_minutes)
WARNING_MINUTES = 10  # the receiver hears 10 minutes before a parked claim's end (R35.15)
WARNING_TICK_SECONDS = 60  # the warning job's period (coordination/application/jobs.py, WARNING_TICK)
EXPIRY_SECONDS = 5  # a claim past its end is expired within 5 seconds (R4.4)


def inbox_entry(api: Api, words: str) -> dict[str, Any] | None:
    items = api.call("listInbox", query={"limit": 200}).expect(200).json()["items"]
    found = [item for item in items if words in item["summary"]]
    return found[-1] if found else None


@pytest.mark.criteria("AC-194")
def test_a_claim_parked_for_ben_that_no_session_takes_lapses_at_the_maximum_hold_and_cara_gets_it(
    acme: Acme, ana: Seat, ben: Seat, cara: Seat, policy: Any, baton_database: BatonDatabase
) -> None:
    """The criterion's 8 hours are the policy's least maximum hold, 15 minutes, here, and they pass by hand: the parked
    claim's end, on the database's clock, is moved to just past 10 minutes away, where the warning job looks, then to
    a moment away (``change_by_hand``, as ``age_console_sign_in`` ages a sign-in), and the server's own jobs warn and
    lapse it."""
    policy(max_hold_minutes=SHORTEST_MAX_HOLD)
    project = acme.project()
    held = claim(ana.api, project, ["src/api/**"], session=start_session(ana, project=project))["claim"]
    handoff = handed_to(ana, ben, project, held)
    accepted = ben.api.call("acceptHandoff", path={"handoffId": handoff["id"]}, body={}).expect(200).json()
    parked = parked_for(ben.api, project, handoff["id"])
    assert (_time(accepted["claims_parked_until"]) - _time(accepted["decided_at"])).total_seconds() == (
        SHORTEST_MAX_HOLD * 60
    )
    bens_inbox = acme.members["ben"].api
    parked_id = ids.decode(parked["id"], "clm")

    def ends_in(interval: timedelta) -> datetime:
        baton_database.change_by_hand(
            "UPDATE baton.claims SET lease_end = now() + $2 WHERE id = $1", parked_id, interval
        )
        return _time(get_claim(ben.api, parked["id"])["lease_end"]["at"])

    caras_session = start_session(cara, project=project)
    with kept_alive(cara, caras_session):
        waiting = claim(cara.api, project, ["src/api/users.py"], session=caras_session, wait=True)["claim"]
        assert waiting["state"] == "waiting"

        # The warning job runs each minute and warns the ends that fall in the minute 10 minutes ahead of it, so
        # the end goes past the minute a run may already have looked at.
        until = ends_in(timedelta(minutes=WARNING_MINUTES, seconds=WARNING_TICK_SECONDS + 30))
        ends = f"The claim parked for you on src/api/** ends at {until.astimezone(UTC):%H:%M} UTC"
        warned = eventually(
            lambda: inbox_entry(bens_inbox, ends), timeout=3 * WARNING_TICK_SECONDS, what="Ben's warning of the end"
        )
        assert (until - _time(warned["created_at"])).total_seconds() >= WARNING_MINUTES * 60 - 30
        assert get_claim(ben.api, parked["id"])["state"] == "granted", "the warning comes before the end"

        until = ends_in(timedelta(seconds=2))
        granted = eventually(
            lambda: (lambda now: now if now["state"] == "granted" else None)(get_claim(cara.api, waiting["id"])),
            timeout=60,
            what="Cara's grant once the parked claim lapses",
        )
    lapsed = get_claim(ben.api, parked["id"])
    assert lapsed["state"] == "expired"
    assert granted["fencing_token"] > parked["fencing_token"]
    expiry = only(
        [
            entry
            for entry in journal(ben.api, project=project.id, type="claim.expired")
            if entry["subject"]["id"] == parked["id"]
        ],
        "expiry of the parked claim",
    )
    assert _time(expiry["recorded_at"]) <= until + timedelta(seconds=EXPIRY_SECONDS)
    told = inbox_entry(bens_inbox, "The claim parked for you on src/api/** lapsed")
    assert told is not None, "Ben's inbox says the parked claim lapsed"
