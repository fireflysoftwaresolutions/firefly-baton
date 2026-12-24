"""Without SCIM, a member who has not signed in through the provider within the window loses their tokens' access
until they do (R61.10, D303; ADR 0049 decision 10).

The window is days long and leases follow the database clock, which a scenario cannot advance: the scenario moves
the provider's turn on and a member's last accepted sign-ins back in the database (``quiet_for`` and
``provider_on_for``, computed with the database's own ``now()``), exactly what those quiet days would leave there.
The window never starts before the provider was turned on (D328), and a sign-in through the deployment provider
counts while the provider is not required, so both move. Everything else goes through baton.
"""

from __future__ import annotations

import time

import pytest

from e2e.harness.api import Api
from e2e.harness.waiting import eventually
from e2e.org_sign_in.conftest import Deployment
from e2e.org_sign_in.realms import EmulationRealm
from e2e.org_sign_in.txt_dns import TxtServer
from e2e.org_sign_in.world import (
    Organization,
    device_token,
    entra_on,
    follow_link,
    past_the_principal_cache,
    provider_on_for,
    put_policy,
    quiet_for,
    send_links,
)


@pytest.mark.criteria("AC-381")
def test_a_device_token_stops_after_the_window_and_works_again_after_a_provider_sign_in(
    acme_org: Organization, entra_acme_realm: EmulationRealm, deployment: Deployment, dns: TxtServer
) -> None:
    entra_on(acme_org, entra_acme_realm, dns)
    assert follow_link(acme_org, "ben", send_links(acme_org, "ben")["ben"], entra_acme_realm).signed_in
    issued = device_token(acme_org.members["ben"].console, name="ben-xps")
    device = Api(acme_org.server_url, token=str(issued["access_token"]))
    device.call("getMe").expect(200)

    provider_on_for(deployment.database, days=20)
    quiet_for(deployment.database, acme_org.members["ben"], hours=8 * 24)
    past_the_principal_cache()
    suspended = device.call("getMe")
    back, _ = acme_org.sign_in(entra_acme_realm, "ben@acme.example", route="email")
    past_the_principal_cache()
    resumed = device.call("getMe")

    assert (suspended.status, suspended.problem) == (401, "provider-required")
    assert suspended.json()["detail"] == (
        "Sign in through your organization's provider so your agents and devices work again."
    )  # the words AC-381 quotes, as the member's agent shows them
    assert back.signed_in, back.landing
    assert resumed.status == 200


@pytest.mark.criteria("AC-381")
def test_the_window_stops_bens_chat_connector_too_and_leaves_his_claim_held(
    acme_org: Organization, entra_acme_realm: EmulationRealm, deployment: Deployment, dns: TxtServer
) -> None:
    """Ben's agent on ``ben-xps`` holds a claim and his chat holds a connector token; past the window both calls
    answer 401 ``provider-required``, and the suspension releases nothing: the claim stays Ben's (R4 ends it)."""
    entra_on(acme_org, entra_acme_realm, dns)
    ben = acme_org.members["ben"]
    assert follow_link(acme_org, "ben", send_links(acme_org, "ben")["ben"], entra_acme_realm).signed_in
    lea = acme_org.members["lea"].api
    body = {"key": f"{acme_org.slug}/interchange", "name": "Interchange", "team": acme_org.teams["Payments"]}
    project = str(lea.call("createProject", body=body).expect(201).json()["id"])
    source = {"url": "https://github.com/acme/interchange.git", "kind": "git"}
    lea.call("bindSource", path={"projectId": project}, body=source).expect(201)
    device = Api(acme_org.server_url, token=str(device_token(ben.console, name="ben-xps")["access_token"]))
    started = {"host_kind": "claude-code", "host_session_id": "ben-xps-caps", "hooks": "active", "project": project}
    session = str(device.call("startSession", body=started).expect(201).json()["session"]["id"])
    wanted = {
        "resource": {"kind": "path", "project": project, "patterns": ["topics/interchange-caps/**"]},
        "mode": "exclusive",
        "session": session,
        "wait": False,
    }
    held = device.call("createClaim", body=wanted).expect(200).json()["claim"]
    omar = acme_org.admin.api
    current = omar.call("getOrganization").expect(200)
    surfaces = {**current.json()["surfaces"], "claude_connectors": True}
    reason = "Acme's people connect Claude in claude.ai"  # Acme is this scenario's own organization
    omar.call(
        "updateOrganization", body={"surfaces": surfaces, "reason": reason}, if_match=current.headers.get("etag")
    ).expect(200)
    issued = ben.api.call("createConnectorToken", body={"name": "claude.ai", "scopes": ["read", "claims"]})
    chat = Api(acme_org.server_url, token=str(issued.expect(201).json()["token"]))
    chat.call("getMe").expect(200)

    provider_on_for(deployment.database, days=20)
    quiet_for(deployment.database, ben, hours=8 * 24)
    past_the_principal_cache()
    answers = {"agent": device.call("getMe"), "chat": chat.call("getMe")}

    assert {key: (answer.status, answer.problem) for key, answer in answers.items()} == dict.fromkeys(
        answers, (401, "provider-required")
    )
    still = lea.call("getClaim", path={"claimId": held["id"]}).expect(200).json()
    assert (still["state"], still["fencing_token"]) == ("granted", held["fencing_token"]), "the suspension ends nothing"


REMOVAL_SECONDS = 5.0  # R17.4: once a member is removed in baton, every token of theirs fails within 5 seconds


@pytest.mark.criteria("AC-381")
def test_once_omar_removes_ben_in_baton_every_token_of_his_fails_within_five_seconds(acme_org: Organization) -> None:
    """Ben's device token, the token of a session it started, and his chat's connector token all answer; Omar removes
    Ben in baton (deactivates him, Omar takes his work); within 5 seconds each of the three answers 401."""
    ben, omar = acme_org.members["ben"], acme_org.admin.api
    current = omar.call("getOrganization").expect(200)
    surfaces = {**current.json()["surfaces"], "claude_connectors": True}
    reason = "Acme's people connect Claude in claude.ai"  # Acme is this scenario's own organization
    omar.call(
        "updateOrganization", body={"surfaces": surfaces, "reason": reason}, if_match=current.headers.get("etag")
    ).expect(200)
    device = Api(acme_org.server_url, token=str(device_token(ben.console, name="ben-xps")["access_token"]))
    started = {"host_kind": "claude-code", "host_session_id": "ben-xps-removal", "hooks": "active"}
    session = device.call("startSession", body=started).expect(201).json()["session_token"]["token"]
    issued = ben.api.call("createConnectorToken", body={"name": "claude.ai", "scopes": ["read", "claims"]})
    tokens = {
        "device": device,
        "session": Api(acme_org.server_url, token=str(session)),
        "chat": Api(acme_org.server_url, token=str(issued.expect(201).json()["token"])),
    }
    assert {key: api.call("getMe").status for key, api in tokens.items()} == dict.fromkeys(tokens, 200)

    omar.call(
        "deactivateMember",
        path={"memberId": ben.id},
        body={"successor": acme_org.admin.id, "reason": "Ben left Acme at the end of December"},
    ).expect(200)
    deadline = time.monotonic() + REMOVAL_SECONDS

    for key, api in tokens.items():
        eventually(
            lambda api=api: True if api.call("getMe").status == 401 else None,
            timeout=max(0.0, deadline - time.monotonic()),
            what=f"Ben's {key} token to fail",
        )


@pytest.mark.criteria("AC-381")
def test_a_member_removed_at_the_provider_cannot_sign_in_through_it(
    acme_org: Organization, entra_acme_realm: EmulationRealm, dns: TxtServer
) -> None:
    entra_on(acme_org, entra_acme_realm, dns)
    assert follow_link(acme_org, "ben", send_links(acme_org, "ben")["ben"], entra_acme_realm).signed_in

    entra_acme_realm.disable("ben@acme.example")
    try:
        with pytest.raises(AssertionError, match=r"did not send ben@acme\.example back"):
            acme_org.sign_in(entra_acme_realm, "ben@acme.example", route="email")
    finally:
        entra_acme_realm.enable("ben@acme.example")


@pytest.mark.criteria("AC-387")
def test_requiring_the_provider_moves_no_deadline_suspends_nobody_at_once_and_revives_nobody(
    acme_org: Organization, entra_acme_realm: EmulationRealm, deployment: Deployment, dns: TxtServer
) -> None:
    """The provider has been on 20 days with the 7-day window (the scenario moves the turn on back). Ben's last
    sign-in through it was 8 days ago, so his device is already stopped; Ana's was 4 days ago. Omar requires the
    provider; then 4 more quiet days pass for Ana, which reach her deadline as it stood before the requirement."""
    entra_on(acme_org, entra_acme_realm, dns)
    for key in ("omar", "ana", "ben"):
        assert follow_link(acme_org, key, send_links(acme_org, key)[key], entra_acme_realm).signed_in
    devices = {
        key: Api(
            acme_org.server_url,
            token=str(device_token(acme_org.members[key].console, name=f"{key}-dev")["access_token"]),
        )
        for key in ("ana", "ben")
    }
    provider_on_for(deployment.database, days=20)
    quiet_for(deployment.database, acme_org.members["ben"], hours=8 * 24)
    quiet_for(deployment.database, acme_org.members["ana"], hours=4 * 24)
    past_the_principal_cache()
    ben_before = devices["ben"].call("getMe")
    ana_before = devices["ana"].call("getMe")

    omar = acme_org.admin
    put_policy(omar, required=True, break_glass=(omar.id,)).expect(200)
    past_the_principal_cache()
    ana_at_once = devices["ana"].call("getMe")
    ben_at_once = devices["ben"].call("getMe")
    quiet_for(deployment.database, acme_org.members["ana"], hours=8 * 24)
    past_the_principal_cache()
    ana_past_her_deadline = devices["ana"].call("getMe")

    assert ((ben_before.status, ben_before.problem), ana_before.status) == ((401, "provider-required"), 200)
    assert ana_at_once.status == 200  # requiring suspends nobody at once
    assert (ben_at_once.status, ben_at_once.problem) == (401, "provider-required")  # and revives nobody
    # 8 days after her last sign-in, 1 day past the deadline she had before; a requirement that restarted the
    # window would still let her in.
    assert (ana_past_her_deadline.status, ana_past_her_deadline.problem) == (401, "provider-required")
