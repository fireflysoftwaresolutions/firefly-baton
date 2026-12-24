"""Lumen Research signs in through Google Workspace: one domain, ``hd`` enforced, no groups (R61.1, R61.6, R61.7;
ADR 0049 decision 2).

The ``google`` realm stands in for Google: ``hd`` per account (absent for a consumer account), ``email_verified`` per
account, no groups and no ``auth_time``. Lumen's admin, Priya Shah, tests the provider with her own Workspace account.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import parse_qs, urlsplit

from e2e.org_sign_in.realms import EmulationRealm
from e2e.org_sign_in.txt_dns import TxtServer
from e2e.org_sign_in.world import (
    HISTORY_REASON,
    Organization,
    add_provider,
    entries,
    google_settings,
    provider_test,
    turn_on,
    verify_domain,
)

DOMAIN = "lumen-research.example"


def lumen_on_google(organization: Organization, realm: EmulationRealm, dns: TxtServer) -> dict[str, Any]:
    priya = organization.admin
    provider = add_provider(priya, **google_settings(realm, DOMAIN))
    result = provider_test(priya, provider, realm, "priya@lumen-research.example")
    if result["state"] != "passed":
        raise AssertionError(f"Lumen's Google Workspace test did not pass: {result}")
    assert result["arrived"]["hosted_domain"] == DOMAIN
    assert result["arrived"]["groups"] in (None, [])
    turned_on = turn_on(priya, provider, reason="Lumen signs in with Google Workspace")
    verify_domain(organization, dns, DOMAIN, join=True)
    return turned_on


def test_a_workspace_account_of_the_domain_joins_through_google(
    lumen_org: Organization, google_realm: EmulationRealm, dns: TxtServer
) -> None:
    lumen_on_google(lumen_org, google_realm, dns)

    outcome, leo = lumen_org.sign_in(google_realm, "leo@lumen-research.example", route="email")

    assert parse_qs(urlsplit(outcome.provider_url).query)["hd"] == [DOMAIN]  # hd on every authorization request
    assert outcome.signed_in, outcome.landing
    me = leo.api.call("getMe").expect(200).json()["member"]
    assert (me["display_name"], me["org_role"]) == ("Leo Brandt", "member")
    joined = [
        entry
        for entry in entries(lumen_org.admin.api, member=me["id"], reason=HISTORY_REASON)
        if entry["type"] == "member.joined"
    ]
    assert [entry["payload"]["via"] for entry in joined] == ["domain"]


def test_a_consumer_account_another_workspace_or_an_unverified_email_is_refused(
    lumen_org: Organization, google_realm: EmulationRealm, dns: TxtServer
) -> None:
    """A token without ``hd``, with another ``hd``, or with ``email_verified`` false joins nothing."""
    lumen_on_google(lumen_org, google_realm, dns)
    members_before = lumen_org.member_ids()

    refused = {
        username: lumen_org.sign_in(google_realm, username, route="organization")[0]  # /sign-in?org=lumen-research
        for username in ("jordan@gmail.example", "otto@other-agency.example", "ivy@lumen-research.example")
    }

    assert {username: (o.signed_in, o.problem is not None) for username, o in refused.items()} == dict.fromkeys(
        refused, (False, True)
    )
    assert lumen_org.member_ids() == members_before
