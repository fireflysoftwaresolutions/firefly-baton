"""An organization signs its people in through its own Microsoft Entra ID tenant (R61.1 to R61.6, R61.9; ADR 0049).

Acme's tenant is the Keycloak realm named by its tenant id (``0f6a3c52-…``); a second tenant (``7d2e9b40-…``) holds an
account with the same object id and email as Omar's, so only the tenant tells them apart. Each scenario starts from a
fresh Acme whose people sign in through the deployment provider.
"""

from __future__ import annotations

import json
import secrets

import pytest

from e2e.org_sign_in.realms import SG_PAYMENTS, EmulationRealm
from e2e.org_sign_in.txt_dns import TxtServer
from e2e.org_sign_in.world import (
    HISTORY_REASON,
    Organization,
    add_provider,
    entra_on,
    entra_settings,
    entries,
    provider_test,
    set_domain_join,
    turn_on,
)


@pytest.mark.criteria("AC-373")
def test_an_admin_turns_entra_id_on_only_after_a_passing_test(
    acme_org: Organization, entra_acme_realm: EmulationRealm
) -> None:
    omar = acme_org.admin
    members_before = acme_org.member_ids()
    identities_before = acme_org.identities("omar")
    wrong = f"not-the-secret-{secrets.token_urlsafe(18)}"
    right = entra_acme_realm.client_secret

    provider = add_provider(omar, **entra_settings(entra_acme_realm, secret=wrong))
    failed = provider_test(omar, provider, entra_acme_realm, "omar@acme.example")
    current = omar.api.call("getIdentityProvider", path={"providerId": provider["id"]}).expect(200)
    refused = omar.api.call(
        "enableIdentityProvider",
        path={"providerId": provider["id"]},
        body={"reason": "Acme signs in with Entra ID"},
        if_match=current.headers.get("etag"),
    )

    assert failed["state"] == "failed"
    failing = [step for step in failed["steps"] if step["outcome"] == "failed"]
    assert [step["step"] for step in failing] == ["token"]
    assert "client secret" in (failing[0]["message"] or "").lower()  # names the setting to check
    assert (refused.status, refused.problem) == (409, "transition-not-allowed")
    assert acme_org.member_ids() == members_before  # nobody signed in or joined
    assert acme_org.identities("omar") == identities_before  # nobody linked

    current = omar.api.call("getIdentityProvider", path={"providerId": provider["id"]}).expect(200)
    omar.api.call(
        "updateIdentityProvider",
        path={"providerId": provider["id"]},
        body={"client_secret": right, "client_secret_ends_on": "2027-03-01", "reason": "the secret Acme registered"},
        if_match=current.headers.get("etag"),
    ).expect(200)
    passed = provider_test(omar, provider, entra_acme_realm, "omar@acme.example")
    turn_on(omar, provider, reason="Acme signs in with Entra ID")

    assert passed["state"] == "passed"
    arrived = passed["arrived"]
    assert (arrived["issuer"], arrived["subject"]) == (
        entra_acme_realm.issuer,
        entra_acme_realm.attribute("omar@acme.example", "oid")[0],
    )
    assert (arrived["email"], arrived["email_verified"], arrived["groups"]) == (
        "omar@acme.example",
        True,
        [SG_PAYMENTS],
    )
    # Linked to no member, so a sign-in with it reaches no member and, with no invitation, domain or mapped group,
    # joins nobody, though its email is Omar Haddad's: an email never links (R61.9, D320, D341).
    assert passed["would"] == {"link_to": None, "join": "nobody", "teams": []}
    assert acme_org.identities("omar") == identities_before

    page = omar.api.call("getSignInSettings").expect(200)
    secret = page.json()["provider"]["settings"]["client_secret"]
    assert (page.json()["provider"]["status"], secret["last4"], secret["ends_on"]) == ("on", right[-4:], "2027-03-01")
    assert right not in json.dumps(page.body)

    journaled = [entry for entry in entries(omar.api) if entry["type"].startswith("identity_provider.")]
    assert [entry["type"] for entry in journaled] == [
        "identity_provider.created",
        "identity_provider.tested",
        "identity_provider.changed",
        "identity_provider.tested",
        "identity_provider.enabled",
    ]
    assert {entry["attribution"]["member"]["id"] for entry in journaled} == {omar.id}
    enabled = journaled[-1]
    assert [text["text"]["text"] for text in enabled["texts"] if text.get("text")] == ["Acme signs in with Entra ID"]
    assert all(right not in json.dumps(entry) and wrong not in json.dumps(entry) for entry in journaled)


def test_a_code_from_another_tenant_signs_nobody_in(
    acme_org: Organization, entra_acme_realm: EmulationRealm, entra_other_realm: EmulationRealm, dns: TxtServer
) -> None:
    """The other tenant's account has Omar's object id and email and the same multi-tenant app id; only ``tid`` and
    the issuer differ. Its code reaches Acme's callback with the state of Acme's sign-in."""
    entra_on(acme_org, entra_acme_realm, dns)
    members_before = acme_org.member_ids()

    def to_the_other_tenant(url: str) -> str:
        return url.replace(entra_acme_realm.issuer, entra_other_realm.issuer, 1)

    outcome, _ = acme_org.sign_in(entra_other_realm, "omar@acme.example", route="email", rewrite=to_the_other_tenant)

    assert not outcome.signed_in
    assert outcome.problem is not None
    assert acme_org.member_ids() == members_before
    assert all(identity["issuer"] != entra_other_realm.issuer for identity in acme_org.identities("omar"))


@pytest.mark.criteria("AC-377")
def test_a_new_person_joins_by_verified_domain_only_once_joining_is_on(
    acme_org: Organization, entra_acme_realm: EmulationRealm, dns: TxtServer
) -> None:
    """R61.6 and AC-377: Sam has no invitation; joining by domain starts off; an unverified email never joins."""
    entra_on(acme_org, entra_acme_realm, dns)

    first, _ = acme_org.sign_in(entra_acme_realm, "sam@acme.example", route="email")
    set_domain_join(acme_org, "acme.example", join=True)
    second, sam = acme_org.sign_in(entra_acme_realm, "sam@acme.example", route="email")
    unverified, _ = acme_org.sign_in(entra_acme_realm, "sam2@acme.example", route="email")

    assert first.provider_url.startswith(f"{entra_acme_realm.issuer}/")  # the email's domain chose Acme's provider
    assert not first.signed_in
    assert first.problem is not None  # "Ask an Acme admin for an invitation." on the sign-in page
    assert second.signed_in
    me = sam.api.call("getMe").expect(200).json()["member"]
    assert (me["display_name"], me["org_role"]) == ("Sam Rivera", "member")
    joined = [
        entry
        for entry in entries(acme_org.admin.api, member=me["id"], reason=HISTORY_REASON)
        if entry["type"] == "member.joined"
    ]
    assert [entry["payload"]["via"] for entry in joined] == ["domain"]
    assert not unverified.signed_in
    assert unverified.problem is not None


@pytest.mark.criteria("AC-376")
def test_an_email_alone_never_signs_in_as_the_member(
    acme_org: Organization, entra_acme_realm: EmulationRealm, dns: TxtServer
) -> None:
    """R61.9 and AC-376: an account of Acme's tenant with Ana's name, its own object id and the email
    ana.ruiz@acme.example, while Ana is a member; domain joining is off."""
    entra_on(acme_org, entra_acme_realm, dns)
    members_before = acme_org.member_ids()
    ana_before = acme_org.identities("ana")

    outcome, _ = acme_org.sign_in(entra_acme_realm, "ana.ruiz@acme.example", route="email")

    assert not outcome.signed_in
    assert outcome.problem is not None
    assert acme_org.member_ids() == members_before
    assert acme_org.identities("ana") == ana_before
