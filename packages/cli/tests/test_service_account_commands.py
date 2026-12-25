"""Service accounts from the CLI (R17.2, R17.3, OQ-14): an admin with the admin token of ``baton login --admin`` lists
and creates them and issues their tokens, each at most 365 days and shown once, against the contract-checked server.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from baton_cli_testing import golden
from baton_cli_testing.cli import PROJECT, Baton, signed_in

if TYPE_CHECKING:
    from baton_cli_testing.contract import ApiServer

DIGEST = {
    "id": "sva_01jfb0q4z6x8n2m4k6h8g0f2d4",
    "name": "Weekly research digest",
    "status": "active",
    "created_at": "2026-12-24T11:00:00Z",
    "version": 1,
}
FORGE = {
    "id": "sva_01jfb0q4z6x8n2m4k6h8g0f2d5",
    "name": "Forge",
    "status": "disabled",
    "created_at": "2026-12-20T17:00:00Z",
    "version": 2,
}
SECRET = "btn_svc_" + "4Gq7" * 10 + "a9Z" + "_" + "k2P9xQ"
ISSUED = {
    "token": SECRET,
    "token_info": {
        "id": "tok_01jfb0q4z6x8n2m4k6h8g0f2d6",
        "kind": "service",
        "scopes": ["read", "claims"],
        "device": None,
        "session": None,
        "created_at": "2026-12-25T09:30:00Z",
        "expires_at": "2027-12-25T09:30:00Z",
        "last_used_at": None,
        "revoked_at": None,
        "revoked_reason": None,
    },
}
MARKET_STUDY = {"project": {"id": PROJECT, "key": "acme/market-study", "name": "Market study"}}


@pytest.fixture
def baton(sandbox: dict[str, str], api: ApiServer, tmp_path: Path) -> Baton:
    return signed_in(sandbox, api.origin, tmp_path)


def test_an_admin_lists_the_service_accounts_of_every_page_with_status_and_creation(
    baton: Baton, api: ApiServer
) -> None:
    api.answer("listServiceAccounts", {"items": [FORGE], "next_cursor": "c2"})
    api.answer("listServiceAccounts", {"items": [DIGEST], "next_cursor": None})

    code, out, err = baton.with_admin_token()("service-account", "ls")

    assert (code, err) == (0, "")
    golden.check("service-account-ls", out)
    pages = api.calls("listServiceAccounts")
    assert [page.path for page in pages] == ["/v1/service-accounts", "/v1/service-accounts?cursor=c2"]
    assert {page.headers["authorization"] for page in pages} == {"Bearer btn_adm_secret"}


def test_an_admin_creates_a_service_account_and_is_told_how_to_issue_its_token(baton: Baton, api: ApiServer) -> None:
    api.answer("createServiceAccount", DIGEST)

    code, out, err = baton.with_admin_token()("service-account", "create", "Weekly research digest")

    assert (code, err) == (0, "")
    golden.check("service-account-create", out)
    (call,) = api.calls("createServiceAccount")
    assert (call.body, call.headers["authorization"]) == ({"name": "Weekly research digest"}, "Bearer btn_adm_secret")


def test_a_member_without_an_admin_token_makes_no_service_account_and_nothing_is_sent(
    baton: Baton, api: ApiServer
) -> None:
    code, out, err = baton("service-account", "create", "Weekly research digest")

    assert (code, out) == (2, "")
    assert err == (
        "baton: only an admin of the organization manages service accounts and their tokens, with an admin token "
        "that lasts one hour: if you are one, run baton login --admin, then run the command again; if not, ask one "
        "of your admins\n"
    )
    assert api.calls("createServiceAccount") == []


def test_an_admin_token_of_someone_who_is_no_admin_any_more_is_refused_by_the_server_and_says_who_may(
    baton: Baton, api: ApiServer
) -> None:
    api.problem("createServiceAccount", 403, "forbidden", detail="This needs an organization admin.")

    code, out, err = baton.with_admin_token()("service-account", "create", "Weekly research digest")

    assert (code, out) == (2, "")
    assert err == (
        "baton: This needs an organization admin. No service account was created: ask an admin of your organization.\n"
    )


def test_an_admin_issues_a_token_that_prints_alone_on_standard_output_once_and_never_on_standard_error(
    baton: Baton, api: ApiServer
) -> None:
    api.answer("resolveProject", MARKET_STUDY)
    api.answer("createServiceAccountToken", ISSUED)

    code, out, err = baton.with_admin_token()(
        "service-account",
        "token",
        DIGEST["id"],
        "--scope",
        "read",
        "--scope",
        "claims",
        "--project",
        "acme/market-study",
        "--days",
        "365",
        "--debug",
    )

    assert (code, out) == (0, f"{SECRET}\n")
    golden.check("service-account-token", err)
    assert (out + err).count(SECRET) == 1
    (call,) = api.calls("createServiceAccountToken")
    assert call.path == f"/v1/service-accounts/{DIGEST['id']}/tokens"
    assert call.body == {"scopes": ["read", "claims"], "project_ids": [PROJECT], "expires_in_days": 365}
    assert call.headers["authorization"] == "Bearer btn_adm_secret"


def test_a_token_for_every_project_says_so_and_json_prints_the_api_answer_with_its_secret_once(
    baton: Baton, api: ApiServer
) -> None:
    api.answer("createServiceAccountToken", ISSUED)

    code, out, err = baton.with_admin_token()(
        "service-account", "token", DIGEST["id"], "--scope", "read", "--days", "30", "--json"
    )

    assert (code, err) == (0, "")
    assert json.loads(out) == ISSUED
    assert api.calls("createServiceAccountToken")[0].body == {"scopes": ["read"], "expires_in_days": 30}


@pytest.mark.parametrize("days", ["366", "0"])
def test_a_lifetime_outside_1_to_365_days_is_refused_before_anything_is_sent(
    baton: Baton, api: ApiServer, days: str
) -> None:
    code, out, err = baton.with_admin_token()(
        "service-account", "token", DIGEST["id"], "--scope", "read", "--days", days
    )

    assert (code, out) == (2, "")
    assert err == "baton: --days is 1 to 365: a service account's token lasts at most 365 days\n"
    assert api.calls("createServiceAccountToken") == []


def test_inside_an_agent_session_no_service_account_token_is_issued(baton: Baton, api: ApiServer) -> None:
    code, out, err = baton.with_admin_token().in_agent_session()(
        "service-account", "token", DIGEST["id"], "--scope", "read", "--days", "30"
    )

    assert (code, out) == (2, "")
    assert err == (
        "baton: only a person manages service accounts and their tokens, with their own sign-in: run baton "
        "service-account token in your own terminal, outside the agent session\n"
    )
    assert api.calls("createServiceAccountToken") == []


def test_an_admin_disables_a_service_account_against_its_version_and_every_token_it_holds_ends(
    baton: Baton, api: ApiServer
) -> None:
    api.answer("listServiceAccounts", {"items": [FORGE, DIGEST], "next_cursor": None})
    api.answer("updateServiceAccount", {**DIGEST, "status": "disabled", "version": 2})

    code, out, err = baton.with_admin_token()(
        "service-account", "disable", DIGEST["id"], "--reason", "The digest moved to another program"
    )

    assert (code, err) == (0, "")
    golden.check("service-account-disable", out)
    (call,) = api.calls("updateServiceAccount")
    assert call.path == f"/v1/service-accounts/{DIGEST['id']}"
    assert call.body == {"status": "disabled", "reason": "The digest moved to another program"}
    assert (call.headers["if-match"], call.headers["authorization"]) == ('"1"', "Bearer btn_adm_secret")


def test_an_admin_enables_a_disabled_service_account_and_is_told_its_old_tokens_stay_revoked(
    baton: Baton, api: ApiServer
) -> None:
    api.answer("listServiceAccounts", {"items": [FORGE], "next_cursor": None})
    api.answer("updateServiceAccount", {**FORGE, "status": "active", "version": 3})

    code, out, _ = baton.with_admin_token()("service-account", "enable", FORGE["id"], "--reason", "Forge runs again")

    assert code == 0
    assert out == (
        "Enabled the service account Forge (sva_01jfb0q4z6x8n2m4k6h8g0f2d5). Its old tokens stay revoked: issue a "
        "new one with baton service-account token sva_01jfb0q4z6x8n2m4k6h8g0f2d5.\n"
    )
    (call,) = api.calls("updateServiceAccount")
    assert (call.body["status"], call.headers["if-match"]) == ("active", '"2"')


def test_disabling_a_service_account_that_is_not_listed_changes_nothing(baton: Baton, api: ApiServer) -> None:
    api.answer("listServiceAccounts", {"items": [FORGE], "next_cursor": None})

    code, out, err = baton.with_admin_token()(
        "service-account", "disable", DIGEST["id"], "--reason", "The digest moved to another program"
    )

    assert (code, out) == (4, "")
    assert err == f"baton: no service account {DIGEST['id']}: baton service-account ls lists them\n"
    assert api.calls("updateServiceAccount") == []


def test_disabling_with_a_reason_under_ten_characters_is_refused_before_anything_is_sent(
    baton: Baton, api: ApiServer
) -> None:
    code, out, err = baton.with_admin_token()("service-account", "disable", DIGEST["id"], "--reason", "moved")

    assert (code, out) == (2, "")
    assert err == "baton: --reason needs at least 10 characters: say why the service account changes\n"
    assert api.calls("listServiceAccounts") == []
