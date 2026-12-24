"""A person who comes back with a new identity: a deactivated member's email never makes a second member, an erased
member's email blocks nobody (R61.1, R61.3, R61.6; ADR 0052 decision 3, D352, D353, D357).

Acme's Entra ID is on with ``acme.example`` verified and domain joining on. Lea Park moved to it with her link, so her
member is linked to her Entra ID subject; then she left Acme and Omar deactivated her. The tenant holds a second
identity with her email, ``lea.park@acme.example`` (another subject, the email lea@acme.example, verified): the new
account she comes back with. The requirement's Raj Mehta is Lea here; the rule is the same.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from baton_protocol.ids import decode
from e2e.harness.server import run_job
from e2e.harness.waiting import eventually
from e2e.org_sign_in.conftest import Deployment
from e2e.org_sign_in.realms import EmulationRealm
from e2e.org_sign_in.txt_dns import TxtServer
from e2e.org_sign_in.world import (
    Organization,
    OrgConsole,
    OrgMember,
    account_of,
    entra_on,
    entries,
    follow_link,
    provider_test,
    send_links,
    set_domain_join,
)

SECOND_LEA = "lea.park@acme.example"
DEACTIVATED_NOTICE = (
    "An Entra ID identity with Lea Park's email tried to join Acme. Lea Park is deactivated: if it is theirs, "
    "reactivate them in People, then send them a link from Organization > Sign-in."
)
ACTIVE_NOTICE = (
    "An Entra ID identity with Lea Park's email tried to join Acme. If it is theirs, send them a link from "
    "Organization > Sign-in."
)
ERASURE_SECONDS = 120  # the data request job runs every 30 seconds


def notices(admin: OrgMember) -> list[str]:
    page = admin.api.call("listInbox", query={"kind": "notice", "limit": 200}).expect(200).json()
    return [str(item["summary"]) for item in page["items"]]


def member_status(organization: Organization, member_id: str) -> str:
    member = organization.admin.api.call("getMember", path={"memberId": member_id}).expect(200).json()
    return str(member["status"])


def lea_left_acme(organization: Organization, realm: EmulationRealm, dns: TxtServer) -> OrgMember:
    """Entra ID on, Lea linked to it with her link, domain joining on, then Lea deactivated (Omar takes her work)."""
    entra_on(organization, realm, dns)
    if not follow_link(organization, "lea", send_links(organization, "lea")["lea"], realm).signed_in:
        raise AssertionError("Lea could not move to Entra ID with her link")
    set_domain_join(organization, "acme.example", join=True)
    lea = organization.members["lea"]
    omar = organization.admin
    omar.api.call(
        "deactivateMember",
        path={"memberId": lea.id},
        body={"successor": omar.id, "reason": "Lea left Acme at the end of October"},
    ).expect(200)
    return lea


@pytest.mark.criteria("AC-401")
def test_a_returning_person_whose_old_member_is_deactivated_joins_nobody_until_reactivated_and_linked(
    acme_org: Organization, entra_acme_realm: EmulationRealm, dns: TxtServer
) -> None:
    lea = lea_left_acme(acme_org, entra_acme_realm, dns)
    omar = acme_org.admin
    members_before = acme_org.member_ids()
    seen = {entry["id"] for entry in entries(omar.api)}

    refused, _ = acme_org.sign_in(entra_acme_realm, SECOND_LEA, route="email")

    assert (refused.signed_in, refused.problem) == (False, "link-required")
    assert acme_org.member_ids() == members_before
    assert member_status(acme_org, lea.id) == "deactivated"
    journaled = [entry for entry in entries(omar.api) if entry["id"] not in seen and entry["type"] == "sign_in.refused"]
    assert [(entry["payload"]["reason"], entry["payload"]["member"]) for entry in journaled] == [
        ("email_of_member", str(decode(lea.id, "mbr")))
    ]
    recorded = json.dumps(journaled[0])
    for personal in ("lea@acme.example", entra_acme_realm.attribute(SECOND_LEA, "oid")[0], entra_acme_realm.issuer):
        assert personal not in recorded
    assert notices(omar).count(DEACTIVATED_NOTICE) == 1

    omar.api.call("reactivateMember", path={"memberId": lea.id}).expect(200)
    back = follow_link(acme_org, "lea", send_links(acme_org, "lea")["lea"], entra_acme_realm, as_username=SECOND_LEA)

    assert back.signed_in, back.landing
    me = acme_org.members["lea"].api.call("getMe").expect(200).json()["member"]
    assert (me["id"], me["status"]) == (lea.id, "active")
    # D458: the link reached a member still linked to her old subject; she holds both until Omar unlinks the old one.
    old_subject = entra_acme_realm.attribute(account_of(entra_acme_realm, lea.person.email), "oid")[0]
    second_subject = entra_acme_realm.attribute(SECOND_LEA, "oid")[0]
    through_entra = {
        item["subject"]: item for item in acme_org.identities("lea") if item["issuer"] == entra_acme_realm.issuer
    }
    assert set(through_entra) == {old_subject, second_subject}
    omar.api.call(
        "unlinkMemberIdentity",
        path={"memberId": lea.id, "identityId": through_entra[old_subject]["id"]},
        body={"reason": "Lea's old Entra ID account is closed"},
    ).expect(204)
    left = [item["subject"] for item in acme_org.identities("lea") if item["issuer"] == entra_acme_realm.issuer]
    assert left == [second_subject]


@pytest.mark.criteria("AC-403")
def test_a_test_by_an_identity_with_a_deactivated_members_email_says_the_sign_in_would_be_refused(
    acme_org: Organization, entra_acme_realm: EmulationRealm, dns: TxtServer
) -> None:
    lea = lea_left_acme(acme_org, entra_acme_realm, dns)
    omar = acme_org.admin
    members_before = acme_org.member_ids()
    lea_links_before = acme_org.links_of("lea")
    provider = omar.api.call("getSignInSettings").expect(200).json()["provider"]

    result = provider_test(omar, provider, entra_acme_realm, SECOND_LEA)

    assert result["state"] == "passed"
    # D352: not "domain", though acme.example is verified and joining is on.
    assert result["would"] == {"link_to": None, "join": "link_required", "teams": []}
    assert member_status(acme_org, lea.id) == "deactivated"
    assert acme_org.links_of("lea") == lea_links_before
    assert acme_org.member_ids() == members_before


def _erased(organization: Organization, member_id: str) -> dict[str, Any]:
    """Omar asks for the member's erasure and approves it; the data request job runs it within a minute."""
    api = organization.admin.api
    request = (
        api.call(
            "createDataRequest",
            body={"kind": "erasure", "member": member_id, "reason": "Cara asked Acme to erase her data"},
        )
        .expect(201)
        .json()
    )
    api.call("approveDataRequest", path={"dataRequestId": request["id"]}, body={"approve": True}).expect(200)

    def finished() -> dict[str, Any] | None:
        state: dict[str, Any] = api.call("getDataRequest", path={"dataRequestId": request["id"]}).expect(200).json()
        return state if state["state"] in {"completed", "refused"} else None

    return eventually(finished, timeout=ERASURE_SECONDS, what=f"the erasure of {member_id}", interval=1.0)


@pytest.mark.criteria("AC-404")
def test_an_erased_members_email_does_not_block_a_join(
    acme_org: Organization, entra_acme_realm: EmulationRealm, dns: TxtServer
) -> None:
    """Cara was a member of Acme through the deployment provider and was erased; a new Entra ID identity with her
    email joins through the verified domain as a new member, and nobody is told."""
    omar = acme_org.admin
    omar.api.call("createInvitation", body={"email": "cara@acme.example", "org_role": "member"}).expect(201)
    cara_console = OrgConsole(acme_org.server_url)
    assert cara_console.sign_in(acme_org.operator, acme_org.operator.person("cara")).signed_in
    former = str(cara_console.api.call("getMe").expect(200).json()["member"]["id"])
    cara_console.close()
    omar.api.call(
        "deactivateMember", path={"memberId": former}, body={"successor": omar.id, "reason": "Cara left Acme"}
    ).expect(200)
    assert _erased(acme_org, former)["state"] == "completed"
    entra_on(acme_org, entra_acme_realm, dns)
    set_domain_join(acme_org, "acme.example", join=True)
    members_before = acme_org.member_ids()
    notices_before = notices(omar)

    joined, console = acme_org.sign_in(entra_acme_realm, "cara@acme.example", route="email")

    assert joined.signed_in, joined.landing
    me = console.api.call("getMe").expect(200).json()["member"]
    assert me["id"] != former
    assert acme_org.member_ids() == members_before | {me["id"]}
    assert notices(omar) == notices_before
    record = omar.api.call("getMember", path={"memberId": former}).expect(200).json()
    assert record["status"] == "erased"
    assert record["display_name"].startswith("former member ")  # the pseudonym erasure gives, never her name


def refusals_of(organization: Organization, seen: set[str]) -> list[dict[str, Any]]:
    """The ``sign_in.refused`` entries the organization's journal took since ``seen``."""
    return [e for e in entries(organization.admin.api) if e["id"] not in seen and e["type"] == "sign_in.refused"]


def a_day_later(deployment: Deployment) -> None:
    """The admins' once-a-day marks are a day older: what a night leaves (D460). The marks hold a UTC day of database
    time, which a scenario cannot advance, so the day of each moves back one, as the next morning would see them."""
    moved = deployment.database.execute("UPDATE baton.sign_in_notices_sent SET day = day - 1")
    assert moved not in {"UPDATE 0", None}, "no notice mark to move: the notice was never marked"


@pytest.mark.criteria("AC-395")
def test_the_email_of_member_notice_is_sent_once_a_day_across_a_server_restart(
    acme_org: Organization, entra_acme_realm: EmulationRealm, dns: TxtServer, deployment: Deployment
) -> None:
    """AC-395 (D460, D474): Lea's email signs in with another identity at 09:00, the service restarts, and it signs in
    again at 15:00 and the next morning. Every sign-in is refused and journaled; every admin has one notice on the
    first day, the restart notwithstanding, and one more on the next. A deployment runs several replicas and restarts
    them: the restart stands in for the second replica (same database, a new process)."""
    entra_on(acme_org, entra_acme_realm, dns)
    if not follow_link(acme_org, "lea", send_links(acme_org, "lea")["lea"], entra_acme_realm).signed_in:
        raise AssertionError("Lea could not move to Entra ID with her link")
    set_domain_join(acme_org, "acme.example", join=True)
    omar, lea = acme_org.admin, acme_org.members["lea"]
    members_before = acme_org.member_ids()
    seen = {entry["id"] for entry in entries(omar.api)}

    morning, _ = acme_org.sign_in(entra_acme_realm, SECOND_LEA, route="email")
    deployment.server.stop()
    deployment.server.start()
    afternoon, _ = acme_org.sign_in(entra_acme_realm, SECOND_LEA, route="email")
    first_day = notices(omar).count(ACTIVE_NOTICE)
    a_day_later(deployment)
    next_day, _ = acme_org.sign_in(entra_acme_realm, SECOND_LEA, route="email")

    outcomes = [(outcome.signed_in, outcome.problem) for outcome in (morning, afternoon, next_day)]
    assert outcomes == [(False, "link-required")] * 3
    assert acme_org.member_ids() == members_before
    refused = refusals_of(acme_org, seen)
    lea_member = str(decode(lea.id, "mbr"))
    assert [(entry["payload"]["reason"], entry["payload"]["member"]) for entry in refused] == [
        ("email_of_member", lea_member)
    ] * 3
    recorded = json.dumps(refused)
    for personal in ("lea@acme.example", entra_acme_realm.attribute(SECOND_LEA, "oid")[0], entra_acme_realm.issuer):
        assert personal not in recorded
    assert (first_day, notices(omar).count(ACTIVE_NOTICE)) == (1, 2)


def test_an_unfollowed_link_expires_after_seven_days_and_opens_no_more(
    acme_org: Organization, entra_acme_realm: EmulationRealm, dns: TxtServer, deployment: Deployment
) -> None:
    """R61.9: a link lasts 7 days. Ana's link is 7 days old when the hourly sign-in job runs (``baton-server job run
    SignInHourly.run``, as the scheduler would at the hour): the job journals ``identity_link.expired`` for it and no
    other, the link reads expired, and Ana can no longer start it."""
    entra_on(acme_org, entra_acme_realm, dns)
    links = send_links(acme_org, "ana", "ben")
    anas_link = str(decode(str(links["ana"]["id"]), "lnk"))
    deployment.database.change_by_hand(
        "UPDATE baton.identity_links SET expires_at = now() - make_interval(mins => 1) WHERE id = $1::uuid", anas_link
    )
    seen = {entry["id"] for entry in entries(acme_org.admin.api)}

    run_job(deployment.settings, "SignInHourly.run")

    expired = [e for e in entries(acme_org.admin.api) if e["id"] not in seen and e["type"] == "identity_link.expired"]
    assert [entry["subject"]["id"] for entry in expired] == [anas_link]  # the journal names the link by its uuid
    ana = acme_org.members["ana"]
    console = OrgConsole(acme_org.server_url)
    assert console.sign_in(acme_org.operator, ana.person, link=str(links["ana"]["id"])).signed_in
    started = console.api.call("startMyIdentityLink", path={"linkId": str(links["ana"]["id"])})
    assert started.status == 409
