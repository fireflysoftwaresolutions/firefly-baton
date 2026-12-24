"""Inviting people to the organization from the CLI (R16.4, D401, D402): open invitations, a new one by email, and
revoking one, with the admin token and only outside an agent session, against the contract-checked server."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from baton_cli_testing.cli import Baton, signed_in

if TYPE_CHECKING:
    from baton_cli_testing.contract import ApiServer

LEA = {"id": "mbr_01jfb0q4z6x8n2m4k6h8g0f2d4", "display_name": "Lea Park"}
SAM = {"id": "mbr_01jfb0q4z6x8n2m4k6h8g0f2d5", "display_name": "Sam Okafor"}
ANA = {
    "id": "inv_01jfb0q4z6x8n2m4k6h8g0f2d4",
    "email": "ana@acme.example",
    "org_role": "member",
    "expires_at": "2027-01-05T09:30:00Z",
    "invited_by": LEA,
}
BEN = {
    "id": "inv_01jfb0q4z6x8n2m4k6h8g0f2d5",
    "email": "ben@acme.example",
    "org_role": "auditor",
    "team": "team_01jfb0q4z6x8n2m4k6h8g0f2d4",
    "team_role": "lead",
    "expires_at": "2027-01-04T17:00:00Z",
    "invited_by": SAM,
}
RESEARCH = {"id": "team_01jfb0q4z6x8n2m4k6h8g0f2d4", "name": "Research", "archived": False, "version": 3}


@pytest.fixture
def baton(sandbox: dict[str, str], api: ApiServer, tmp_path: Path) -> Baton:
    return signed_in(sandbox, api.origin, tmp_path)


def test_an_admin_lists_the_open_invitations_of_every_page_with_email_role_team_inviter_and_expiry(
    baton: Baton, api: ApiServer
) -> None:
    api.answer("listInvitations", {"items": [ANA], "next_cursor": "c2"})
    api.answer("listInvitations", {"items": [BEN], "next_cursor": None})
    api.answer("listTeams", {"items": [RESEARCH], "next_cursor": None})

    code, out, _ = baton.with_admin_token()("invite", "ls")

    assert code == 0
    assert out == (
        "inv_01jfb0q4z6x8n2m4k6h8g0f2d4  ana@acme.example  member   -                 by Lea Park    "
        "expires 2027-01-05 09:30\n"
        "inv_01jfb0q4z6x8n2m4k6h8g0f2d5  ben@acme.example  auditor  lead of Research  by Sam Okafor  "
        "expires 2027-01-04 17:00\n"
    )
    pages = api.calls("listInvitations")
    assert [page.path for page in pages] == ["/v1/invitations", "/v1/invitations?cursor=c2"]
    assert {page.headers["authorization"] for page in pages} == {"Bearer btn_adm_secret"}


@pytest.mark.parametrize(
    ("invited_by", "said"),
    [({**LEA, "former": True}, "by Lea Park (former member)"), (None, "by baton-server bootstrap")],
    ids=["former-member", "bootstrap"],
)
def test_an_inviter_who_left_reads_as_a_former_member_and_the_first_admins_invitation_names_the_bootstrap(
    baton: Baton, api: ApiServer, invited_by: object, said: str
) -> None:
    api.answer("listInvitations", {"items": [{**ANA, "invited_by": invited_by}], "next_cursor": None})

    code, out, _ = baton.with_admin_token()("invite", "ls")

    assert code == 0
    assert out == f"{ANA['id']}  ana@acme.example  member  -  {said}  expires 2027-01-05 09:30\n"


def test_a_server_that_does_not_say_who_invited_still_lists_the_invitations_and_the_column_says_so(
    baton: Baton, api: ApiServer
) -> None:
    older = {key: value for key, value in ANA.items() if key != "invited_by"}
    api.answer("listInvitations", {"items": [older], "next_cursor": None}, raw=True)

    code, out, _ = baton.with_admin_token()("invite", "ls")

    assert (code, out) == (
        0,
        f"{ANA['id']}  ana@acme.example  member  -  inviter unknown (older server)  expires 2027-01-05 09:30\n",
    )


def test_invite_ls_refuses_as_of_since_invitations_keep_no_history(
    baton: Baton, api: ApiServer, capsys: pytest.CaptureFixture[str]
) -> None:
    api.answer("listInvitations", {"items": [BEN], "next_cursor": None})
    api.answer("listTeams", {"items": [RESEARCH], "next_cursor": None})

    code, out, _ = baton.with_admin_token()("invite", "ls", "--as-of", "1204330")

    assert code == 2
    assert out == ""
    assert "unrecognized arguments: --as-of 1204330" in capsys.readouterr().err  # argparse writes to sys.stderr
    assert api.calls("listInvitations") == []


def test_invite_ls_reads_the_team_names_as_they_are_now(baton: Baton, api: ApiServer) -> None:
    api.answer("listInvitations", {"items": [BEN], "next_cursor": None})
    api.answer("listTeams", {"items": [RESEARCH], "next_cursor": None})

    code, _, _ = baton.with_admin_token()("invite", "ls")

    assert code == 0
    assert api.calls("listTeams")[0].path == "/v1/teams"


def test_the_open_invitations_print_as_the_api_answers_them_with_json(baton: Baton, api: ApiServer) -> None:
    api.answer("listInvitations", {"items": [ANA], "next_cursor": None})

    code, out, _ = baton.with_admin_token()("invite", "ls", "--json")

    assert code == 0
    assert json.loads(out) == {"items": [ANA]}


def test_inviting_an_email_twice_answers_the_servers_already_member_and_sends_one_request_each_time(
    baton: Baton, api: ApiServer
) -> None:
    api.answer("createInvitation", {**ANA, "org_role": "auditor"})
    held = (
        "Ana Ruiz is a deactivated member of Acme. Reactivate them in People, then send them a link from "
        "Organization > Sign-in."
    )
    api.problem("createInvitation", 409, "already-member", detail=held)
    admin = baton.with_admin_token()

    first = admin("invite", "add", "ana@acme.example", "--role", "auditor")
    second = admin("invite", "add", "ana@acme.example", "--role", "auditor")

    assert first == (
        0,
        "Invited ana@acme.example as an auditor until 2027-01-05 09:30 (inv_01jfb0q4z6x8n2m4k6h8g0f2d4).\n"
        f"baton sends no email: ask them to sign in at {api.origin} with this address before then.\n",
        "",
    )
    code, out, err = second
    assert (code, out) == (3, "")
    assert err == f"baton: {held} Nobody was invited. People: {api.origin}/org/people\n"
    sent = api.calls("createInvitation")
    assert [call.body for call in sent] == [{"email": "ana@acme.example", "org_role": "auditor"}] * 2
    assert sent[0].headers["idempotency-key"] != sent[1].headers["idempotency-key"]


@pytest.mark.parametrize(
    ("named", "held", "revoke"),
    [
        ({"invitation": ANA["id"]}, f" ({ANA['id']})", ANA["id"]),
        ({}, "", "Ana@acme.example"),  # a server that leaves the id out: revoking by email still works
    ],
    ids=["names-the-invitation", "without-its-id"],
)
def test_inviting_an_email_with_an_open_invitation_names_it_from_the_refusal_and_says_what_to_do_next(
    baton: Baton, api: ApiServer, named: dict[str, str], held: str, revoke: str
) -> None:
    said = "That email has an open invitation. Withdraw it before you send a new one."
    api.problem("createInvitation", 409, "invitation-open", detail=said, **named)

    code, out, err = baton.with_admin_token()("invite", "add", "Ana@acme.example")

    assert (code, out) == (3, "")
    assert err == (
        f"baton: Ana@acme.example has an open invitation already{held}, so nobody was invited again. Withdraw it "
        f"with baton invite revoke {revoke}, then invite again, or wait until it expires (baton invite ls shows "
        "when).\n"
    )
    assert len(api.calls("createInvitation")) == 1
    assert api.calls("listInvitations") == []


def test_an_invitation_to_a_team_names_the_team_by_id_and_the_role_in_it(baton: Baton, api: ApiServer) -> None:
    api.answer("listTeams", {"items": [RESEARCH], "next_cursor": None})
    api.answer("createInvitation", BEN)

    code, out, _ = baton.with_admin_token()(
        "invite", "add", "ben@acme.example", "--role", "auditor", "--team", "research", "--team-role", "lead"
    )

    assert code == 0
    assert out.startswith("Invited ben@acme.example as an auditor, lead of Research, until 2027-01-04 17:00 ")
    assert api.calls("createInvitation")[0].body == {
        "email": "ben@acme.example",
        "org_role": "auditor",
        "team": RESEARCH["id"],
        "team_role": "lead",
    }


def test_a_team_role_without_a_team_is_refused_before_anything_is_sent(baton: Baton, api: ApiServer) -> None:
    code, _, err = baton.with_admin_token()("invite", "add", "ana@acme.example", "--team-role", "lead")

    assert code == 2
    assert err == "baton: --team-role needs --team: the team the person joins\n"
    assert api.requests == []


def test_an_admin_revokes_the_open_invitation_of_an_email_written_in_any_case(baton: Baton, api: ApiServer) -> None:
    api.answer("listInvitations", {"items": [BEN], "next_cursor": "c2"})
    api.answer("listInvitations", {"items": [ANA], "next_cursor": None})
    api.answer("deleteInvitation")

    code, out, _ = baton.with_admin_token()("invite", "revoke", " Ana@ACME.example ")

    assert code == 0
    assert out == f"Revoked the invitation of ana@acme.example ({ANA['id']}): nobody joins with it now.\n"
    assert [call.path for call in api.calls("deleteInvitation")] == [f"/v1/invitations/{ANA['id']}"]


def test_revoking_an_invitation_already_used_or_gone_says_it_is_not_open_and_exits_4(
    baton: Baton, api: ApiServer
) -> None:
    api.problem("deleteInvitation", 404, "not-found", detail="No such invitation.")

    code, out, err = baton.with_admin_token()("invite", "revoke", ANA["id"])

    assert (code, out) == (4, "")
    assert err == (
        f"baton: {ANA['id']} is not an open invitation: it was accepted, revoked or never existed, so nothing "
        "changed. baton invite ls lists the open ones.\n"
    )


def test_revoking_by_an_email_no_open_invitation_names_exits_4_and_deletes_nothing(
    baton: Baton, api: ApiServer
) -> None:
    api.answer("listInvitations", {"items": [BEN], "next_cursor": None})

    code, _, err = baton.with_admin_token()("invite", "revoke", "ana@acme.example")

    assert code == 4
    assert err == "baton: no open invitation for ana@acme.example: baton invite ls lists the open ones\n"
    assert api.calls("deleteInvitation") == []


def test_a_member_who_is_not_an_admin_gets_the_servers_refusal_in_plain_words_and_nobody_is_invited(
    baton: Baton, api: ApiServer
) -> None:
    api.problem("createInvitation", 403, "forbidden", detail="This operation needs an organization admin.")

    code, out, err = baton.with_admin_token()("invite", "add", "ana@acme.example")

    assert (code, out) == (2, "")
    assert err == (
        "baton: This operation needs an organization admin. Nobody was invited: ask an admin of your "
        "organization to invite them.\n"
    )
    assert len(api.calls("createInvitation")) == 1


@pytest.mark.parametrize("marker", ["BATON_SESSION", "CLAUDECODE", "CODEX_THREAD_ID"])
@pytest.mark.parametrize("action", [("ls",), ("add", "ana@acme.example"), ("revoke", "ana@acme.example")])
def test_an_agent_is_refused_with_the_person_wording_before_anything_is_sent(
    baton: Baton, api: ApiServer, marker: str, action: tuple[str, ...]
) -> None:
    baton.with_admin_token().env[marker] = "1"

    code, _, err = baton("invite", *action)

    assert code == 2
    assert err == (
        f"baton: only a person invites people, with their own sign-in: run baton invite {action[0]} in your own "
        "terminal, outside the agent session\n"
    )
    assert api.requests == []


def test_without_the_admin_token_the_device_token_is_never_sent_and_the_line_says_who_may_and_how(
    baton: Baton, api: ApiServer
) -> None:
    code, _, err = baton("invite", "add", "ana@acme.example")

    assert code == 2
    assert err == (
        "baton: only an admin of the organization manages invitations, with an admin token that lasts one hour: "
        "if you are one, run baton login --admin, then run the command again; if not, ask one of your admins\n"
    )
    assert api.requests == []


def test_an_email_that_starts_with_inv_is_revoked_by_email(baton: Baton, api: ApiServer) -> None:
    """Only a whole inv_ id is an id: inv_ops@acme.example is an address."""
    ops = {**ANA, "id": "inv_01jfb0q4z6x8n2m4k6h8g0f2d6", "email": "inv_ops@acme.example"}
    api.answer("listInvitations", {"items": [ops], "next_cursor": None})
    api.answer("deleteInvitation")

    code, out, _ = baton.with_admin_token()("invite", "revoke", "inv_ops@acme.example")

    assert code == 0
    assert [call.path for call in api.calls("deleteInvitation")] == [f"/v1/invitations/{ops['id']}"]
    assert out == f"Revoked the invitation of inv_ops@acme.example ({ops['id']}): nobody joins with it now.\n"


def test_one_email_matching_two_invitations_reports_what_happened_to_each(baton: Baton, api: ApiServer) -> None:
    """Straße and strasse compare equal once case-folded; the second was used meanwhile."""
    first = {**ANA, "id": "inv_01jfb0q4z6x8n2m4k6h8g0f2d7", "email": "strasse@acme.example"}
    second = {**ANA, "id": "inv_01jfb0q4z6x8n2m4k6h8g0f2d8", "email": "Straße@acme.example"}
    api.answer("listInvitations", {"items": [first, second], "next_cursor": None})
    api.answer("deleteInvitation")
    api.problem("deleteInvitation", 404, "not-found", detail="No such invitation.")

    code, out, err = baton.with_admin_token()("invite", "revoke", "STRASSE@acme.example", "--json")

    assert code == 0
    assert json.loads(out)["items"] == [
        {"invitation": first["id"], "email": "strasse@acme.example", "revoked": True},
        {"invitation": second["id"], "email": "Straße@acme.example", "revoked": False},
    ]
    assert err == (
        f"baton: Straße@acme.example ({second['id']}) is not an open invitation any more: it was accepted or "
        "revoked meanwhile, so it was left as it is.\n"
    )


def test_revoking_by_id_revokes_that_invitation_and_json_says_so(baton: Baton, api: ApiServer) -> None:
    api.answer("deleteInvitation")

    code, out, _ = baton.with_admin_token()("invite", "revoke", ANA["id"], "--json")

    assert code == 0
    assert [call.path for call in api.calls("deleteInvitation")] == [f"/v1/invitations/{ANA['id']}"]
    assert api.calls("listInvitations") == []
    assert json.loads(out) == {"items": [{"invitation": ANA["id"], "email": None, "revoked": True}]}


def test_no_open_invitation_lists_as_a_sentence_and_exits_0(baton: Baton, api: ApiServer) -> None:
    api.answer("listInvitations", {"items": [], "next_cursor": None})

    assert baton.with_admin_token()("invite", "ls") == (0, "No open invitations.\n", "")


def test_inviting_with_json_prints_the_invitation_as_the_api_answers_it(baton: Baton, api: ApiServer) -> None:
    sent = api.answer("createInvitation", ANA)

    code, out, _ = baton.with_admin_token()("invite", "add", "ana@acme.example", "--json")

    assert (code, json.loads(out)) == (0, sent)


def test_invite_ls_says_its_exit_codes(baton: Baton, capsys: pytest.CaptureFixture[str]) -> None:
    code, _, _ = baton("invite", "ls", "--help")  # argparse prints the help itself

    assert code == 0
    assert "exit codes: 0 listed, also when none is open; 2 refused" in capsys.readouterr().out
