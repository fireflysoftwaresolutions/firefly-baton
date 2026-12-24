"""An erasure is approved only for a deactivated member, so an organization's last admin is never erased (R9.10,
UC-22, D579, D584), end to end in an Acme of its own (``organizations.py``): Lea Park is its only active admin, and
deactivating and erasing Ben Okafor would take a member the shared Acme's scenarios need.
"""

from __future__ import annotations

import json
from collections.abc import Iterator

import pytest

from baton_protocol.ids import decode
from e2e.harness.api import Answer
from e2e.harness.keycloak import ConsoleRealm, Keycloak
from e2e.harness.server import ServerSettings, run_job
from e2e.harness.waiting import eventually
from e2e.harness.world import Acme
from e2e.scenarios.organizations import SmallOrganization, small_organization


@pytest.fixture
def lea_and_ben(
    acme: Acme, baton_settings: ServerSettings, keycloak_server: Keycloak, console_realm: ConsoleRealm
) -> Iterator[SmallOrganization]:
    world = small_organization(
        baton_settings,
        keycloak_server,
        console_realm.name,
        {"lea": ("Lea Park", "admin"), "ben": ("Ben Okafor", "member")},
        first_admin="lea",
    )
    yield world
    for console in world.consoles.values():
        console.client.close()


def own_erasure(world: SmallOrganization, key: str) -> str:
    asked = world.api(key).call("createDataRequest", body={"kind": "erasure", "reason": "Please erase my data"})
    return str(asked.expect(201, 202).json()["id"])


def status_of(world: SmallOrganization, key: str) -> str:
    member = world.api("lea").call("getMember", path={"memberId": world.member_ids[key]}).expect(200).json()
    return str(member["status"])


@pytest.mark.criteria("AC-451")
def test_an_erasure_is_approved_only_for_a_deactivated_member_and_the_last_admin_is_never_erased(
    lea_and_ben: SmallOrganization, baton_settings: ServerSettings
) -> None:
    world, lea = lea_and_ben, lea_and_ben.api("lea")
    leas, bens = own_erasure(world, "lea"), own_erasure(world, "ben")

    def approve(request: str) -> Answer:
        return lea.call("approveDataRequest", path={"dataRequestId": request}, body={"approve": True})

    for request in (leas, bens):
        refused = approve(request)
        assert (refused.status, refused.problem) == (409, "transition-not-allowed"), request
        assert "Deactivate the member first" in refused.json()["detail"]
        assert lea.call("getDataRequest", path={"dataRequestId": request}).expect(200).json()["state"] == "requested"
    assert (status_of(world, "lea"), status_of(world, "ben")) == ("active", "active")

    lea.call(
        "deactivateMember",
        path={"memberId": world.member_ids["ben"]},
        body={"successor": world.member_ids["lea"], "reason": "Ben asked to leave Acme and be erased"},
    ).expect(200)
    approve(bens).expect(200)
    back = lea.call("reactivateMember", path={"memberId": world.member_ids["ben"]})
    assert (back.status, back.problem) == (409, "transition-not-allowed")
    assert bens in back.json()["detail"]
    assert status_of(world, "ben") == "deactivated"

    run_job(baton_settings, "DataRequestJobs.run")
    eventually(lambda: True if world.journal("lea", "member.erased") else None, timeout=60, what="Ben's erasure to run")
    erased = world.journal("lea", "member.erased")
    named = json.dumps(erased)

    def mentioned(key: str) -> bool:
        return world.member_ids[key] in named or str(decode(world.member_ids[key], "mbr")) in named

    assert len(erased) == 1
    assert mentioned("ben")  # the entry's subject: the member erased, by id only
    assert not mentioned("lea")
    assert status_of(world, "lea") == "active"
    assert lea.call("getMe").expect(200).json()["member"]["org_role"] == "admin"
