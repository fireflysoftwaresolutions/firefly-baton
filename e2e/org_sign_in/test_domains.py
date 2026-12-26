"""An organization claims email domains it registered, never a public suffix itself, and a domain is one
organization's until its TXT record has been gone for 7 days (R61.5; ADR 0049 decision 14, D361).

A suffix of the public suffix list (``co.uk``, ``github.io``) is where anyone registers names: an organization that
verified one would route every email under it to its provider. ``addVerifiedDomain`` refuses it in every form a
person types it (the case, Unicode before its IDNA A-label, a wildcard rule's names), and claims a name registered
under it.
"""

from __future__ import annotations

import pytest

from baton_protocol.ids import decode
from e2e.harness.server import run_job
from e2e.org_sign_in.conftest import Deployment
from e2e.org_sign_in.realms import EmulationRealm
from e2e.org_sign_in.txt_dns import TxtServer
from e2e.org_sign_in.world import REASON, Organization, OrgMember, entra_on, routed_to

SUFFIX_MESSAGE = "A public suffix such as co.uk or github.io cannot be claimed; claim a name registered under it."


LEA = "lea@acme.example"


def status_of(organization: Organization, domain: str) -> str:
    settings = organization.admin.api.call("getSignInSettings").expect(200).json()
    return str(next(item["status"] for item in settings["domains"] if item["domain"] == domain))


def notices(admin: OrgMember) -> list[str]:
    page = admin.api.call("listInbox", query={"kind": "notice", "limit": 200}).expect(200).json()
    return [str(item["summary"]) for item in page["items"]]


def claimed(organization: Organization) -> list[str]:
    settings = organization.admin.api.call("getSignInSettings").expect(200).json()
    return sorted(str(item["domain"]) for item in settings["domains"])


# Each form a person may type a suffix in. One deployment serves them all: a refusal claims nothing.
SUFFIXES = (
    "co.uk",  # a country's second level
    "github.io",  # a private suffix: each user's pages are their own site
    " CO.UK ",  # the same suffix, typed in capitals with spaces
    "anything.ck",  # matched by the wildcard rule *.ck
    "公司.cn",  # a Unicode suffix, looked up as its A-label
    "xn--55qx5d.cn",  # the same suffix typed as its A-label
)


@pytest.mark.criteria("AC-383")
def test_a_public_suffix_itself_cannot_be_claimed(acme_org: Organization) -> None:
    api = acme_org.admin.api
    answers = {
        suffix: api.call("addVerifiedDomain", body={"domain": suffix, "join": False, "reason": REASON})
        for suffix in SUFFIXES
    }

    assert {suffix: (answer.status, answer.body["detail"]) for suffix, answer in answers.items()} == dict.fromkeys(
        SUFFIXES, (422, SUFFIX_MESSAGE)
    )
    assert claimed(acme_org) == []


@pytest.mark.criteria("AC-383")
def test_a_name_registered_under_a_suffix_is_claimed(acme_org: Organization) -> None:
    """``acme.co.uk`` sits under ``co.uk``; ``www.ck`` is the exception rule ``!www.ck`` to the wildcard ``*.ck``."""
    api = acme_org.admin.api
    for domain in ("acme.co.uk", "www.ck"):
        api.call("addVerifiedDomain", body={"domain": domain, "join": False, "reason": REASON}).expect(201)

    assert claimed(acme_org) == ["acme.co.uk", "www.ck"]


@pytest.mark.criteria("AC-383")
def test_a_verified_domain_is_acmes_alone_and_lapses_seven_days_after_its_record_goes(
    acme_org: Organization,
    lumen_org: Organization,
    entra_acme_realm: EmulationRealm,
    dns: TxtServer,
    deployment: Deployment,
) -> None:
    """Lumen's claim of Acme's verified domain is refused without naming Acme. Then Acme's record leaves its DNS: the
    daily check, run now (``baton-server job run DomainChecks.run``) once the domain's last lookup is a day old, tells
    Acme's admins that day; 7 days later, moved by hand, the next check lapses it and lea@acme.example no longer goes
    to Acme's Entra ID."""
    entra_on(acme_org, entra_acme_realm, dns)
    acmes = acme_org.domains["acme.example"]
    assert routed_to(acme_org.server_url, login_hint=LEA).startswith(f"{entra_acme_realm.issuer}/")

    priya = lumen_org.admin.api
    lumens = priya.call("addVerifiedDomain", body={"domain": "acme.example", "join": False, "reason": REASON})
    lumens.expect(201)
    dns.publish(lumens.json()["record"]["name"], lumens.json()["record"]["value"])
    refused = priya.call("verifyDomain", path={"domainId": str(lumens.json()["id"])})
    assert (refused.status, refused.problem) == (409, "domain-taken")
    assert "Acme" not in refused.body["detail"]
    assert acme_org.slug not in refused.body["detail"]

    dns.remove(acmes["record"]["name"])
    domain_id = str(decode(str(acmes["id"]), "dom"))
    deployment.database.change_by_hand(
        "UPDATE baton.verified_domains SET last_checked_at = now() - interval '25 hours' WHERE id = $1::uuid",
        domain_id,
    )
    run_job(deployment.settings, "DomainChecks.run")

    omar = acme_org.admin
    assert status_of(acme_org, "acme.example") == "failing"
    assert any(text.startswith("baton no longer finds the TXT record of acme.example.") for text in notices(omar))
    assert routed_to(acme_org.server_url, login_hint=LEA).startswith(f"{entra_acme_realm.issuer}/"), "7 days still"

    deployment.database.change_by_hand(
        "UPDATE baton.verified_domains SET failing_since = now() - interval '7 days 1 minute', "
        "last_checked_at = now() - interval '25 hours' WHERE id = $1::uuid",
        domain_id,
    )
    run_job(deployment.settings, "DomainChecks.run")

    assert status_of(acme_org, "acme.example") == "lapsed"
    assert any(text.startswith("acme.example lapsed after 7 days") for text in notices(omar))
    assert not routed_to(acme_org.server_url, login_hint=LEA).startswith(f"{entra_acme_realm.issuer}/")
