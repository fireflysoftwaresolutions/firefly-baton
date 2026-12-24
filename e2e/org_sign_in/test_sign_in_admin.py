"""What an admin does on the Sign-in page and in People before anyone signs in through the organization's provider
(R61.2, R61.3, R61.6, R61.9, R61.10; ADR 0049, ADR 0052).

Every step goes through the console's session as a person's browser holds it: Omar for Acme, Priya for Lumen
Research. Nobody here signs in through the organization's provider for real; a test sign-in goes through it and must
sign nobody in.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from e2e.harness.console import SESSION_COOKIES
from e2e.harness.postgres import BatonDatabase
from e2e.org_sign_in.conftest import Deployment
from e2e.org_sign_in.realms import EmulationRealm
from e2e.org_sign_in.txt_dns import TxtServer
from e2e.org_sign_in.world import (
    Organization,
    OrgMember,
    add_provider,
    entra_on,
    entra_settings,
    entries,
    follow_link,
    google_settings,
    provider_test,
    send_links,
    start_test,
    turn_on,
)

LUMEN_DOMAIN = "lumen-research.example"


def session_cookies(member: OrgMember) -> dict[str, str]:
    return {
        cookie.name: str(cookie.value) for cookie in member.console.client.cookies.jar if cookie.name in SESSION_COOKIES
    }


def invite(admin: OrgMember, email: str) -> Any:
    return admin.api.call("createInvitation", body={"email": email, "org_role": "member"})


def open_invitations(admin: OrgMember) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = admin.api.call("listInvitations", query={"limit": 200}).expect(200).json()["items"]
    return items


@pytest.mark.criteria("AC-373")
def test_a_test_sign_in_signs_nobody_in_and_lands_on_its_result(
    acme_org: Organization, entra_acme_realm: EmulationRealm
) -> None:
    """D346: Omar tests Acme's Entra ID and signs in at the provider as Ana; the callback records the test, keeps
    Omar's own console session, and makes nobody a member or a linked identity."""
    omar = acme_org.admin
    provider = add_provider(omar, **entra_settings(entra_acme_realm))
    members_before = acme_org.member_ids()
    ana_before = acme_org.identities("ana")
    cookies_before = session_cookies(omar)
    seen = {entry["id"] for entry in entries(omar.api)}

    started = start_test(omar, provider)
    outcome = omar.console.through_provider(
        entra_acme_realm, entra_acme_realm.person("ana@acme.example"), str(started["authorization_url"])
    )
    result = (
        omar.api.call("getIdentityProviderTest", path={"providerId": provider["id"], "testId": started["id"]})
        .expect(200)
        .json()
    )

    landing = urlsplit(outcome.landing)
    assert (landing.path, parse_qs(landing.query)) == ("/org/sign-in/tested", {"test": [started["id"]]})
    assert session_cookies(omar) == cookies_before  # the callback set no session of Ana's in Omar's browser
    assert omar.api.call("getMe").expect(200).json()["member"]["id"] == omar.id
    assert result["state"] == "passed"
    assert result["arrived"]["subject"] == entra_acme_realm.attribute("ana@acme.example", "oid")[0]
    assert result["would"] == {"link_to": None, "join": "nobody", "teams": []}
    assert acme_org.member_ids() == members_before
    assert acme_org.identities("ana") == ana_before
    added = [entry["type"] for entry in entries(omar.api) if entry["id"] not in seen]
    assert added == ["identity_provider.tested"]


def test_lumen_turns_google_workspace_on_only_after_a_passing_test(
    lumen_org: Organization, google_realm: EmulationRealm
) -> None:
    priya = lumen_org.admin
    settings = google_settings(google_realm, LUMEN_DOMAIN)
    provider = add_provider(priya, **{**settings, "client_secret": "not-the-secret-google-gave-lumen"})

    failed = provider_test(priya, provider, google_realm, "priya@lumen-research.example")
    current = priya.api.call("getIdentityProvider", path={"providerId": provider["id"]}).expect(200)
    refused = priya.api.call(
        "enableIdentityProvider",
        path={"providerId": provider["id"]},
        body={"reason": "Lumen signs in with Google"},
        if_match=current.headers.get("etag"),
    )
    priya.api.call(
        "updateIdentityProvider",
        path={"providerId": provider["id"]},
        body={"client_secret": settings["client_secret"], "reason": "the secret Google gave Lumen"},
        if_match=current.headers.get("etag"),
    ).expect(200)
    passed = provider_test(priya, provider, google_realm, "priya@lumen-research.example")
    turn_on(priya, provider, reason="Lumen signs in with Google Workspace")
    page = priya.api.call("getSignInSettings").expect(200).json()

    assert failed["state"] == "failed"
    assert [step["step"] for step in failed["steps"] if step["outcome"] == "failed"] == ["token"]
    assert (refused.status, refused.problem) == (409, "transition-not-allowed")
    assert passed["state"] == "passed"
    assert (passed["arrived"]["issuer"], passed["arrived"]["hosted_domain"]) == (google_realm.issuer, LUMEN_DOMAIN)
    assert passed["arrived"]["groups"] in (None, [])  # Google Workspace sends no groups
    assert (page["provider"]["kind"], page["provider"]["status"]) == ("google_workspace", "on")
    assert settings["client_secret"] not in str(page)


def _quiet_for_days(database: BatonDatabase, days: int) -> None:
    """Every identity's last accepted sign-in moved back by ``days`` on the database clock."""
    database.execute(
        "UPDATE baton.member_identities SET last_sign_in_at = now() - make_interval(days => $1)"
        " WHERE unlinked_at IS NULL",
        days,
    )


@pytest.mark.criteria("AC-407")
def test_a_window_preview_stops_nobody_while_the_provider_is_off(
    acme_org: Organization, entra_acme_realm: EmulationRealm, deployment: Deployment
) -> None:
    """AC-407 on the server: Acme's Entra ID is set up and tested but off; its people last signed in 10 days ago, so a
    3-day window would stop them all if the provider counted. Nothing is saved."""
    omar = acme_org.admin
    provider = add_provider(omar, **entra_settings(entra_acme_realm))
    assert provider_test(omar, provider, entra_acme_realm, "omar@acme.example")["state"] == "passed"
    before = omar.api.call("getSignInSettings").expect(200).json()["policy"]
    _quiet_for_days(deployment.database, 10)

    preview = omar.api.call("previewSignInPolicy", query={"suspend_after_days": 3}).expect(200).json()

    assert preview == {"suspend_after_days": 3, "stopped_at_once": 0, "warned_at_once": 0, "members": []}
    assert omar.api.call("getSignInSettings").expect(200).json()["policy"] == before


def test_a_members_last_identity_cannot_be_unlinked(acme_org: Organization) -> None:
    """Ana's only identity is the deployment provider's: unlinking it would leave an active member with no way in."""
    ana = acme_org.members["ana"]
    identities = acme_org.identities("ana")
    assert len(identities) == 1
    seen = {entry["id"] for entry in entries(acme_org.admin.api)}

    refused = acme_org.admin.api.call(
        "unlinkMemberIdentity",
        path={"memberId": ana.id, "identityId": identities[0]["id"]},
        body={"reason": "the end-to-end suite unlinks the only identity"},
    )

    assert (refused.status, refused.problem) == (409, "transition-not-allowed")
    assert acme_org.identities("ana") == identities
    assert ana.api.call("getMe").expect(200).json()["member"]["id"] == ana.id
    assert [e for e in entries(acme_org.admin.api) if e["id"] not in seen and e["type"].startswith("member.")] == []


@pytest.mark.criteria("AC-396")
def test_an_invitation_to_an_active_members_email_invites_nobody(acme_org: Organization) -> None:
    omar = acme_org.admin

    taken = invite(omar, " Lea@ACME.example ")
    open_after_refusal = open_invitations(omar)
    nora = invite(omar, "nora.kim@acme.example")

    assert (taken.status, taken.problem) == (409, "already-member")
    assert taken.json()["detail"] == (
        "Lea Park is already a member of Acme. Send them a link from Organization > Sign-in to move their sign-in."
    )  # the words Omar reads
    assert open_after_refusal == []
    assert nora.status == 201, nora.body
    assert [item["email"] for item in open_invitations(omar)] == ["nora.kim@acme.example"]


@pytest.mark.criteria("AC-402")
def test_an_invitation_to_a_deactivated_members_email_points_to_reactivation(acme_org: Organization) -> None:
    omar = acme_org.admin
    ben = acme_org.members["ben"]
    omar.api.call(
        "deactivateMember", path={"memberId": ben.id}, body={"reason": "Ben left Acme at the end of October"}
    ).expect(200)

    taken = invite(omar, " Ben@ACME.example ")

    assert (taken.status, taken.problem) == (409, "already-member")
    assert open_invitations(omar) == []
    assert taken.body["detail"] == (
        "Ben Okafor is a deactivated member of Acme. Reactivate them in People, then send them a link from "
        "Organization > Sign-in."
    )


@pytest.mark.criteria("AC-386")
def test_a_test_by_a_linked_identity_names_its_member_and_links_nothing(
    acme_org: Organization, entra_acme_realm: EmulationRealm, dns: TxtServer
) -> None:
    """D320: Omar followed his link, so his member is linked to his Entra ID subject; a test sign-in on the live
    settings with that identity names the member Omar Haddad, no way to join and no team, and changes nothing."""
    entra_on(acme_org, entra_acme_realm, dns)
    if not follow_link(acme_org, "omar", send_links(acme_org, "omar")["omar"], entra_acme_realm).signed_in:
        raise AssertionError("Omar could not move to Entra ID with his link")
    omar = acme_org.admin
    provider = omar.api.call("getSignInSettings").expect(200).json()["provider"]
    members_before, links_before = acme_org.member_ids(), acme_org.links_of("omar")
    seen = {entry["id"] for entry in entries(omar.api)}

    result = provider_test(omar, provider, entra_acme_realm, omar.person.email)

    assert result["state"] == "passed"
    assert result["would"] == {
        "link_to": {"id": omar.id, "display_name": "Omar Haddad"},
        "join": None,
        "teams": [],
    }
    assert (acme_org.member_ids(), acme_org.links_of("omar")) == (members_before, links_before)
    added = [entry["type"] for entry in entries(omar.api) if entry["id"] not in seen]
    assert "member.identity_linked" not in added, added
    assert added == ["identity_provider.tested"]
