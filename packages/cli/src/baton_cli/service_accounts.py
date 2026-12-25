"""Service accounts: an admin lists, creates, disables and enables them and issues their tokens (R17.2, R17.3, OQ-14),
for a program an operator runs when no member asked for the job (the Claude Agent SDK, the Claude API's MCP
connector, the OpenAI Agents SDK, the Responses API). Disabling one revokes every token it holds or acts with.

Every action sends the admin token of ``baton login --admin`` (the operations need the ``admin`` scope, which no
device token carries) and is refused inside an agent session before anything is sent. A token lasts 1 to 365 days and
is shown once: the secret alone goes to standard output, so it can go straight into a secret store, and nothing else
ever prints it.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from typing import Any, cast

from baton_cli import render, resolve
from baton_cli.context import DONE, INVALID, NOT_FOUND, CommandError, Context
from baton_cli.registry import Commands
from baton_cli.tokens import admin_client, reason, require_person
from baton_sdk import BatonClient, BatonProblemError

SCOPES = ("read", "claims", "work", "plans", "ledger", "handoffs", "inbox", "journal:read", "journal:export", "import")
"""The scopes a service account's or a delegated token may carry; ``admin`` never (ADR 0024)."""
SERVICE_DAYS = 365
_MANAGES = "manages service accounts and their tokens"


def _admin(context: Context, action: str) -> BatonClient:
    require_person(context, f"baton service-account {action}", _MANAGES)
    return admin_client(context, refusal=f"only an admin of the organization {_MANAGES}")


def days(given: int, longest: int, what: str) -> int:
    if not 1 <= given <= longest:
        raise CommandError(f"--days is 1 to {longest}: {what} lasts at most {longest} days")
    return given


def projects(client: BatonClient, context: Context, given: Sequence[str]) -> list[str]:
    """Each ``--project``, a key or a ``prj_`` id, as its id."""
    return [resolve.project_id(client, context, project) for project in given]


def reach(scopes: Sequence[str], given: Sequence[str]) -> str:
    """What a token may do, as typed: "read, claims in acme/market-study"."""
    where = ", ".join(given) if given else "every project"
    return f"{', '.join(scopes)} in {where}"


def show_secret(context: Context, issued: Any, about: str) -> None:
    """The secret alone on standard output, once; what it is for on standard error. ``--json`` prints the API's
    answer, which holds the secret once too."""
    context.emit(issued, issued["token"])
    if context.as_json:
        return
    context.warn(f"baton: {about}")
    context.warn(
        "baton: this is the only time the token is shown, as baton keeps only its hash: store it in the program's "
        "secrets now; the program sends it in BATON_TOKEN with BATON_URL, or as the bearer token of baton's /mcp"
    )


def service_account_ls(context: Context, options: argparse.Namespace) -> int:
    filters: dict[str, Any] = {"as_of": options.as_of} if options.as_of else {}
    with _admin(context, "ls") as client:
        accounts = list(client.iterate(client.list_service_accounts, **filters))
    rows = [
        [account["id"], account["name"], account["status"], f"created {render.moment(account.get('created_at'))}"]
        for account in accounts
    ]
    context.emit({"items": accounts}, render.table(rows) or "No service accounts.")
    return DONE


def service_account_create(context: Context, options: argparse.Namespace) -> int:
    with _admin(context, "create") as client:
        try:
            account = client.create_service_account({"name": options.name})
        except BatonProblemError as problem:
            if problem.slug != "forbidden":
                raise
            context.emit(problem.problem, "")
            said = problem.detail or "This needs an organization admin."
            context.warn(f"baton: {said} No service account was created: ask an admin of your organization.")
            return INVALID
    text = render.lines(
        f"Created the service account {account['name']} ({account['id']}).",
        f"Issue its token, shown once: baton service-account token {account['id']} --scope read --days 90",
    )
    context.emit(account, text)
    return DONE


def service_account_token(context: Context, options: argparse.Namespace) -> int:
    lifetime = days(options.days, SERVICE_DAYS, "a service account's token")
    with _admin(context, "token") as client:
        body: dict[str, Any] = {"scopes": list(options.scope)}
        if options.project:
            body["project_ids"] = projects(client, context, options.project)
        body["expires_in_days"] = lifetime
        issued = client.create_service_account_token(options.account, cast(Any, body))
    info = issued["token_info"]
    show_secret(
        context,
        issued,
        f"issued {info['id']} to {options.account} for {reach(options.scope, options.project)} until "
        f"{render.moment(info['expires_at'])}",
    )
    return DONE


def _status(context: Context, options: argparse.Namespace, status: str) -> int:
    """Disable or enable the account against the version the list gives: the contract has no read of one account."""
    said = reason(options.reason, "the service account changes")
    with _admin(context, "disable" if status == "disabled" else "enable") as client:
        listed = [found for found in client.iterate(client.list_service_accounts) if found["id"] == options.account]
        if not listed:
            raise CommandError(f"no service account {options.account}: baton service-account ls lists them", NOT_FOUND)
        body: Any = {"status": status, "reason": said}
        account = client.update_service_account(options.account, body, version=listed[0]["version"])
    named = f"the service account {account['name']} ({account['id']})"
    if status == "disabled":
        text = f"Disabled {named}: its tokens, and the delegated tokens it obtained, stop working within 5 seconds."
    else:
        text = (
            f"Enabled {named}. Its old tokens stay revoked: issue a new one with baton service-account token "
            f"{account['id']}."
        )
    context.emit(account, text)
    return DONE


def service_account_disable(context: Context, options: argparse.Namespace) -> int:
    return _status(context, options, "disabled")


def service_account_enable(context: Context, options: argparse.Namespace) -> int:
    return _status(context, options, "active")


def add_scopes(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--scope",
        action="append",
        required=True,
        choices=SCOPES,
        metavar="<scope>",
        help=f"what the token may do (repeat): {', '.join(SCOPES)}",
    )


def register(commands: Commands) -> None:
    account = commands.group(
        "service-account",
        "service accounts and their tokens, for a program no member runs (admins, with baton login --admin, in your "
        "own terminal)",
        examples=(
            'baton service-account create "Weekly research digest"',
            "baton service-account token sva_01jfb0q4z6x8n2m4k6h8g0f2d4 --scope read --scope claims --project "
            "acme/market-study --days 90",
            "baton service-account ls",
        ),
    )
    listing = account.add("ls", "the service accounts, by name, with their status", service_account_ls, read=True)
    listing.epilog = (
        "their tokens: baton token ls --admin --kind service; revoke one with baton token revoke <tok_ id> --admin\n\n"
        "exit codes: 0 listed, also when there is none; 2 refused (no admin token: baton login --admin, or inside an\n"
        "agent session)"
    )
    create = account.add("create", "create a service account; issue its token next", service_account_create)
    create.epilog = (
        "exit codes: 0 created; 2 refused (not an admin, no admin token: baton login --admin, or inside an agent\n"
        "session)"
    )
    create.add_argument("name", metavar="<name>", help="what the program does, such as Weekly research digest")
    token = account.add(
        "token",
        "issue a service account's token, 1 to 365 days, shown once: the secret alone on standard output",
        service_account_token,
    )
    token.epilog = (
        "a member who asks for the job lets the program act for her instead: baton delegation grant\n\n"
        "rotating it: issue a new one, switch the program to it, then revoke the old one with\n"
        "baton token revoke <tok_ id> --admin\n\n"
        "exit codes: 0 issued; 2 refused (--days outside 1 to 365, not an admin, no admin token, or inside an agent\n"
        "session); 3 the service account is disabled; 4 no such service account or project"
    )
    token.add_argument(
        "account", metavar="<sva_ id>", help="the service account, as baton service-account ls prints it"
    )
    add_scopes(token)
    token.add_argument(
        "--project",
        action="append",
        default=[],
        metavar="<project>",
        help="a project the token reaches, by key or prj_ id (repeat; default: every project)",
    )
    token.add_argument("--days", type=int, required=True, help="how long it lasts: 1 to 365 days")
    disable = account.add(
        "disable",
        "disable a service account: every token it holds, and every delegated token it obtained, stops working",
        service_account_disable,
    )
    enable = account.add(
        "enable", "enable a disabled service account; its old tokens stay revoked", service_account_enable
    )
    for change in (disable, enable):
        change.epilog = (
            "exit codes: 0 changed, also when it already was; 2 refused (a reason under 10 characters, not an admin,\n"
            "no admin token, inside an agent session, or it changed since it was read: run it again); 4 no such\n"
            "service account"
        )
        change.add_argument(
            "account", metavar="<sva_ id>", help="the service account, as baton service-account ls prints it"
        )
        change.add_argument("--reason", required=True, help="why, at least 10 characters; kept in the journal")
