"""Reads as of a past moment (R51.1, R51.3, ADR 0036): a claim that was live then, and an item that did not exist yet.

The criterion's "yesterday 12:00" is a moment of this scenario, on the server's clock: Ana's claim is live at it and
released after it, and T-9 is created after it.
"""

from __future__ import annotations

from datetime import datetime

import pytest

from e2e.harness.waiting import eventually
from e2e.harness.world import Acme, Seat
from e2e.scenarios.steps import claim, release, start_session


def server_now(acme: Acme) -> datetime:
    return datetime.fromisoformat(acme.admin.api.call("getMeta").expect(200).json()["time"].replace("Z", "+00:00"))


def after(acme: Acme, moment: datetime) -> None:
    """Wait for the server's clock to pass ``moment`` by a second: what happens next is after it."""
    eventually(
        lambda: True if (server_now(acme) - moment).total_seconds() > 1 else None,
        timeout=5,
        interval=0.2,
        what="the server's clock to pass the moment",
    )


@pytest.mark.criteria("AC-232")
def test_lea_reads_anas_claim_as_of_a_moment_it_was_live_and_an_item_made_later_as_not_existing_then(
    acme: Acme, ana: Seat
) -> None:
    project, lea = acme.project(), acme.members["lea"]
    held = claim(ana.api, project, ["src/api/**"], session=start_session(ana, project=project))["claim"]
    after(acme, datetime.fromisoformat(held["granted_at"].replace("Z", "+00:00")))
    noon = server_now(acme)
    at_noon = lea.api.call("listClaims", query={"project": project.id, "live": "true", "limit": 1}).expect(200)
    head_at_noon = int(at_noon.headers["baton-journal-position"])
    after(acme, noon)
    release(ana.api, held["id"], held["fencing_token"])
    since = lea.api.call("listClaims", query={"project": project.id, "live": "true", "limit": 1}).expect(200)
    head_after_release = int(since.headers["baton-journal-position"])
    item = (
        lea.api.call("createItem", body={"project": project.id, "type": "bug", "title": "T-9 refunds round down"})
        .expect(201)
        .json()
    )
    moment = noon.isoformat().replace("+00:00", "Z")

    then = lea.api.call("listClaims", query={"project": project.id, "as_of": moment, "limit": 200}).expect(200)
    states = {one["id"]: one["state"] for one in then.json()["items"]}
    assert states.get(held["id"]) == "granted", "Ana's claim was live then"
    reflected = int(then.headers["baton-journal-position"])
    # As of noon, the answer reflects no write after noon: not the release, which a read after it sees.
    assert reflected <= head_at_noon < head_after_release, (reflected, head_at_noon, head_after_release)
    now = lea.api.call("listClaims", query={"project": project.id, "live": "true", "limit": 200}).expect(200)
    assert held["id"] not in [one["id"] for one in now.json()["items"]], "and is not live now"

    before = lea.api.call("getItem", path={"itemId": item["id"]}, query={"as_of": moment})
    assert (before.status, before.problem) == (404, "not-found"), before.body
    assert datetime.fromisoformat(before.json()["did_not_exist_as_of"].replace("Z", "+00:00")) <= noon
