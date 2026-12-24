"""Invitations to the organization: the open ones, a new one by email, and revoking one (R16.4, D401).

Only an admin manages invitations, and only with their own sign-in: every action sends the admin token of
``baton login --admin`` (the operations need the ``admin`` scope, which no device token carries), and inside an agent
session every action is refused before anything is sent, since inviting a person stays a person's admin act (D402,
ADR 0024). baton sends no email: the person joins when they sign in to the console with the address invited, before
the invitation expires.
"""

from __future__ import annotations

import argparse
import re
import unicodedata
from typing import Any, cast

from baton_cli import render, resolve
from baton_cli.context import (
    ADMIN_NEEDED,
    CONFLICT,
    DONE,
    INVALID,
    NOT_FOUND,
    UNSERVED_PATH,
    CommandError,
    Context,
)
from baton_cli.registry import Commands
from baton_sdk import BatonClient, BatonProblemError

_ARTICLE = {"admin": "an admin", "auditor": "an auditor", "member": "a member"}
_INVITATION_ID = re.compile(r"inv_[0-9a-hjkmnp-tv-z]{26}")
"""An invitation's id as the contract writes it; anything else is an email, inv_ops@acme.example among them."""
_AFTER_REFUSAL = {
    "ls": " Ask an admin of your organization.",
    "add": " Nobody was invited: ask an admin of your organization to invite them.",
    "revoke": " The invitation stays open: ask an admin of your organization to revoke it.",
}
# Only an admin's approval issues an admin token, so whoever has none may not be an admin at all.
_ADMINS_ONLY = (
    "only an admin of the organization manages invitations, with an admin token that lasts one hour: if you are one, "
    "run baton login --admin, then run the command again; if not, ask one of your admins"
)


def _admin_client(context: Context, action: str) -> BatonClient:
    """The client with the person's admin token; refused inside an agent session, and without an admin token, before
    anything is sent."""
    if context.in_agent_session():
        raise CommandError(
            f"only a person invites people, with their own sign-in: run baton invite {action} in your own terminal, "
            "outside the agent session"
        )
    try:
        return context.client(admin=True)
    except CommandError as error:
        if str(error) != ADMIN_NEEDED:
            raise
        raise CommandError(_ADMINS_ONLY) from error


def _email_key(email: str) -> str:
    """An email as the server compares it: trimmed, NFC and case-folded (ADR 0052)."""
    return unicodedata.normalize("NFC", email.strip()).casefold()


def _refused(context: Context, problem: BatonProblemError, text: str, code: int) -> int:
    """The server's refusal in baton's words; ``--json`` prints the problem itself, as for every other refusal."""
    context.emit(problem.problem, "")
    context.warn(f"baton: {text}")
    return code


def _not_admin(context: Context, problem: BatonProblemError, action: str) -> int:
    said = problem.detail or "This needs an organization admin."
    return _refused(context, problem, said + _AFTER_REFUSAL[action], INVALID)


def _in_team(invitation: Any, team_name: object) -> str:
    return f"{invitation.get('team_role')} of {team_name}"


def _invited_by(invitation: Any) -> str:
    """Who sent the invitation (D430): null only for the first admin's, which ``baton-server bootstrap`` binds; a
    server older than the member leaves it out."""
    if "invited_by" not in invitation:
        return "inviter unknown (older server)"
    inviter = invitation["invited_by"]
    if inviter is None:
        return "by baton-server bootstrap"
    return f"by {render.name(inviter)}" + (" (former member)" if inviter.get("former") else "")


def invite_ls(context: Context, options: argparse.Namespace) -> int:
    with _admin_client(context, "ls") as client:
        try:
            invitations = list(client.iterate(client.list_invitations, as_of=options.as_of))
        except BatonProblemError as problem:
            if problem.slug != "forbidden":
                raise
            return _not_admin(context, problem, "ls")
        named = any(invitation.get("team") for invitation in invitations)
        teams = _team_names(client, as_of=options.as_of) if named else {}
    rows = [
        [
            invitation["id"],
            invitation["email"],
            invitation["org_role"],
            _in_team(invitation, teams.get(invitation["team"], invitation["team"])) if invitation.get("team") else None,
            _invited_by(invitation),
            f"expires {render.moment(invitation['expires_at'])}",
        ]
        for invitation in invitations
    ]
    context.emit({"items": invitations}, render.table(rows) or "No open invitations.")
    return DONE


def _team_names(client: BatonClient, *, as_of: str | None) -> dict[str, str]:
    """Team names at the moment the invitations are read."""
    return {team["id"]: team["name"] for team in client.iterate(client.list_teams, as_of=as_of)}


def invite_add(context: Context, options: argparse.Namespace) -> int:
    body: dict[str, Any] = {"email": options.email, "org_role": options.role}
    team_name: str | None = None
    with _admin_client(context, "add") as client:
        if options.team_role and not options.team:
            raise CommandError("--team-role needs --team: the team the person joins")
        if options.team:
            body["team"], team_name = resolve.team(client, options.team)
            if options.team_role:
                body["team_role"] = options.team_role
        try:
            invitation = client.create_invitation(cast(Any, body))
        except BatonProblemError as problem:
            if problem.slug == "already-member":
                said = problem.detail or "That email belongs to a member of the organization already."
                where = f"{context.origin()}/org/people"
                return _refused(context, problem, f"{said} Nobody was invited. People: {where}", CONFLICT)
            if problem.slug == "forbidden":
                return _not_admin(context, problem, "add")
            if problem.slug == "invitation-open":
                return _already_invited(context, problem, options.email.strip())
            raise
    role = _ARTICLE[invitation["org_role"]]
    if invitation.get("team"):
        role += f", {_in_team(invitation, team_name)},"
    text = render.lines(
        f"Invited {invitation['email']} as {role} until {render.moment(invitation['expires_at'])} "
        f"({invitation['id']}).",
        f"baton sends no email: ask them to sign in at {context.origin()} with this address before then.",
    )
    context.emit(invitation, text)
    return DONE


def _already_invited(context: Context, problem: BatonProblemError, email: str) -> int:
    """The email has an open invitation: the refusal names it by id only (D437), which ``revoke`` takes as it is; a
    refusal without the id is revoked by the email."""
    held = problem.problem.get("invitation")
    text = (
        f"{email} has an open invitation already" + (f" ({held})" if held else "") + ", so nobody was invited again. "
        f"Withdraw it with baton invite revoke {held or email}, then invite again, or wait until it expires "
        "(baton invite ls shows when)."
    )
    return _refused(context, problem, text, CONFLICT)


def _open_invitations_of(client: BatonClient, email: str) -> list[Any]:
    wanted = _email_key(email)
    return [
        invitation
        for invitation in client.iterate(client.list_invitations)
        if _email_key(invitation["email"]) == wanted
    ]


def _revoked_by_email(client: BatonClient, email: str) -> list[tuple[str, str | None]]:
    found = [(invitation["id"], invitation["email"]) for invitation in _open_invitations_of(client, email)]
    if not found:
        raise CommandError(f"no open invitation for {email.strip()}: baton invite ls lists the open ones", NOT_FOUND)
    return found


def invite_revoke(context: Context, options: argparse.Namespace) -> int:
    """Revoke one invitation by id, or every open invitation of an email (one email can match several once
    case-folded, such as Straße and strasse), and say what happened to each."""
    given: str = options.invitation
    results: list[dict[str, Any]] = []
    last: BatonProblemError | None = None
    with _admin_client(context, "revoke") as client:
        try:
            by_id = _INVITATION_ID.fullmatch(given) is not None
            targets = [(given, None)] if by_id else _revoked_by_email(client, given)
            for invitation, email in targets:
                try:
                    client.delete_invitation(invitation)
                except BatonProblemError as problem:
                    if problem.status != 404 or problem.detail == UNSERVED_PATH:
                        raise
                    last = problem
                    results.append({"invitation": invitation, "email": email, "revoked": False})
                else:
                    results.append({"invitation": invitation, "email": email, "revoked": True})
        except BatonProblemError as problem:
            if problem.slug == "forbidden":
                return _not_admin(context, problem, "revoke")
            raise
    if last is not None and not any(result["revoked"] for result in results):
        text = (
            f"{given} is not an open invitation: it was accepted, revoked or never existed, so nothing changed. "
            "baton invite ls lists the open ones."
        )
        return _refused(context, last, text, NOT_FOUND)
    lines: list[str] = []
    for result in results:
        invitation, email = result["invitation"], result["email"]
        if result["revoked"]:
            named = f"of {email} ({invitation})" if email else invitation
            lines.append(f"Revoked the invitation {named}: nobody joins with it now.")
        else:
            context.warn(
                f"baton: {email} ({invitation}) is not an open invitation any more: it was accepted or revoked "
                "meanwhile, so it was left as it is."
            )
    context.emit({"items": results}, "\n".join(lines))
    return DONE


def register(commands: Commands) -> None:
    invite = commands.group(
        "invite",
        "invite people to the organization by email, see who is invited, and revoke an invitation (admins, with "
        "baton login --admin, in your own terminal)",
        examples=(
            "baton invite add lea@acme.example --team Research",
            "baton invite ls",
            "baton invite revoke lea@acme.example",
        ),
    )
    listing = invite.add(
        "ls",
        "the open invitations, newest first: email, role, team, who invited and when each expires",
        invite_ls,
        read=True,
    )
    listing.epilog = (
        "exit codes: 0 listed, also when none is open; 2 refused (not an admin, no admin token: baton login\n"
        "--admin, or inside an agent session)"
    )
    add = invite.add(
        "add",
        "invite a person by email; they join when they sign in to the console with that address before it expires",
        invite_add,
    )
    add.epilog = (
        "exit codes: 0 invited; 2 refused (not an admin, no admin token: baton login --admin, or inside an agent\n"
        "session); 3 the email belongs to a member (reactivate a deactivated one in People) or has an open\n"
        "invitation already, which the line names (baton invite revoke <inv_ id>, then invite again, or wait\n"
        "until it expires); 4 no such team"
    )
    add.add_argument("email", metavar="<email>", help="the address the person signs in to the console with")
    add.add_argument(
        "--role",
        choices=["member", "auditor", "admin"],
        default="member",
        help="their role in the organization (default: member)",
    )
    add.add_argument("--team", metavar="<team>", help="a team they join too, by name or team_ id")
    add.add_argument("--team-role", choices=["lead", "member", "viewer"], help="their role in --team (default: member)")
    revoke = invite.add("revoke", "revoke an open invitation, so nobody joins with it", invite_revoke)
    revoke.epilog = (
        "exit codes: 0 revoked; 2 refused (not an admin, no admin token, or inside an agent session); 4 no open\n"
        "invitation has that id or email (accepted, revoked or never sent: baton invite ls lists the open ones)"
    )
    revoke.add_argument("invitation", metavar="<inv_ id or email>")
