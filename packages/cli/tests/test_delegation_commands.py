"""Delegations from the CLI (OQ-14, D11, R17.3): a member lets a service account's program act for her on a job she
asked for, lists and revokes what she granted; the program, with its service account's token, obtains the delegated
token, shown once. Against the contract-checked server."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from baton_cli_testing import golden
from baton_cli_testing.cli import MEMBER, PROJECT, Baton, signed_in

if TYPE_CHECKING:
    from baton_cli_testing.contract import ApiServer

ACCOUNT = "sva_01jfb0q4z6x8n2m4k6h8g0f2d4"
ANA = {"id": MEMBER, "display_name": "Ana Ruiz"}
GRANTED = {
    "id": "dlg_01jfb0q4z6x8n2m4k6h8g0f2d4",
    "member": ANA,
    "service_account": ACCOUNT,
    "scopes": ["read", "claims", "work"],
    "projects": [PROJECT],
    "expires_at": "2027-01-24T09:30:00Z",
    "revoked_at": None,
}
ENDED = {
    "id": "dlg_01jfb0q4z6x8n2m4k6h8g0f2d5",
    "member": ANA,
    "service_account": "sva_01jfb0q4z6x8n2m4k6h8g0f2d5",
    "scopes": ["read"],
    "projects": [PROJECT, "prj_01jfb0q4z6x8n2m4k6h8g0f2d5"],
    "expires_at": "2027-01-10T08:00:00Z",
    "revoked_at": "2026-12-26T10:00:00Z",
}
MARKET_STUDY = {"project": {"id": PROJECT, "key": "acme/market-study", "name": "Market study"}}
SERVICE_SECRET = "btn_svc_" + "S" * 43 + "_" + "svc001"
SECRET = "btn_del_" + "7hQ2" * 10 + "m4N" + "_" + "Zr8w3K"
ISSUED = {
    "token": SECRET,
    "token_info": {
        "id": "tok_01jfb0q4z6x8n2m4k6h8g0f2d7",
        "kind": "delegated",
        "scopes": ["read", "claims", "work"],
        "device": None,
        "session": None,
        "created_at": "2026-12-25T09:31:00Z",
        "expires_at": "2027-01-24T09:30:00Z",
        "last_used_at": None,
        "revoked_at": None,
        "revoked_reason": None,
    },
}


@pytest.fixture
def baton(sandbox: dict[str, str], api: ApiServer, tmp_path: Path) -> Baton:
    return signed_in(sandbox, api.origin, tmp_path)


def program(baton: Baton) -> Baton:
    """The operator's program: the service account's token in BATON_TOKEN, for the server in BATON_URL."""
    baton.env.update(BATON_URL=baton.origin, BATON_TOKEN=SERVICE_SECRET)
    return baton


def test_a_member_lets_a_service_account_act_for_her_on_a_project_and_is_told_how_its_program_gets_the_token(
    baton: Baton, api: ApiServer
) -> None:
    api.answer("resolveProject", MARKET_STUDY)
    api.answer("createDelegation", GRANTED)

    code, out, err = baton(
        "delegation",
        "grant",
        ACCOUNT,
        "--scope",
        "read",
        "--scope",
        "claims",
        "--scope",
        "work",
        "--project",
        "acme/market-study",
        "--days",
        "30",
    )

    assert (code, err) == (0, "")
    golden.check("delegation-grant", out)
    (call,) = api.calls("createDelegation")
    assert call.body == {
        "service_account": ACCOUNT,
        "scopes": ["read", "claims", "work"],
        "projects": [PROJECT],
        "expires_in_days": 30,
    }
    assert call.headers["authorization"] == "Bearer btn_dev_secret"


def test_a_delegation_longer_than_30_days_is_refused_before_anything_is_sent(baton: Baton, api: ApiServer) -> None:
    code, out, err = baton("delegation", "grant", ACCOUNT, "--scope", "read", "--project", PROJECT, "--days", "31")

    assert (code, out) == (2, "")
    assert err == "baton: --days is 1 to 30: a delegation lasts at most 30 days\n"
    assert api.calls("createDelegation") == []


def test_inside_an_agent_session_no_delegation_is_granted(baton: Baton, api: ApiServer) -> None:
    code, out, err = baton.in_agent_session()(
        "delegation", "grant", ACCOUNT, "--scope", "read", "--project", PROJECT, "--days", "7"
    )

    assert (code, out) == (2, "")
    assert err == (
        "baton: only a person lets a program act for them, with their own sign-in: run baton delegation grant in "
        "your own terminal, outside the agent session\n"
    )
    assert api.calls("createDelegation") == []


def test_a_member_lists_her_delegations_of_every_page_with_their_reach_and_end(baton: Baton, api: ApiServer) -> None:
    api.answer("listDelegations", {"items": [GRANTED], "next_cursor": "c2"})
    api.answer("listDelegations", {"items": [ENDED], "next_cursor": None})

    code, out, err = baton("delegation", "ls")

    assert (code, err) == (0, "")
    golden.check("delegation-ls", out)
    assert [page.path for page in api.calls("listDelegations")] == ["/v1/delegations", "/v1/delegations?cursor=c2"]


def test_a_member_revokes_a_delegation_and_its_tokens(baton: Baton, api: ApiServer) -> None:
    api.answer("revokeDelegation", {**GRANTED, "revoked_at": "2026-12-26T10:00:00Z"})

    code, out, err = baton("delegation", "revoke", GRANTED["id"])

    assert (code, err) == (0, "")
    golden.check("delegation-revoke", out)
    assert api.calls("revokeDelegation")[0].path == f"/v1/delegations/{GRANTED['id']}:revoke"


def test_inside_an_agent_session_no_delegation_is_revoked(baton: Baton, api: ApiServer) -> None:
    code, out, err = baton.in_agent_session()("delegation", "revoke", GRANTED["id"])

    assert (code, out) == (2, "")
    assert err == (
        "baton: only a person revokes a delegation, with their own sign-in: run baton delegation revoke in your own "
        "terminal, outside the agent session\n"
    )
    assert api.calls("revokeDelegation") == []


def test_the_program_obtains_the_delegated_token_with_its_service_token_and_it_prints_once_alone(
    baton: Baton, api: ApiServer
) -> None:
    api.answer("createDelegatedToken", ISSUED)

    code, out, err = program(baton)("delegation", "token", GRANTED["id"], "--debug")

    assert (code, out) == (0, f"{SECRET}\n")
    golden.check("delegation-token", err)
    assert (out + err).count(SECRET) == 1
    (call,) = api.calls("createDelegatedToken")
    assert call.path == f"/v1/delegations/{GRANTED['id']}/tokens"
    assert call.headers["authorization"] == f"Bearer {SERVICE_SECRET}"


def test_the_delegated_token_prints_as_the_api_answers_it_with_json(baton: Baton, api: ApiServer) -> None:
    api.answer("createDelegatedToken", ISSUED)

    code, out, err = program(baton)("delegation", "token", GRANTED["id"], "--json")

    assert (code, err) == (0, "")
    assert json.loads(out) == ISSUED


def test_a_delegation_of_another_service_account_or_a_members_own_token_finds_none_and_says_which_token_to_send(
    baton: Baton, api: ApiServer
) -> None:
    api.problem("createDelegatedToken", 404, "not-found", detail="No such delegation.")

    code, out, err = baton("delegation", "token", GRANTED["id"])

    assert (code, out) == (4, "")
    assert err == (
        f"baton: no delegation {GRANTED['id']} to this service account: run baton delegation token with the "
        "service account's own token in BATON_TOKEN and the server in BATON_URL\n"
    )
