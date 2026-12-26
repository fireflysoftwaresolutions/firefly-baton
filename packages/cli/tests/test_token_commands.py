"""A member's tokens from the CLI, and with the admin token everyone's (R17.2 to R17.4): listing them without their
secrets, and revoking one with a reason, against the contract-checked server."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from baton_cli_testing import golden
from baton_cli_testing.cli import Baton, signed_in

if TYPE_CHECKING:
    from baton_cli_testing.contract import ApiServer

DELEGATED = {
    "id": "tok_01jfb0q4z6x8n2m4k6h8g0f2d4",
    "kind": "delegated",
    "scopes": ["read", "claims", "work"],
    "device": None,
    "session": None,
    "created_at": "2026-12-25T09:30:12Z",
    "expires_at": "2027-01-24T09:30:12Z",
    "last_used_at": "2026-12-25T10:02:45Z",
    "revoked_at": None,
    "revoked_reason": None,
}
DEVICE = {
    "id": "tok_01jfb0q4z6x8n2m4k6h8g0f2d5",
    "kind": "device",
    "scopes": ["read", "claims", "work", "plans", "ledger", "handoffs", "inbox"],
    "device": "dev_01jfb0q4z6x8n2m4k6h8g0f2d4",
    "session": None,
    "created_at": "2026-12-20T17:00:00Z",
    "expires_at": "2027-03-20T17:00:00Z",
    "last_used_at": None,
    "revoked_at": "2026-12-21T08:15:00Z",
    "revoked_reason": "logout",
}
SERVICE = {
    "id": "tok_01jfb0q4z6x8n2m4k6h8g0f2d6",
    "kind": "service",
    "scopes": ["read"],
    "device": None,
    "session": None,
    "created_at": "2026-12-24T11:00:00Z",
    "expires_at": "2027-12-24T11:00:00Z",
    "last_used_at": None,
    "revoked_at": None,
    "revoked_reason": None,
}


@pytest.fixture
def baton(sandbox: dict[str, str], api: ApiServer, tmp_path: Path) -> Baton:
    return signed_in(sandbox, api.origin, tmp_path)


def test_a_member_lists_her_tokens_of_every_page_with_kind_scopes_last_use_and_end(
    baton: Baton, api: ApiServer
) -> None:
    api.answer("listTokens", {"items": [DELEGATED], "next_cursor": "c2"})
    api.answer("listTokens", {"items": [DEVICE], "next_cursor": None})

    code, out, err = baton("token", "ls")

    assert (code, err) == (0, "")
    golden.check("token-ls", out)
    pages = api.calls("listTokens")
    assert [page.path for page in pages] == ["/v1/tokens", "/v1/tokens?cursor=c2"]
    assert {page.headers["authorization"] for page in pages} == {"Bearer btn_dev_secret"}


def test_an_admin_lists_every_service_accounts_token_with_the_admin_token(baton: Baton, api: ApiServer) -> None:
    api.answer("listTokens", {"items": [SERVICE], "next_cursor": None})

    code, out, _ = baton.with_admin_token()("token", "ls", "--admin", "--kind", "service")

    assert code == 0
    assert out == "tok_01jfb0q4z6x8n2m4k6h8g0f2d6  service  read  never used  expires 2027-12-24 11:00\n"
    (call,) = api.calls("listTokens")
    assert (call.path, call.headers["authorization"]) == ("/v1/tokens?kind=service", "Bearer btn_adm_secret")


def test_no_token_of_the_kind_asked_says_so(baton: Baton, api: ApiServer) -> None:
    api.answer("listTokens", {"items": [], "next_cursor": None})

    assert baton("token", "ls", "--kind", "delegated") == (0, "No delegated tokens.\n", "")


def test_the_tokens_print_as_the_api_answers_them_with_json_and_never_with_a_secret(
    baton: Baton, api: ApiServer
) -> None:
    api.answer("listTokens", {"items": [DELEGATED], "next_cursor": None})

    code, out, _ = baton("token", "ls", "--json")

    assert code == 0
    assert json.loads(out) == {"items": [DELEGATED]}


def test_listing_everyones_tokens_without_an_admin_token_is_refused_before_anything_is_sent(
    baton: Baton, api: ApiServer
) -> None:
    code, out, err = baton("token", "ls", "--admin")

    assert (code, out) == (2, "")
    assert err == (
        "baton: only an admin of the organization reads or revokes everyone's tokens, with an admin token that lasts "
        "one hour: if you are one, run baton login --admin, then run the command again; if not, ask one of your "
        "admins\n"
    )
    assert api.calls("listTokens") == []


def test_a_member_revokes_her_delegated_token_with_a_reason(baton: Baton, api: ApiServer) -> None:
    api.answer("revokeToken", {**DELEGATED, "revoked_at": "2026-12-25T11:00:00Z", "revoked_reason": "logout"})

    code, out, err = baton("token", "revoke", DELEGATED["id"], "--reason", "The digest job moved to another program")

    assert (code, err) == (0, "")
    golden.check("token-revoke", out)
    (call,) = api.calls("revokeToken")
    assert call.path == f"/v1/tokens/{DELEGATED['id']}:revoke"
    assert call.body == {"reason": "The digest job moved to another program"}
    assert call.headers["authorization"] == "Bearer btn_dev_secret"


def test_a_token_reported_compromised_is_revoked_with_the_report_and_an_admin_revokes_with_the_admin_token(
    baton: Baton, api: ApiServer
) -> None:
    api.answer("revokeToken", {**SERVICE, "revoked_at": "2026-12-25T11:00:00Z", "revoked_reason": "compromised"})

    code, out, _ = baton.with_admin_token()(
        "token", "revoke", SERVICE["id"], "--admin", "--compromised", "--reason", "The token was pasted in a ticket"
    )

    assert code == 0
    assert out == (
        "Revoked the service token tok_01jfb0q4z6x8n2m4k6h8g0f2d6, reported compromised: it stops working within 5 "
        "seconds, and the sessions that use it end.\n"
    )
    (call,) = api.calls("revokeToken")
    assert call.body == {"reason": "The token was pasted in a ticket", "compromised": True}
    assert call.headers["authorization"] == "Bearer btn_adm_secret"


@pytest.mark.parametrize(
    ("arguments", "said"),
    [
        (
            ("tok_01jfb0q4z6x8n2m4k6h8g0f2d4", "--reason", "rotated"),
            "baton: --reason needs at least 10 characters: say why the token ends\n",
        ),
        (
            ("btn_del_secret", "--reason", "The digest job moved"),
            "baton: name the token by its tok_ id, never by its secret: baton token ls lists them\n",
        ),
    ],
    ids=["short-reason", "not-a-token-id"],
)
def test_a_short_reason_or_a_name_that_is_no_token_id_is_refused_before_anything_is_sent(
    baton: Baton, api: ApiServer, arguments: tuple[str, ...], said: str
) -> None:
    code, out, err = baton("token", "revoke", *arguments)

    assert (code, out, err) == (2, "", said)
    assert api.calls("revokeToken") == []


def test_inside_an_agent_session_revoking_a_token_is_refused_before_anything_is_sent(
    baton: Baton, api: ApiServer
) -> None:
    code, out, err = baton.in_agent_session()("token", "revoke", DELEGATED["id"], "--reason", "The digest job moved")

    assert (code, out) == (2, "")
    assert err == (
        "baton: only a person revokes a token, with their own sign-in: run baton token revoke in your own terminal, "
        "outside the agent session\n"
    )
    assert api.calls("revokeToken") == []


def test_a_token_revoked_already_is_left_as_it_is_and_exits_with_a_conflict(baton: Baton, api: ApiServer) -> None:
    api.problem("revokeToken", 409, "token-revoked", detail="The token is already revoked.")

    code, out, err = baton("token", "revoke", DEVICE["id"], "--reason", "Sold the old laptop")

    assert (code, out) == (3, "")
    assert err == f"baton: {DEVICE['id']} was revoked already, so nothing changed.\n"


def test_a_token_that_is_not_yours_reads_as_unknown_and_says_where_to_look(baton: Baton, api: ApiServer) -> None:
    api.problem("revokeToken", 404, "not-found", detail="No such token.")

    code, out, err = baton("token", "revoke", SERVICE["id"], "--reason", "Nobody uses it any more")

    assert (code, out) == (4, "")
    assert err == (
        f"baton: no token {SERVICE['id']} that you may revoke: baton token ls lists yours, and an admin's "
        "baton token ls --admin lists everyone's\n"
    )
