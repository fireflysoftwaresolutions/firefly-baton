"""Requiring the organization's provider keeps one way in: its break-glass admins with a second factor (R61.8; ADR
0049 decision 9).

The ``operator`` realm stands in for the deployment provider. It asks for the OTP step only when an account's
``second_factor`` attribute is ``on``, and then names ``otp`` in ``amr``; without it ``amr`` is ``["pwd"]``. Omar
moves to Entra ID with a link first, so his console session comes through the provider.
"""

from __future__ import annotations

import pytest

from e2e.org_sign_in.realms import EmulationRealm
from e2e.org_sign_in.txt_dns import TxtServer
from e2e.org_sign_in.world import (
    Organization,
    OrgMember,
    entra_on,
    entries,
    follow_link,
    put_policy,
    send_links,
)


@pytest.mark.criteria("AC-380")
def test_requiring_the_provider_keeps_a_break_glass_way_in(
    acme_org: Organization, entra_acme_realm: EmulationRealm, operator_realm: EmulationRealm, dns: TxtServer
) -> None:
    entra_on(acme_org, entra_acme_realm, dns)
    assert follow_link(acme_org, "omar", send_links(acme_org, "omar")["omar"], entra_acme_realm).signed_in
    omar = acme_org.admin

    without_break_glass = put_policy(omar, required=True)
    unchanged = omar.api.call("getSignInSettings").expect(200).json()["policy"]
    put_policy(omar, required=True, break_glass=(omar.id,)).expect(200)

    ana, _ = acme_org.sign_in(operator_realm, "ana", provider="deployment")
    no_second_factor, _ = acme_org.sign_in(operator_realm, "omar", provider="deployment")
    with operator_realm.attribute_changed("omar", "second_factor", ["on"]):
        break_glass, glass_console = acme_org.sign_in(operator_realm, "omar", provider="deployment", otp=True)

    assert (without_break_glass.status, without_break_glass.problem) == (409, "transition-not-allowed")
    assert (unchanged["required"], unchanged["break_glass_admins"]) == (False, [])
    assert (ana.signed_in, ana.problem) == (False, "provider-required")
    assert (no_second_factor.signed_in, no_second_factor.problem) == (False, "second-factor-required")
    assert break_glass.signed_in, break_glass.landing
    assert glass_console.api.call("getMe").expect(200).json()["member"]["id"] == omar.id
    signed = [entry for entry in entries(omar.api, member=omar.id) if entry["type"] == "member.break_glass_signed_in"]
    assert [entry["payload"]["second_factor"] for entry in signed] == ["amr"]
    notices = omar.api.call("getSignInSettings").expect(200).json()["notices"]
    assert "break_glass_used" in {notice["kind"] for notice in notices}

    # The break-glass admin may stop requiring the provider (UC-44 5x); the scenario's domain is then released.
    acme_org.members["omar"] = OrgMember("omar", omar.person, glass_console, omar.id)
    put_policy(acme_org.admin, required=False, break_glass=(omar.id,)).expect(200)
