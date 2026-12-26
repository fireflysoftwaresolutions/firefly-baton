"""Who joins through the organization's provider, and why a member's verified email never makes a second member
(R61.1, R61.3, R61.6, R61.9, R61.10; ADR 0052 decision 3, D342, D352).

Acme's Entra ID is on with ``acme.example`` verified. The tenant holds a second identity with Lea's email,
``lea.park@acme.example``: another subject, the email lea@acme.example, verified (``xms_edov``). It is the person who
comes back with a new account, or someone who should not become Lea.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from baton_protocol.ids import decode
from e2e.org_sign_in.conftest import Deployment
from e2e.org_sign_in.realms import EmulationRealm
from e2e.org_sign_in.txt_dns import TxtServer
from e2e.org_sign_in.world import (
    HISTORY_REASON,
    Organization,
    OrgMember,
    entra_on,
    entries,
    follow_link,
    provider_on_for,
    provider_test,
    quiet_for,
    send_links,
    set_domain_join,
)

SECOND_LEA = "lea.park@acme.example"
LINK_NOTICE = (
    "An Entra ID identity with Lea Park's email tried to join Acme. If it is theirs, send them a link from "
    "Organization > Sign-in."
)


def notices(admin: OrgMember) -> list[str]:
    page = admin.api.call("listInbox", query={"kind": "notice", "limit": 200}).expect(200).json()
    return [str(item["summary"]) for item in page["items"]]


def linked(organization: Organization, key: str, realm: EmulationRealm) -> None:
    if not follow_link(organization, key, send_links(organization, key)[key], realm).signed_in:
        raise AssertionError(f"{key} could not move to {realm.name} with a link")


@pytest.mark.criteria("AC-377")
def test_an_invited_person_joins_through_entra_id_and_the_invitation_is_used(
    acme_org: Organization, entra_acme_realm: EmulationRealm, dns: TxtServer
) -> None:
    entra_on(acme_org, entra_acme_realm, dns)
    omar = acme_org.admin
    invitation = (
        omar.api.call("createInvitation", body={"email": "nora.kim@acme.example", "org_role": "member"})
        .expect(201)
        .json()
    )

    outcome, nora = acme_org.sign_in(entra_acme_realm, "nora.kim@acme.example", route="email")

    assert outcome.signed_in, outcome.landing
    me = nora.api.call("getMe").expect(200).json()["member"]
    assert (me["display_name"], me["org_role"]) == ("Nora Kim", "member")
    joined = [
        entry for entry in entries(omar.api, member=me["id"], reason=HISTORY_REASON) if entry["type"] == "member.joined"
    ]
    assert [entry["payload"]["via"] for entry in joined] == ["invitation"]
    still_open = omar.api.call("listInvitations", query={"limit": 200}).expect(200).json()["items"]
    assert invitation["id"] not in {item["id"] for item in still_open}
    identities = omar.api.call("listMemberIdentities", path={"memberId": me["id"]}).expect(200).json()["items"]
    assert [(item["issuer"], item["subject"]) for item in identities] == [
        (entra_acme_realm.issuer, entra_acme_realm.attribute("nora.kim@acme.example", "oid")[0])
    ]


@pytest.mark.criteria("AC-428")
def test_a_withdrawn_invitation_lets_nobody_join_and_is_journaled_once_without_its_email(
    acme_org: Organization, entra_acme_realm: EmulationRealm, dns: TxtServer
) -> None:
    """R9.11, D455: with domain joining off, Omar withdraws Nora's invitation before she joins; her first sign-in
    joins nothing and lands on the sign-in page's invitation-required problem for Acme, whose words ("Ask an Acme
    admin for an invitation.") the console's sign-in spec reads; one ``member.invitation_withdrawn`` entry names Omar
    and the invitation and holds no email."""
    entra_on(acme_org, entra_acme_realm, dns)
    omar = acme_org.admin
    invitation = (
        omar.api.call("createInvitation", body={"email": "nora.kim@acme.example", "org_role": "member"})
        .expect(201)
        .json()
    )
    members_before = acme_org.member_ids()

    omar.api.call("deleteInvitation", path={"invitationId": invitation["id"]}).expect(204)
    outcome, _ = acme_org.sign_in(entra_acme_realm, "nora.kim@acme.example", route="email")

    assert (outcome.signed_in, outcome.problem) == (False, "invitation-required")
    assert "org=acme" in outcome.landing
    assert acme_org.member_ids() == members_before
    withdrawn = [entry for entry in entries(omar.api) if entry["type"] == "member.invitation_withdrawn"]
    assert [(entry["subject"]["id"], entry["attribution"]["member"]["id"]) for entry in withdrawn] == [
        (invitation["id"], omar.id)
    ]
    assert "nora" not in json.dumps(withdrawn[0]).lower()


@pytest.mark.criteria("AC-395")
def test_an_identity_with_a_members_email_joins_nobody_and_is_pointed_to_a_link(
    acme_org: Organization, entra_acme_realm: EmulationRealm, dns: TxtServer
) -> None:
    """OQ-124: with domain joining on, the second identity would join as a new member with Lea's email; it joins
    nobody, twice, and the admins hear of it once that day. The day boundary (a second notice the next day) is a
    database-clock rule the server's own tests prove."""
    entra_on(acme_org, entra_acme_realm, dns)
    linked(acme_org, "lea", entra_acme_realm)
    set_domain_join(acme_org, "acme.example", join=True)
    lea = acme_org.members["lea"]
    omar = acme_org.admin
    members_before = acme_org.member_ids()
    lea_before = acme_org.identities("lea")
    seen = {entry["id"] for entry in entries(omar.api)}

    first, _ = acme_org.sign_in(entra_acme_realm, SECOND_LEA, route="email")
    second, _ = acme_org.sign_in(entra_acme_realm, SECOND_LEA, route="email")

    assert (first.signed_in, first.problem) == (False, "link-required")
    assert (second.signed_in, second.problem) == (False, "link-required")
    assert acme_org.member_ids() == members_before  # one member holds lea@acme.example, as before
    assert acme_org.identities("lea") == lea_before
    refused = [entry for entry in entries(omar.api) if entry["id"] not in seen and entry["type"] == "sign_in.refused"]
    assert [(entry["payload"]["reason"], entry["payload"].get("member")) for entry in refused] == [
        ("email_of_member", str(decode(lea.id, "mbr")))
    ] * 2
    second_subject = entra_acme_realm.attribute(SECOND_LEA, "oid")[0]
    for entry in refused:
        recorded = json.dumps(entry)
        assert "lea@acme.example" not in recorded
        assert second_subject not in recorded
        assert entra_acme_realm.issuer not in recorded
        assert "eyJ" not in recorded  # no token
    assert notices(omar).count(LINK_NOTICE) == 1


@pytest.mark.criteria("AC-397")
def test_a_test_by_an_unlinked_identity_with_a_members_email_says_the_sign_in_would_be_refused(
    acme_org: Organization, entra_acme_realm: EmulationRealm, dns: TxtServer
) -> None:
    entra_on(acme_org, entra_acme_realm, dns)
    set_domain_join(acme_org, "acme.example", join=True)
    omar = acme_org.admin
    members_before = acme_org.member_ids()
    omar_before = acme_org.identities("omar")
    provider = omar.api.call("getSignInSettings").expect(200).json()["provider"]

    result = provider_test(omar, provider, entra_acme_realm, "omar@acme.example")

    assert result["state"] == "passed"
    assert result["would"] == {"link_to": None, "join": "link_required", "teams": []}
    assert acme_org.identities("omar") == omar_before
    assert acme_org.member_ids() == members_before


@pytest.mark.criteria("AC-398")
def test_a_shorter_window_preview_names_whom_it_stops_and_saves_nothing(
    acme_org: Organization, entra_acme_realm: EmulationRealm, dns: TxtServer, deployment: Deployment
) -> None:
    """With a 14-day window, Ben last signed in through Entra ID 7 days ago, Ana 4 days ago, Lea 2 days ago and Omar
    now: a 3-day window stops Ben and Ana at once and warns Lea, whose deadline is within 2 days. The provider was
    turned on minutes ago, so the scenario moves the turn on back too, as 20 days of being on would leave it."""
    entra_on(acme_org, entra_acme_realm, dns)
    for key in ("ben", "ana", "lea"):
        linked(acme_org, key, entra_acme_realm)
    omar = acme_org.admin
    settings = omar.api.call("getSignInSettings").expect(200)
    omar.api.call(
        "putSignInPolicy",
        body={"required": False, "break_glass_admins": [], "suspend_after_days": 14, "reason": "two weeks to sign in"},
        if_match=settings.headers.get("etag"),
    ).expect(200)
    provider_on_for(deployment.database, days=20)
    for key, hours in (("ben", 7 * 24), ("ana", 4 * 24), ("lea", 2 * 24)):
        quiet_for(deployment.database, acme_org.members[key], hours=hours)
    ben = acme_org.members["ben"]

    preview: dict[str, Any] = omar.api.call("previewSignInPolicy", query={"suspend_after_days": 3}).expect(200).json()

    assert (preview["stopped_at_once"], preview["warned_at_once"]) == (2, 1)
    assert [member["display_name"] for member in preview["members"]] == ["Ana Ruiz", "Ben Okafor"]
    assert omar.api.call("getSignInSettings").expect(200).json()["policy"]["suspend_after_days"] == 14
    assert ben.api.call("getMe").status == 200  # nothing is suspended by a preview


def test_an_unlinked_identity_no_longer_reaches_its_member(
    acme_org: Organization, entra_acme_realm: EmulationRealm, dns: TxtServer
) -> None:
    """Ana moved to Entra ID with her link; Omar unlinks that identity with a reason. Her deployment identity stays,
    and a sign-in through Entra ID as her account reaches no member (domain joining is off)."""
    entra_on(acme_org, entra_acme_realm, dns)
    linked(acme_org, "ana", entra_acme_realm)
    ana = acme_org.members["ana"]
    omar = acme_org.admin
    through_entra = [item for item in acme_org.identities("ana") if item["issuer"] == entra_acme_realm.issuer]
    assert len(through_entra) == 1
    seen = {entry["id"] for entry in entries(omar.api)}

    omar.api.call(
        "unlinkMemberIdentity",
        path={"memberId": ana.id, "identityId": through_entra[0]["id"]},
        body={"reason": "Ana's Entra ID account was linked by mistake"},
    ).expect(204)
    again, _ = acme_org.sign_in(entra_acme_realm, "ana@acme.example", route="email")

    assert [item["issuer"] for item in acme_org.identities("ana")] == [acme_org.operator.issuer]
    assert not again.signed_in
    assert again.problem is not None
    unlinked = [e for e in entries(omar.api) if e["id"] not in seen and e["type"] == "member.identity_unlinked"]
    assert [entry["payload"]["reason"] for entry in unlinked] == ["admin"]
    assert [text["text"]["text"] for text in unlinked[0]["texts"] if text.get("text")] == [
        "Ana's Entra ID account was linked by mistake"
    ]
