"""What the server's window preview counts before an admin saves a shorter suspension window (R61.10;
``previewSignInPolicy``, D328).

Acme's Entra ID has been on for 20 days with a 14-day window. A member's deadline is their last accepted sign-in
(through the provider, or the deployment provider while the provider is not required) plus the window, never before
the turn on. The scenario moves those times back with the database's own clock (``quiet_for``, ``provider_on_for``).
The preview saves nothing.
"""

from __future__ import annotations

from typing import Any

import pytest

from e2e.org_sign_in.conftest import Deployment
from e2e.org_sign_in.realms import EmulationRealm
from e2e.org_sign_in.txt_dns import TxtServer
from e2e.org_sign_in.world import (
    Organization,
    OrgMember,
    entra_on,
    follow_link,
    provider_on_for,
    quiet_for,
    send_links,
    set_domain_join,
)


def two_weeks(admin: OrgMember) -> None:
    settings = admin.api.call("getSignInSettings").expect(200)
    admin.api.call(
        "putSignInPolicy",
        body={"required": False, "break_glass_admins": [], "suspend_after_days": 14, "reason": "two weeks to sign in"},
        if_match=settings.headers.get("etag"),
    ).expect(200)


def preview(admin: OrgMember, days: int) -> dict[str, Any]:
    answer: dict[str, Any] = (
        admin.api.call("previewSignInPolicy", query={"suspend_after_days": days}).expect(200).json()
    )
    return answer


@pytest.mark.criteria("AC-408")
def test_a_shorter_window_that_stops_nobody_counts_the_member_it_warns(
    acme_org: Organization, entra_acme_realm: EmulationRealm, dns: TxtServer, deployment: Deployment
) -> None:
    """At noon Ana last signed in 47 hours ago (Dec 8 13:00 against Dec 10 12:00) and Lea 4 hours ago (08:00). With
    3 days Ana's deadline is 25 hours away, within the 2 days of the notice; Lea's is 68 hours away, past them."""
    entra_on(acme_org, entra_acme_realm, dns)
    for key in ("ana", "lea"):
        assert follow_link(acme_org, key, send_links(acme_org, key)[key], entra_acme_realm).signed_in
    omar = acme_org.admin
    two_weeks(omar)
    provider_on_for(deployment.database, days=20)
    quiet_for(deployment.database, acme_org.members["ana"], hours=47)
    quiet_for(deployment.database, acme_org.members["lea"], hours=4)
    policy_before = omar.api.call("getSignInSettings").expect(200).json()["policy"]

    answer = preview(omar, 3)

    assert answer == {"suspend_after_days": 3, "stopped_at_once": 0, "warned_at_once": 1, "members": []}
    assert omar.api.call("getSignInSettings").expect(200).json()["policy"] == policy_before


# 26 analysts, named so that their order by display name is their number.
ANALYSTS = {f"analyst{number:02d}@acme.example": (f"Analyst{number:02d}", "Acme") for number in range(1, 27)}


@pytest.mark.criteria("AC-409")
def test_past_twenty_stopped_members_the_preview_names_twenty_and_counts_them_all(
    acme_org: Organization, entra_acme_realm: EmulationRealm, dns: TxtServer, deployment: Deployment
) -> None:
    """26 analysts joined Acme through the verified domain and last signed in 4 days ago; nobody else is linked to
    Entra ID. A 3-day window stops all 26 at once: the preview counts 26 and names the first 20 by display name."""
    entra_on(acme_org, entra_acme_realm, dns)
    set_domain_join(acme_org, "acme.example", join=True)
    omar = acme_org.admin
    two_weeks(omar)
    with entra_acme_realm.accounts_added(ANALYSTS) as usernames:
        for username in usernames:
            joined, console = acme_org.sign_in(entra_acme_realm, username, route="email")
            assert joined.signed_in, (username, joined.landing)
            console.close()
        provider_on_for(deployment.database, days=20)
        subjects = [entra_acme_realm.attribute(username, "oid")[0] for username in usernames]
        moved = deployment.database.execute(
            "UPDATE baton.member_identities SET last_sign_in_at = now() - make_interval(days => 4)"
            " WHERE issuer = $1 AND subject = ANY($2::text[]) AND unlinked_at IS NULL",
            entra_acme_realm.issuer,
            subjects,
        )

        answer = preview(omar, 3)

    assert moved == "UPDATE 26"
    assert (answer["stopped_at_once"], answer["warned_at_once"]) == (26, 0)
    assert [member["display_name"] for member in answer["members"]] == [
        f"Analyst{number:02d} Acme" for number in range(1, 21)
    ]
