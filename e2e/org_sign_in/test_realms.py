"""The stand-in realms emit exactly the claims of the providers they stand in for (ADR 0049 decision 15, R61.12).

Each test signs a person of the realm file in through Keycloak's real login form (and OTP form), exchanges the code
with the realm's client and reads the ID token: what baton receives before its own checks. A realm file that loses a
mapper, a user attribute or the OTP step fails here, before any sign-in scenario can pass for the wrong reason.
"""

from __future__ import annotations

import json
import time

import pytest

from e2e.org_sign_in.realms import (
    REALM_FILES,
    REALMS,
    SG_LEDGER,
    SG_PAYMENTS,
    TENANT_ACME,
    TENANT_OTHER,
    EmulationRealm,
    fill_placeholders,
    placeholders,
)

# The names a realm file may hold: the public origin, the accounts' password, the operator's OTP secret and one
# client secret per realm. Anything else would reach Keycloak literally.
KNOWN = {"BATON_PUBLIC_URL", "BATON_EMULATION_PASSWORD", "BATON_EMULATION_OTP_SECRET"}
LEEWAY_SECONDS = 30


def test_every_realm_file_holds_placeholders_instead_of_secrets() -> None:
    for name, filename in REALM_FILES.items():
        document = json.loads((REALMS / filename).read_text(encoding="utf-8"))
        names = placeholders(document)
        assert {n for n in names if not n.endswith("_CLIENT_SECRET")} <= KNOWN, (filename, names)
        (registered,) = document["clients"]
        assert registered["secret"].startswith("${BATON_"), name
        assert registered["secret"].endswith("_CLIENT_SECRET}"), name
        for user in document["users"]:
            values = {credential["type"]: credential for credential in user["credentials"]}
            assert values["password"]["value"] == "${BATON_EMULATION_PASSWORD}", (filename, user["username"])
            if "otp" in values:
                assert json.loads(values["otp"]["secretData"]) == {"value": "${BATON_EMULATION_OTP_SECRET}"}


def test_a_placeholder_the_emulation_does_not_fill_is_refused() -> None:
    with pytest.raises(ValueError, match="BATON_SOMETHING_ELSE"):
        fill_placeholders({"realm": "x", "displayName": "${BATON_SOMETHING_ELSE}"}, {"BATON_PUBLIC_URL": "http://h"})


def test_the_operator_names_the_password_and_adds_otp_only_after_the_otp_step(operator_realm: EmulationRealm) -> None:
    without = operator_realm.id_token("omar")
    with operator_realm.attribute_changed("omar", "second_factor", ["on"]):
        with_otp = operator_realm.id_token("omar", otp=True)

    assert without["amr"] == ["pwd"]
    assert with_otp["amr"] == ["pwd", "otp"]
    assert with_otp["sub"] == without["sub"]  # the same identity, with and without the second factor
    assert (with_otp["iss"], with_otp["aud"]) == (operator_realm.issuer, operator_realm.client_id)
    assert (with_otp["email"], with_otp["email_verified"], with_otp["name"]) == (
        "omar@acme.example",
        True,
        "Omar Haddad",
    )
    assert isinstance(with_otp["auth_time"], int)


def test_an_operator_account_without_the_second_factor_is_never_asked_for_it(operator_realm: EmulationRealm) -> None:
    claims = operator_realm.id_token("ana")
    assert (claims["amr"], claims["email"]) == (["pwd"], "ana@acme.example")


def test_an_entra_tenant_sends_the_v2_claims_of_its_tenant(entra_acme_realm: EmulationRealm) -> None:
    """AC-384 (in part: no real-tenant dates): The stand-ins prove the rules, and the real tenants are recorded."""
    claims = entra_acme_realm.id_token("omar@acme.example")

    assert claims["iss"] == entra_acme_realm.issuer.rstrip("/")
    assert entra_acme_realm.issuer.endswith(f"/realms/{TENANT_ACME}")  # <authority>/<tenant id>
    assert (claims["tid"], claims["ver"], claims["aud"]) == (TENANT_ACME, "2.0", entra_acme_realm.client_id)
    assert claims["oid"] == "8d4f2c1a-6b3e-4f5a-9c7d-1e2f3a4b5c6d"
    assert claims["oid"] != claims["sub"]  # the object id is stable across apps; sub is Keycloak's own
    assert claims["groups"] == [SG_PAYMENTS]
    assert (claims["xms_edov"], claims["acct"]) == (True, 0)
    assert (claims["email"], claims["preferred_username"], claims["name"]) == (
        "omar@acme.example",
        "omar@acme.example",
        "Omar Haddad",
    )
    assert "email_verified" not in claims  # Entra never says it; xms_edov does
    assert isinstance(claims["auth_time"], int)


def test_an_entra_app_role_reaches_the_roles_claim(entra_acme_realm: EmulationRealm) -> None:
    claims = entra_acme_realm.id_token("cara@acme.example")
    assert (claims["roles"], claims["groups"]) == (["Ledger.Lead"], [SG_LEDGER])


def test_an_entra_account_in_too_many_groups_sends_the_overage_instead(entra_acme_realm: EmulationRealm) -> None:
    claims = entra_acme_realm.id_token("raj@acme.example")

    assert "groups" not in claims
    assert claims["_claim_names"] == {"groups": "src1"}
    assert claims["_claim_sources"]["src1"]["endpoint"].startswith("https://graph.microsoft.com/")


def test_an_entra_guest_and_an_unverified_email_owner_say_so(entra_acme_realm: EmulationRealm) -> None:
    guest = entra_acme_realm.id_token("vic_partner.example#ext#@acme.example")
    unverified = entra_acme_realm.id_token("sam2@acme.example")

    assert (guest["acct"], guest["xms_edov"], guest["email"]) == (1, False, "vic@partner.example")
    assert (unverified["acct"], unverified["xms_edov"]) == (0, False)


def test_a_second_identity_with_a_members_email_has_its_own_object_id(entra_acme_realm: EmulationRealm) -> None:
    ana = entra_acme_realm.id_token("ana@acme.example")
    other = entra_acme_realm.id_token("ana.ruiz@acme.example")
    assert other["name"] == ana["name"] == "Ana Ruiz"
    assert (other["oid"] != ana["oid"], other["sub"] != ana["sub"], other["email"]) == (
        True,
        True,
        "ana.ruiz@acme.example",
    )


def test_the_other_tenant_signs_the_same_object_id_and_email_under_its_own_tenant(
    entra_acme_realm: EmulationRealm, entra_other_realm: EmulationRealm
) -> None:
    acme = entra_acme_realm.id_token("omar@acme.example")
    impostor = entra_other_realm.id_token("omar@acme.example")

    assert (impostor["oid"], impostor["email"], impostor["aud"]) == (acme["oid"], acme["email"], acme["aud"])
    assert (impostor["tid"], impostor["iss"]) == (TENANT_OTHER, entra_other_realm.issuer)
    assert impostor["iss"] != acme["iss"]


def test_a_workspace_account_carries_its_hosted_domain_and_no_groups(google_realm: EmulationRealm) -> None:
    """AC-384 (in part: no real-tenant dates): The stand-ins prove the rules, and the real tenants are recorded."""
    claims = google_realm.id_token("priya@lumen-research.example")

    assert (claims["hd"], claims["email"], claims["email_verified"]) == (
        "lumen-research.example",
        "priya@lumen-research.example",
        True,
    )
    assert claims["aud"] == google_realm.client_id
    assert claims["aud"].endswith(".apps.googleusercontent.com")
    assert {"groups", "roles", "auth_time"}.isdisjoint(claims)  # Google sends no groups, auth_time only if asked


def test_a_consumer_google_account_has_no_hosted_domain(google_realm: EmulationRealm) -> None:
    claims = google_realm.id_token("jordan@gmail.example")
    assert "hd" not in claims
    assert claims["email_verified"] is True


def test_google_says_when_a_workspace_email_is_not_verified(google_realm: EmulationRealm) -> None:
    unverified = google_realm.id_token("ivy@lumen-research.example")
    other_domain = google_realm.id_token("otto@other-agency.example")
    assert (unverified["hd"], unverified["email_verified"]) == ("lumen-research.example", False)
    assert other_domain["hd"] == "other-agency.example"


def test_another_oidc_provider_sends_standard_claims_and_group_names(acme_oidc_realm: EmulationRealm) -> None:
    lea = acme_oidc_realm.id_token("lea")
    cara = acme_oidc_realm.id_token("cara")
    unverified = acme_oidc_realm.id_token("sam2")

    assert (lea["groups"], cara["groups"]) == (["payments"], ["ledger"])
    assert (lea["email"], lea["email_verified"], lea["name"]) == ("lea@acme.example", True, "Lea Park")
    assert isinstance(lea["auth_time"], int)
    assert unverified["email_verified"] is False
    assert "groups" not in unverified


def test_the_audience_switch_issues_id_tokens_for_another_audience(acme_oidc_realm: EmulationRealm) -> None:
    with acme_oidc_realm.id_tokens_for_audience("another-app"):
        switched = acme_oidc_realm.id_token("lea")
    restored = acme_oidc_realm.id_token("lea")
    assert (switched["aud"], restored["aud"]) == ("another-app", acme_oidc_realm.client_id)


def test_the_expiry_switch_issues_id_tokens_expired_past_the_leeway(acme_oidc_realm: EmulationRealm) -> None:
    with acme_oidc_realm.expired_id_tokens():
        expired = acme_oidc_realm.id_token("lea")
    restored = acme_oidc_realm.id_token("lea")

    assert expired["exp"] < expired["iat"] - LEEWAY_SECONDS
    assert expired["exp"] < time.time() - LEEWAY_SECONDS
    assert restored["exp"] > restored["iat"]


def test_the_id_token_carries_the_nonce_the_authorization_request_sent(acme_oidc_realm: EmulationRealm) -> None:
    assert acme_oidc_realm.id_token("lea", nonce="a-nonce-baton-never-sent")["nonce"] == "a-nonce-baton-never-sent"


def test_a_person_removed_at_the_provider_gets_no_code(entra_acme_realm: EmulationRealm) -> None:
    entra_acme_realm.disable("ben@acme.example")
    try:
        with pytest.raises(AssertionError, match=r"did not send ben@acme\.example back"):
            entra_acme_realm.id_token("ben@acme.example")
    finally:
        entra_acme_realm.enable("ben@acme.example")
    assert entra_acme_realm.id_token("ben@acme.example")["email"] == "ben@acme.example"
