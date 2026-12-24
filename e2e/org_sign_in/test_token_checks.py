"""Every sign-in through the organization's provider checks its ID token (R61.1, AC-385; ADR 0049 decision 2).

Acme's provider here is another OpenID Connect provider, the ``acme-oidc`` realm, and it is on. The realm misbehaves
on demand: ID tokens for another audience (a hardcoded ``aud``), already expired (a negative lifespan, past the 30
seconds of leeway), or answering a nonce baton never sent (the browser rewrites the one in baton's authorization
request). Each refusal signs nobody in.

The organization's journal records each refusal as ``sign_in.refused`` with baton's own reason word (``audience``,
``expired``, ``nonce``) and none of the claims that arrived (contracts/events.md).
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Callable

import pytest

from baton_protocol.ids import decode
from e2e.harness.server import run_job
from e2e.org_sign_in.conftest import Deployment
from e2e.org_sign_in.realms import EmulationRealm
from e2e.org_sign_in.world import (
    Organization,
    add_provider,
    entries,
    follow_link,
    oidc_settings,
    provider_test,
    send_links,
    turn_on,
)


@pytest.fixture
def acme_on_oidc(acme_org: Organization, acme_oidc_realm: EmulationRealm) -> Organization:
    """Acme with Acme ID on and Lea moved to it with her link."""
    omar = acme_org.admin
    provider = add_provider(omar, **oidc_settings(acme_oidc_realm))
    result = provider_test(omar, provider, acme_oidc_realm, "omar")
    if result["state"] != "passed":
        raise AssertionError(f"the test sign-in of Acme ID did not pass: {result}")
    turn_on(omar, provider, reason="Acme signs in with Acme ID")
    linked = follow_link(acme_org, "lea", send_links(acme_org, "lea")["lea"], acme_oidc_realm)
    if not linked.signed_in:
        raise AssertionError(f"Lea could not move to Acme ID: {linked.landing}")
    return acme_org


def refused_without_a_session(
    organization: Organization,
    realm: EmulationRealm,
    *,
    reason: str,
    rewrite: Callable[[str], str] | None = None,
) -> None:
    """Lea's sign-in is refused, nobody signs in, and the journal records one ``sign_in.refused`` with ``reason``
    and none of the claims that arrived (contracts/events.md)."""
    members_before = organization.member_ids()
    seen = {entry["id"] for entry in entries(organization.admin.api)}
    outcome, _ = organization.sign_in(realm, "lea", route="organization", rewrite=rewrite)
    assert not outcome.signed_in, outcome.landing
    assert outcome.problem is not None
    assert organization.member_ids() == members_before

    added = [entry for entry in entries(organization.admin.api) if entry["id"] not in seen]
    assert [(entry["type"], entry["payload"]["reason"]) for entry in added] == [("sign_in.refused", reason)]
    assert added[0]["payload"]["purpose"] == "sign_in"
    recorded = json.dumps(added[0])
    assert "lea@acme.example" not in recorded
    assert "eyJ" not in recorded  # no ID token or any other JWT (a JOSE header always starts so)


@pytest.mark.criteria("AC-385")
def test_a_sign_in_through_another_oidc_provider_lands_on_the_linked_member(
    acme_on_oidc: Organization, acme_oidc_realm: EmulationRealm
) -> None:
    outcome, console = acme_on_oidc.sign_in(acme_oidc_realm, "lea", route="organization")

    assert outcome.signed_in, outcome.landing
    assert "code_challenge_method=S256" in outcome.provider_url
    me = console.api.call("getMe").expect(200).json()["member"]
    assert (me["id"], me["display_name"]) == (acme_on_oidc.members["lea"].id, "Lea Park")


@pytest.mark.criteria("AC-385")
def test_an_id_token_for_another_audience_is_refused(
    acme_on_oidc: Organization, acme_oidc_realm: EmulationRealm
) -> None:
    with acme_oidc_realm.id_tokens_for_audience("another-app"):
        refused_without_a_session(acme_on_oidc, acme_oidc_realm, reason="audience")


@pytest.mark.criteria("AC-385")
def test_an_expired_id_token_is_refused(acme_on_oidc: Organization, acme_oidc_realm: EmulationRealm) -> None:
    with acme_oidc_realm.expired_id_tokens():
        refused_without_a_session(acme_on_oidc, acme_oidc_realm, reason="expired")


@pytest.mark.criteria("AC-385")
def test_an_id_token_with_another_nonce_is_refused(acme_on_oidc: Organization, acme_oidc_realm: EmulationRealm) -> None:
    def another_nonce(url: str) -> str:
        changed, count = re.subn(r"([?&]nonce=)[^&]+", r"\1a-nonce-baton-never-sent", url)
        assert count == 1, url
        return changed

    refused_without_a_session(acme_on_oidc, acme_oidc_realm, reason="nonce", rewrite=another_nonce)


REFUSALS_PER_HOUR = 60


@pytest.mark.criteria("AC-385")
def test_past_sixty_refused_sign_ins_an_hour_the_rest_are_counted_not_journaled(
    acme_on_oidc: Organization, acme_oidc_realm: EmulationRealm, deployment: Deployment
) -> None:
    """70 sign-ins bound to Acme come back with expired ID tokens. The journal takes at most 60 ``sign_in.refused`` an
    hour of database time; the rest of each hour is counted by reason (``sign_in_refusal_counts``) for the hourly
    ``sign_in.refusals_counted``. The 70 take about a minute, so they may straddle an hour: each hour is checked on
    its own, and the totals add up to 70 whichever way they fall."""
    admin = acme_on_oidc.admin
    seen = {entry["id"] for entry in entries(admin.api)}

    with acme_oidc_realm.expired_id_tokens():
        outcomes = [acme_on_oidc.sign_in(acme_oidc_realm, "lea", route="organization")[0] for _ in range(70)]

    assert [outcome.problem is not None and not outcome.signed_in for outcome in outcomes] == [True] * 70
    refused = [entry for entry in entries(admin.api) if entry["id"] not in seen and entry["type"] == "sign_in.refused"]
    assert {entry["payload"]["reason"] for entry in refused} == {"expired"}
    journaled_by_hour = Counter(entry["recorded_at"][:13] for entry in refused)  # YYYY-MM-DDTHH, UTC
    counted = deployment.database.fetch(
        "SELECT to_char(hour AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24') AS hour, reason, count"
        " FROM baton.sign_in_refusal_counts ORDER BY hour, reason"
    )
    counted_by_hour = Counter({row["hour"]: int(row["count"]) for row in counted})
    assert {row["reason"] for row in counted} == {"expired"}
    assert sum(journaled_by_hour.values()) + sum(counted_by_hour.values()) == 70
    for hour, journaled in journaled_by_hour.items():
        assert journaled <= REFUSALS_PER_HOUR
        if counted_by_hour[hour]:
            assert journaled == REFUSALS_PER_HOUR  # an hour counts only what went past its first 60
    assert set(counted_by_hour) <= set(journaled_by_hour)
    if len(journaled_by_hour) == 1:  # the usual case: one hour took them all
        assert (sum(journaled_by_hour.values()), sum(counted_by_hour.values())) == (60, 10)

    # The hourly job journals an hour's counts once that hour has ended: each counted hour is moved back by one, as
    # the hour passing would leave it (oldest first, so no two rows meet), and the job runs now.
    org = str(decode(admin.api.call("getMe").expect(200).json()["organization"]["id"], "org"))
    for row in counted:
        deployment.database.change_by_hand(
            "UPDATE baton.sign_in_refusal_counts SET hour = hour - interval '1 hour' WHERE org_id = $1::uuid"
            " AND to_char(hour AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24') = $2 AND reason = $3",
            org,
            row["hour"],
            row["reason"],
        )
    before = {entry["id"] for entry in entries(admin.api)}

    run_job(deployment.settings, "SignInRefusalsCounted.run")

    summed = [entry for entry in entries(admin.api) if entry["id"] not in before]
    assert {entry["type"] for entry in summed} == {"sign_in.refusals_counted"}
    assert sorted(entry["payload"]["counts"]["expired"] for entry in summed) == sorted(counted_by_hour.values())
    assert all(set(entry["payload"]["counts"]) == {"expired"} for entry in summed)
    assert deployment.database.fetch("SELECT 1 FROM baton.sign_in_refusal_counts WHERE org_id = $1::uuid", org) == []
