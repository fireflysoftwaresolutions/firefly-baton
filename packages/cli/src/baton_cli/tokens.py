"""Tokens: a member lists hers and revokes one; with the admin token of ``baton login --admin``, an admin lists and
revokes anyone's (R17.2 to R17.4, ``listTokens`` and ``revokeToken``).

No list ever carries a secret: baton keeps only each token's hash and shows a secret once, when it is issued (R17.3).
Revoking is a person's act, so inside an agent session it is refused before anything is sent, as an agent may not
revoke its member's devices either (the roles table). The server rotates only device tokens (``rotateToken``), and the
CLI does that on its own; a service account's or a delegated token is rotated by issuing a new one, switching the
program to it, then revoking the old one here.
"""

from __future__ import annotations

import argparse
from typing import Any, cast

from baton_cli import render
from baton_cli.context import ADMIN_NEEDED, CONFLICT, DONE, NOT_FOUND, CommandError, Context
from baton_cli.registry import Commands
from baton_sdk import BatonClient, BatonProblemError

KINDS = ("device", "session", "runner", "delegated", "service", "connector", "admin")
REASON_LENGTH = 10
"""The shortest reason the contract takes for a change of scope (``TokenRevoke.reason``)."""


def admin_client(context: Context, *, refusal: str) -> BatonClient:
    """The client with the person's admin token; without one, refused before anything is sent with ``refusal``, which
    says who may act."""
    try:
        return context.client(admin=True)
    except CommandError as error:
        if str(error) != ADMIN_NEEDED:
            raise
        raise CommandError(
            f"{refusal}, with an admin token that lasts one hour: if you are one, run baton login --admin, then run "
            "the command again; if not, ask one of your admins"
        ) from error


def require_person(context: Context, command: str, act: str) -> None:
    """Refuse ``command`` inside an agent session: ``act`` is a person's, with their own sign-in."""
    if context.in_agent_session():
        raise CommandError(
            f"only a person {act}, with their own sign-in: run {command} in your own terminal, outside the agent "
            "session"
        )


def reason(given: str, changes: str = "the token ends") -> str:
    """``--reason`` as the contract takes it; shorter, refused before anything is sent, asking why ``changes``."""
    if len(given.strip()) < REASON_LENGTH:
        raise CommandError(f"--reason needs at least {REASON_LENGTH} characters: say why {changes}")
    return given


def _client(context: Context, admin: bool) -> BatonClient:
    if not admin:
        return context.client()
    return admin_client(context, refusal="only an admin of the organization reads or revokes everyone's tokens")


def _end(token: Any) -> str:
    if token.get("revoked_at"):
        why = token.get("revoked_reason")
        return f"revoked {render.moment(token['revoked_at'])}" + (f" ({why})" if why else "")
    return f"expires {render.moment(token['expires_at'])}"


def _used(token: Any) -> str:
    used = token.get("last_used_at")
    return f"used {render.moment(used)}" if used else "never used"


def token_ls(context: Context, options: argparse.Namespace) -> int:
    filters: dict[str, Any] = {"kind": options.kind} if options.kind else {}
    if options.as_of:
        filters["as_of"] = options.as_of
    with _client(context, options.admin) as client:
        tokens = list(client.iterate(client.list_tokens, **filters))
    rows = [[token["id"], token["kind"], ", ".join(token["scopes"]), _used(token), _end(token)] for token in tokens]
    empty = f"No {options.kind} tokens." if options.kind else "No tokens."
    context.emit({"items": tokens}, render.table(rows) or empty)
    return DONE


def token_revoke(context: Context, options: argparse.Namespace) -> int:
    require_person(context, "baton token revoke", "revokes a token")
    given: str = options.token
    if not given.startswith("tok_"):
        raise CommandError("name the token by its tok_ id, never by its secret: baton token ls lists them")
    body: dict[str, Any] = {"reason": reason(options.reason)}
    if options.compromised:
        body["compromised"] = True
    with _client(context, options.admin) as client:
        try:
            token = client.revoke_token(given, cast(Any, body))
        except BatonProblemError as problem:
            if problem.slug == "token-revoked":
                return _refused(context, problem, f"{given} was revoked already, so nothing changed.", CONFLICT)
            if problem.status == 404 and problem.slug == "not-found":
                text = (
                    f"no token {given} that you may revoke: baton token ls lists yours, and an admin's "
                    "baton token ls --admin lists everyone's"
                )
                return _refused(context, problem, text, NOT_FOUND)
            raise
    reported = ", reported compromised" if options.compromised else ""
    context.emit(
        token,
        f"Revoked the {token['kind']} token {token['id']}{reported}: it stops working within 5 seconds, and the "
        "sessions that use it end.",
    )
    return DONE


def _refused(context: Context, problem: BatonProblemError, text: str, code: int) -> int:
    """The server's refusal in baton's words; ``--json`` prints the problem itself, as for every other refusal."""
    context.emit(problem.problem, "")
    context.warn(f"baton: {text}")
    return code


ROTATION = (
    "rotating a service account's or a delegated token: issue a new one, switch the program to it, then revoke the\n"
    "old one with baton token revoke. A device token rotates on its own."
)


def register(commands: Commands) -> None:
    token = commands.group(
        "token",
        "your tokens without their secrets, and revoking one; admins: everyone's, with --admin",
        examples=(
            "baton token ls --kind delegated",
            'baton token revoke tok_01jfb0q4z6x8n2m4k6h8g0f2d4 --reason "The digest job moved to another program"',
            "baton token ls --admin --kind service",
        ),
    )
    listing = token.add(
        "ls",
        "your tokens, newest first: kind, scopes, when each was last used and when it ends; never a secret",
        token_ls,
        read=True,
    )
    listing.epilog = (
        f"{ROTATION}\n\n"
        "exit codes: 0 listed, also when there is none; 2 refused (--admin without an admin token: baton login\n"
        "--admin)"
    )
    listing.add_argument("--kind", choices=KINDS, help="only tokens of this kind")
    listing.add_argument(
        "--admin",
        action="store_true",
        help="every member's and service account's tokens, with your admin token (baton login --admin)",
    )
    revoke = token.add(
        "revoke",
        "revoke a token: it stops working within 5 seconds, and the sessions that use it end",
        token_revoke,
    )
    revoke.epilog = (
        f"{ROTATION}\n\n"
        "exit codes: 0 revoked; 2 refused (a reason under 10 characters, a name that is no tok_ id, --admin\n"
        "without an admin token, or inside an agent session); 3 revoked already; 4 no such token of yours"
    )
    revoke.add_argument("token", metavar="<tok_ id>", help="the token's id, as baton token ls prints it")
    revoke.add_argument("--reason", required=True, help="why it ends, at least 10 characters; kept in the journal")
    revoke.add_argument(
        "--compromised",
        action="store_true",
        help="report that someone else may hold it: the journal records the period it was usable",
    )
    revoke.add_argument(
        "--admin", action="store_true", help="revoke another member's or a service account's token (admins)"
    )
