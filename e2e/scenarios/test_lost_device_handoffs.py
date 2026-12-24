"""A revoked device or token and the handoffs its sessions sent or took (R17.4, R35.13, R35.14, D323, D340, D343, D356).

A pending handoff loses the claims a revoked sender's session carried, and its receiver hears once, in baton's fixed
words; the work and the context stay with it. A member's parked claims and work item locks are the member's, so no
revocation takes them, while a claim a session of the revoked device adopted is released with its session.
"""

from __future__ import annotations

import time
from typing import Any

import pytest

from e2e.harness.api import Api
from e2e.harness.errors import FeatureMissingError
from e2e.harness.waiting import eventually
from e2e.harness.world import REVOCATION_SECONDS, Acme, Member, Project, Seat
from e2e.scenarios.steps import claim, get_claim, journal, kept_alive, only, release, start_session

BEN = "Ben Okafor"
ANA = "Ana María López"
# The sections of "EU pricing report" in the criteria, as paths of the project: the first five are named, then a count.
SECTIONS = [
    f"market-sizing/{country}/**" for country in ("germany", "france", "italy", "spain", "poland", "austria", "belgium")
]
NOTICE_SECONDS = 10.0  # the receiver's notice follows the release; the release itself has R17.4's 5 seconds


def proposed(seat: Seat, receiver: dict[str, Any], **body: Any) -> dict[str, Any]:
    return seat.api.call("createHandoff", body={"receiver": receiver, **body}).expect(201).json()


def to_member(member: Member) -> dict[str, str]:
    return {"kind": "member", "member": member.id}


def carried(held: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{"claim": one["id"], "fencing_token": one["fencing_token"]} for one in held]


def ended(seat: Seat, session: str) -> None:
    """The sender's session ends (the agent quits): the claims its handoff carries stay held for the receiver."""
    owner = seat.device.owner.api
    owner.call("endSession", path={"sessionId": session}, body={"reason": "cli"}).expect(202)
    eventually(
        lambda: True if owner.call("getSession", path={"sessionId": session}).json()["state"] == "ended" else None,
        timeout=REVOCATION_SECONDS,
        what="the sender's session to end",
    )


def reported_lost(seat: Seat, why: str) -> None:
    seat.device.owner.api.call(
        "revokeDevice", path={"deviceId": seat.device.login.device_id}, body={"lost": True, "reason": why}
    ).expect(200)
    eventually(
        lambda: True if seat.api.call("getMe").status == 401 else None,
        timeout=REVOCATION_SECONDS,
        what=f"the token of {seat.device.name} to fail",
    )


def notices_of(api: Api, handoff_id: str) -> list[dict[str, Any]]:
    """The inbox notices about one handoff (the proposal itself is an item of kind handoff)."""
    items = api.call("listInbox", query={"limit": 200}).expect(200).json()["items"]
    return [item for item in items if item["kind"] == "notice" and item["ref"] == handoff_id]


def released_with(admin: Api, project: Project, claims: list[str]) -> dict[str, str]:
    """Each of ``claims`` the journal records as released, with the reason its entry gives."""
    entries = journal(admin, project=project.id, type="claim.released")
    return {entry["subject"]["id"]: entry["payload"]["reason"] for entry in entries if entry["subject"]["id"] in claims}


@pytest.mark.criteria("AC-391")
@pytest.mark.waits_for("B-iiehwktjpbl8")
def test_a_lost_device_tells_the_receiver_of_its_pending_handoff_once_and_not_the_receiver_of_another(
    acme: Acme, ben: Seat, cara: Seat, lea: Seat
) -> None:
    project = acme.project()
    session = start_session(ben, project=project)
    held = [claim(ben.api, project, [section], session=session)["claim"] for section in SECTIONS]
    context = {"current_state": "Sources screened up to the Bundesbank's 2026 tables"}
    to_cara = proposed(
        ben, to_member(acme.members["cara"]), project=project.id, claims=carried(held), context=context, session=session
    )
    item = ben.api.call("createItem", body={"project": project.id, "type": "task", "title": "DE fee sources"})
    to_lea = proposed(
        ben,
        to_member(acme.members["lea"]),
        project=project.id,
        items=[item.expect(201).json()["id"]],
        context={"next_steps": "check the fee sources of Germany"},
        session=session,
    )
    ended(ben, session)
    assert {get_claim(ben.api, one["id"])["state"] for one in held} == {"granted"}, "held for Cara's handoff"

    reported_lost(ben, "left on a train")

    caras = acme.members["cara"].api
    told = eventually(lambda: notices_of(caras, to_cara["id"]) or None, timeout=NOTICE_SECONDS, what="Cara's notice")
    assert len(told) == 1, told
    words = f"7 claims left {BEN}'s handoff because {BEN}'s device ben-xps was reported lost: "
    assert told[0]["summary"] == f"{words}{', '.join(SECTIONS[:5])} and 2 more", told[0]["summary"]
    assert "reason" not in told[0] or not told[0]["reason"], "baton's fixed words, with no reason text"

    after = caras.call("getHandoff", path={"handoffId": to_cara["id"]}).expect(200).json()
    assert after["state"] == "proposed", "the handoff stays, with the work and the context (D323)"
    assert after["context"]["current_state"]["text"] == context["current_state"]

    admin = acme.admin.api
    (entry,) = [e for e in journal(admin, type="handoff.claims_released") if e["subject"]["id"] == to_cara["id"]]
    assert (entry["payload"]["reason"], len(entry["payload"]["claims"])) == ("device_lost", 7)
    assert released_with(admin, project, [one["id"] for one in held]) == {one["id"]: "device_lost" for one in held}
    assert notices_of(acme.members["lea"].api, to_lea["id"]) == [], "Lea's handoff lost no claim"
    # The handoff's row in Cara's Inbox reads "All 7 claims released; the work and the context stay" from the claims
    # the handoff names, in their states (D356): a handoff that names none of them leaves the row nothing to count.
    if not after["claims"]:
        raise FeatureMissingError("a handoff no longer names the claims a revocation released, so its row cannot count")
    assert [one["state"] for one in after["claims"]] == ["released"] * 7, after["claims"]


@pytest.mark.criteria("AC-405")
def test_a_handoff_that_loses_its_one_claim_tells_its_receiver_in_the_singular_and_keeps_the_rest(
    acme: Acme, ben: Seat, cara: Seat
) -> None:
    project = acme.project()
    session = start_session(ben, project=project)
    held = claim(ben.api, project, ["market-sizing/france/**"], session=session)["claim"]
    item = ben.api.call("createItem", body={"project": project.id, "type": "task", "title": "FR fee sources"})
    context = {"current_state": "Sources screened up to the Banque de France's 2026 tables"}
    to_cara = proposed(
        ben,
        to_member(acme.members["cara"]),
        project=project.id,
        claims=carried([held]),
        items=[item.expect(201).json()["id"]],
        context=context,
        session=session,
    )
    ended(ben, session)

    reported_lost(ben, "stolen from the car")

    caras = acme.members["cara"].api
    (told,) = eventually(lambda: notices_of(caras, to_cara["id"]) or None, timeout=NOTICE_SECONDS, what="the notice")
    assert told["summary"] == (
        f"1 claim left {BEN}'s handoff because {BEN}'s device ben-xps was reported lost: market-sizing/france/**"
    )
    after = caras.call("getHandoff", path={"handoffId": to_cara["id"]}).expect(200).json()
    assert (after["state"], after["items"]) == ("proposed", [item.json()["id"]])
    assert after["context"]["current_state"]["text"] == context["current_state"]


@pytest.mark.criteria("AC-392")
def test_a_revoked_session_token_tells_each_member_of_the_receiving_team_once_and_leaves_her_other_session(
    acme: Acme, ana: Seat
) -> None:
    project = acme.project()
    started = ana.api.call(
        "startSession",
        body={
            "host_kind": "claude-code",
            "host_session_id": "ana-mbp-handoff",
            "hooks": "active",
            "project": project.id,
        },
    ).expect(201)
    session, secret = started.json()["session"]["id"], started.json()["session_token"]
    first = Api(acme.server_url, token=secret["token"])
    held = [claim(first, project, [section], session=session)["claim"] for section in SECTIONS[1:3]]
    other = claim(ana.api, project, ["market-sizing/spain/**"], session=start_session(ana, project=project))["claim"]
    to_team = proposed(
        ana,
        {"kind": "team", "team": acme.team_id},
        project=project.id,
        claims=carried(held),
        context={"next_steps": "finish the French and Italian sizing"},
        session=session,
    )

    acme.admin.api.call(
        "revokeToken",
        path={"tokenId": secret["token_info"]["id"]},
        body={"reason": "pasted in a public channel", "compromised": True},
    ).expect(200)

    words = f"2 claims left {ANA}'s handoff because the token of {ANA}'s session on ana-mbp was revoked: "
    receivers = ("ben", "lea", "cara")  # Payments, but the sender

    def told_all() -> dict[str, list[dict[str, Any]]] | None:
        seen = {key: notices_of(acme.members[key].api, to_team["id"]) for key in receivers}
        return seen if all(seen.values()) else None

    seen = eventually(told_all, timeout=NOTICE_SECONDS, what="each receiving member's notice")
    assert {key: [one["summary"] for one in found] for key, found in seen.items()} == {
        key: [f"{words}{', '.join(SECTIONS[1:3])}"] for key in receivers
    }
    assert notices_of(acme.members["ana"].api, to_team["id"]) == [], "the sender is not told of her own handoff"
    reasons = released_with(acme.admin.api, project, [one["id"] for one in held])
    assert reasons == {one["id"]: "token_revoked" for one in held}
    assert get_claim(ana.api, other["id"])["state"] == "granted", "her other session, with its own token, keeps it"


def parked_from(api: Api, project: Project, handoff_id: str) -> dict[str, Any]:
    live = api.call("listClaims", query={"project": project.id, "live": "true"}).expect(200).json()["items"]
    return only([one for one in live if one.get("parked_from_handoff") == handoff_id], "claim parked from the handoff")


def parked_for_cara(acme: Acme, ben: Seat, cara: Seat, project: Project) -> tuple[dict[str, Any], dict[str, Any]]:
    """Ben's session hands its claim on Market sizing/Germany to Cara, who accepts with no session live: she holds it
    parked (R35.13). Ben's claim, then Cara's parked one."""
    session = start_session(ben, project=project)
    held = claim(ben.api, project, ["market-sizing/germany/**"], session=session)["claim"]
    handoff = proposed(
        ben,
        to_member(acme.members["cara"]),
        project=project.id,
        claims=carried([held]),
        context={"next_steps": "size the German market"},
        session=session,
    )
    cara.api.call("acceptHandoff", path={"handoffId": handoff["id"]}, body={}).expect(200)
    return held, parked_from(cara.api, project, handoff["id"])


@pytest.mark.criteria("AC-393")
def test_neither_the_senders_lost_device_nor_her_own_takes_a_members_parked_claim_or_item_lock(
    acme: Acme, ben: Seat, cara: Seat, ana: Seat
) -> None:
    project = acme.project()
    work = start_session(cara, project=project)
    item = cara.api.call(
        "createItem", body={"project": project.id, "type": "task", "title": "DE fee sources", "state": "ready"}
    ).expect(201)
    lock = (
        cara.api.call("transitionItem", path={"itemId": item.json()["id"]}, body={"event": "start", "session": work})
        .expect(200)
        .json()["lock"]
    )
    ended(cara, work)
    _, parked = parked_for_cara(acme, ben, cara, project)
    try:
        held_on(acme, ben, cara, ana, project, item.json()["id"], lock, parked)
    finally:
        # Both are Cara's and outlive her devices: let them go, so no later scenario meets them.
        caras = acme.members["cara"].api
        for claim_id in (parked["id"], lock["claim"]):
            now = get_claim(caras, claim_id)
            if now["state"] == "granted":
                release(caras, claim_id, now["fencing_token"])
        assert {get_claim(caras, one)["state"] for one in (parked["id"], lock["claim"])} == {"released"}


def held_on(
    acme: Acme,
    ben: Seat,
    cara: Seat,
    ana: Seat,
    project: Project,
    item_id: str,
    lock: dict[str, Any],
    parked: dict[str, Any],
) -> None:
    assert (parked["lease_class"], parked["holder"].get("session")) == ("parked", None)

    waiter = start_session(ana, project=project)
    with kept_alive(ana, waiter):
        waiting = claim(ana.api, project, ["market-sizing/germany/**"], session=waiter, wait=True)["claim"]
        assert waiting["state"] == "waiting"

        reported_lost(ben, "left on a train")
        reported_lost(cara, "left in a taxi")

        caras = acme.members["cara"].api
        still = get_claim(caras, parked["id"])
        assert (still["state"], still["lease_class"], still["holder"].get("session")) == ("granted", "parked", None)
        assert (still["fencing_token"], still["lease_end"]["at"]) == (
            parked["fencing_token"],
            parked["lease_end"]["at"],
        )
        kept = caras.call("getItem", path={"itemId": item_id}).expect(200).json()["lock"]
        assert (kept["claim"], kept["holder"]["id"]) == (lock["claim"], acme.members["cara"].id)
        assert released_with(acme.admin.api, project, [parked["id"], lock["claim"]]) == {}
        assert get_claim(ana.api, waiting["id"])["state"] == "waiting", "Raj still waits"


@pytest.mark.criteria("AC-394")
def test_a_claim_a_lost_devices_session_adopted_is_released_and_the_waiter_granted_within_five_seconds(
    acme: Acme, ben: Seat, cara: Seat, ana: Seat
) -> None:
    project = acme.project()
    _, parked = parked_for_cara(acme, ben, cara, project)
    waiter = start_session(ana, project=project)
    with kept_alive(ana, waiter):
        waiting = claim(ana.api, project, ["market-sizing/germany/**"], session=waiter, wait=True)["claim"]
        cara.host("claude-code").start()

        def adopted() -> dict[str, Any] | None:
            live = cara.api.call("listClaims", query={"project": project.id, "live": "true"}).json()["items"]
            found = [
                one
                for one in live
                if one["resource_key"] == parked["resource_key"]
                and one["holder"]["member"]["id"] == cara.device.owner.id
            ]
            return found[0] if len(found) == 1 and found[0]["lease_class"] == "session" else None

        successor = eventually(adopted, timeout=10, what="Cara's session adopting the parked claim")

        cara.device.owner.api.call(
            "revokeDevice",
            path={"deviceId": cara.device.login.device_id},
            body={"lost": True, "reason": "left at the airport"},
        ).expect(200)
        deadline = time.monotonic() + REVOCATION_SECONDS
        eventually(
            lambda: True if get_claim(ana.api, waiting["id"])["state"] == "granted" else None,
            timeout=max(0.0, deadline - time.monotonic()),
            what="Raj's grant",
        )
        eventually(
            lambda: True if cara.api.call("getMe").status == 401 else None,
            timeout=max(0.0, deadline - time.monotonic()),
            what="the token of the lost device to fail",
        )
    assert get_claim(acme.members["cara"].api, successor["id"])["state"] == "released"
    assert released_with(acme.admin.api, project, [successor["id"]]) == {successor["id"]: "device_lost"}
    refused = cara.api.call(
        "createClaim",
        body={
            "resource": {"kind": "path", "project": project.id, "patterns": ["src/a.py"]},
            "mode": "exclusive",
            "session": successor["holder"]["session"]["id"],
            "wait": False,
        },
    )
    assert (refused.status, refused.problem) == (401, "token-revoked"), "no session of the device claims again"
