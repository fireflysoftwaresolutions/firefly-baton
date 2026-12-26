"""Handoffs move claims with new fencing tokens, and the old token stops working (R35, R4.7, R4.8)."""

from __future__ import annotations

import pytest

from e2e.harness.world import Acme, Seat
from e2e.scenarios.steps import claim, get_claim, journal, only, session_handle, start_session

NOTE = "refund tests are half done"


@pytest.mark.criteria("AC-26", "AB-67")
def test_an_accepted_handoff_moves_the_claim_with_a_new_token(acme: Acme, ana: Seat, ben: Seat) -> None:
    held = claim(ana.api, acme.project(), ["src/api/**"], session=start_session(ana))["claim"]
    ben_session = start_session(ben, project=acme.project())  # a receiving session works in the handoff's project
    handoff = (
        ana.api.call(
            "createHandoff",
            body={
                "receiver": {"kind": "member", "member": ben.device.owner.id},
                "project": acme.project().id,
                "claims": [{"claim": held["id"], "fencing_token": held["fencing_token"]}],
                "context": {"next_steps": NOTE},
            },
        )
        .expect(201)
        .json()
    )
    accepted = ben.api.call("acceptHandoff", path={"handoffId": handoff["id"]}, body={"session": ben_session})
    accepted.expect(200)

    moved = ben.api.call("listClaims", query={"project": acme.project().id, "live": "true"}).json()["items"]
    bens = [
        c for c in moved if c["resource_key"] == held["resource_key"] and c["holder"]["session"]["id"] == ben_session
    ]
    successor = only(bens, "claim of Ben on src/api/**")
    assert successor["fencing_token"] > held["fencing_token"]
    assert get_claim(ana.api, held["id"])["state"] == "transferred"

    renew = ana.api.call("renewClaim", path={"claimId": held["id"]}, body={"fencing_token": held["fencing_token"]})
    assert (renew.status, renew.problem) == (409, "claim-no-longer-held")
    rejected = journal(ana.api, project=acme.project().id, type="claim.token_rejected")
    assert any(entry["subject"]["id"] == held["id"] for entry in rejected)
    assert get_claim(ben.api, successor["id"])["state"] == "granted"  # Ben's claim is unchanged by the stale call

    acceptance = only(journal(ben.api, project=acme.project().id, type="handoff.accepted"), "handoff.accepted entry")
    assert acceptance["subject"]["id"] == handoff["id"]  # the entry links the handoff that carries the note
    shown = ben.api.call("getHandoff", path={"handoffId": handoff["id"]}).expect(200).json()
    assert NOTE in str(shown["context"])


@pytest.mark.criteria("AC-128")
def test_handing_off_to_ones_own_next_session(acme: Acme, ana: Seat) -> None:
    evening = ana.host("claude-code")
    evening_session = session_handle(evening.start())
    item = ana.api.call(
        "createItem", body={"project": acme.project().id, "type": "bug", "title": "Fix refund rounding"}
    ).expect(201)
    run = ana.api.call("startRun", body={"session": evening_session, "goal": "refund rounding"}).expect(201).json()
    held = claim(ana.api, acme.project(), ["src/api/**"], session=evening_session)["claim"]
    handoff = (
        ana.api.call(
            "createHandoff",
            body={
                "receiver": {"kind": "next_session"},
                "project": acme.project().id,
                "claims": [{"claim": held["id"], "fencing_token": held["fencing_token"]}],
                "items": [item.json()["id"]],
                "runs": [run["id"]],
                "context": {"next_steps": "finish the rounding tests, then open the pull request"},
                "session": evening_session,
            },
        )
        .expect(201)
        .json()
    )
    evening.end()

    morning = ana.host("claude-code")
    started = morning.start()
    briefing = "\n".join(text for run_ in started for text in run_.model_text)
    morning_session = session_handle(started)
    assert "finish the rounding tests" in briefing

    # The start acknowledged the handoff its briefing showed.
    acknowledged = ana.api.call("listHandoffs", query={"state": "acknowledged"}).expect(200).json()["items"]
    shown = only([one for one in acknowledged if one["id"] == handoff["id"]], "handoff shown in the briefing")
    assert shown["state"] == "acknowledged"
    ana.api.call("acceptHandoff", path={"handoffId": shown["id"]}, body={"session": morning_session}).expect(200)
    live = ana.api.call("listClaims", query={"project": acme.project().id, "live": "true"}).json()["items"]
    mine = only(
        [c for c in live if (c["holder"]["session"] or {}).get("id") == morning_session], "claim of the next session"
    )
    assert mine["fencing_token"] > held["fencing_token"]
    assert ana.api.call("getRun", path={"runId": run["id"]}).expect(200).json()["session"] == morning_session
