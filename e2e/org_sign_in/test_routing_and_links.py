"""Who signs in where, and how an existing member moves to the organization's provider (R61.6, R61.9; ADR 0049
decisions 3 and 4).

The sign-in page asks for an email: a verified domain of an organization whose provider is on sends it to that
provider, anything else to the deployment provider. An existing member moves by following a link: signed in the old
way, then through the provider, which records that identity on their member.
"""

from __future__ import annotations

import pytest

from e2e.org_sign_in.realms import EmulationRealm
from e2e.org_sign_in.txt_dns import TxtServer
from e2e.org_sign_in.world import Organization, entra_on, follow_link, routed_to, send_links


@pytest.mark.criteria("AC-375")
def test_sign_in_follows_the_emails_domain_and_lands_on_the_linked_member(
    acme_org: Organization,
    lumen_org: Organization,
    entra_acme_realm: EmulationRealm,
    operator_realm: EmulationRealm,
    dns: TxtServer,
) -> None:
    entra_on(acme_org, entra_acme_realm, dns)
    lea = acme_org.members["lea"]
    linked = follow_link(acme_org, "lea", send_links(acme_org, "lea")["lea"], entra_acme_realm)
    assert linked.signed_in, linked.landing

    outcome, console = acme_org.sign_in(entra_acme_realm, "lea@acme.example", route="email")
    priya_goes_to = routed_to(lumen_org.server_url, login_hint="priya@lumen-research.example")

    assert outcome.provider_url.startswith(f"{entra_acme_realm.issuer}/")
    assert outcome.signed_in, outcome.landing
    me = console.api.call("getMe").expect(200).json()["member"]
    assert (me["id"], me["display_name"]) == (lea.id, "Lea Park")
    assert priya_goes_to.startswith(f"{operator_realm.issuer}/")  # Lumen has no provider on


def test_a_link_moves_a_member_once_with_their_member_record(
    acme_org: Organization, entra_acme_realm: EmulationRealm, dns: TxtServer
) -> None:
    """R61.9: the identity is recorded on Ana's member, the link is used, and a second use is refused."""
    entra_on(acme_org, entra_acme_realm, dns)
    ana = acme_org.members["ana"]
    link = send_links(acme_org, "ana")["ana"]

    moved = follow_link(acme_org, "ana", link, entra_acme_realm)
    again = acme_org.members["ana"].api.call("startMyIdentityLink", path={"linkId": link["id"]})

    assert moved.signed_in, moved.landing
    assert acme_org.members["ana"].api.call("getMe").expect(200).json()["member"]["id"] == ana.id
    through_entra = [item for item in acme_org.identities("ana") if item["issuer"] == entra_acme_realm.issuer]
    assert [(item["subject"], item["linked_via"]) for item in through_entra] == [
        (entra_acme_realm.attribute("ana@acme.example", "oid")[0], "link")
    ]
    assert again.status == 409
    states = {item["id"]: item["state"] for item in _links(acme_org)}
    assert states[link["id"]] == "used"


def test_an_identity_linked_to_another_member_is_refused(
    acme_org: Organization, entra_acme_realm: EmulationRealm, dns: TxtServer
) -> None:
    """D296: Ben follows his link but signs in at Entra ID as Ana, whose identity is linked to her member already."""
    entra_on(acme_org, entra_acme_realm, dns)
    links = send_links(acme_org, "ana", "ben")
    assert follow_link(acme_org, "ana", links["ana"], entra_acme_realm).signed_in
    ben_before = acme_org.links_of("ben")

    taken = follow_link(acme_org, "ben", links["ben"], entra_acme_realm, as_username="ana@acme.example")

    assert (taken.signed_in, taken.problem) == (False, "transition-not-allowed")
    assert acme_org.links_of("ben") == ben_before  # his old-way sign-in only moved last_sign_in_at
    assert {item["id"]: item["state"] for item in _links(acme_org)}[links["ben"]["id"]] == "open"


def _links(organization: Organization) -> list[dict[str, object]]:
    page = organization.admin.api.call("listIdentityLinks", query={"limit": 200}).expect(200).json()
    items: list[dict[str, object]] = page["items"]
    return items
