"""The CLI signs in through the same provider as the console (R61.11, AC-382; ADR 0049).

``baton login`` is the device flow: the CLI asks for a code, the person opens the console in a browser, signs in and
approves the code. The console's sign-in starts at the person's email, so the browser goes to the provider the
email's domain routes to; the device is then the member's, whichever way they signed in.

The chat half of AC-382 (baton's connector in claude.ai through the same provider) waits for the connector broker.
"""

from __future__ import annotations

import pytest

from e2e.harness.api import Api
from e2e.org_sign_in.realms import EmulationRealm
from e2e.org_sign_in.txt_dns import TxtServer
from e2e.org_sign_in.world import Organization, device_token, entra_on, follow_link, send_links


@pytest.mark.criteria("AC-382")
def test_baton_login_on_a_new_laptop_signs_in_through_the_organizations_provider(
    acme_org: Organization, entra_acme_realm: EmulationRealm, dns: TxtServer
) -> None:
    entra_on(acme_org, entra_acme_realm, dns)
    assert follow_link(acme_org, "ana", send_links(acme_org, "ana")["ana"], entra_acme_realm).signed_in
    ana = acme_org.members["ana"]

    # A new browser on the new laptop: sign_in fails unless /auth/login sends it to Acme's Entra ID.
    outcome, laptop = acme_org.sign_in(entra_acme_realm, "ana@acme.example", route="email")
    assert outcome.signed_in, outcome.landing
    issued = device_token(laptop, name="ana-new-laptop", platform="macos")
    device = Api(acme_org.server_url, token=str(issued["access_token"]))

    me = device.call("getMe").expect(200).json()["member"]
    assert (me["id"], me["display_name"]) == (ana.id, "Ana Ruiz")
    listed = ana.api.call("listDevices", query={"member": ana.id, "status": "active"}).expect(200).json()["items"]
    assert "ana-new-laptop" in {item["name"] for item in listed}
