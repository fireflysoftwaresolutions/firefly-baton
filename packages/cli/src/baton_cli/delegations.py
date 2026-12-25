"""Delegations (OQ-14, D11): a member lets a service account's program act for her on a job she asked for, such as the
Claude Agent SDK or the Responses API running her weekly research digest; she lists and revokes what she granted.

A delegation names the service account, the scopes and the projects, and lasts 1 to 30 days. The program then obtains
the delegated token itself, with its service account's token in ``BATON_TOKEN``: it acts for the member, with no
session and no device of hers, ends with the delegation, and is shown once. Granting is a person's act, refused
inside an agent session before anything is sent; obtaining the token is the program's.
"""

from __future__ import annotations

import argparse
from typing import Any, cast

from baton_cli import render
from baton_cli.context import DONE, NOT_FOUND, Context
from baton_cli.registry import Commands
from baton_cli.service_accounts import add_scopes, days, projects, reach, show_secret
from baton_cli.tokens import require_person
from baton_sdk import BatonProblemError

DELEGATION_DAYS = 30
_ACT = "lets a program act for them"


def delegation_grant(context: Context, options: argparse.Namespace) -> int:
    require_person(context, "baton delegation grant", _ACT)
    lifetime = days(options.days, DELEGATION_DAYS, "a delegation")
    with context.client() as client:
        body = {
            "service_account": options.account,
            "scopes": list(options.scope),
            "projects": projects(client, context, options.project),
            "expires_in_days": lifetime,
        }
        delegation = client.create_delegation(cast(Any, body))
    text = render.lines(
        f"Delegated {reach(options.scope, options.project)} to {delegation['service_account']} until "
        f"{render.moment(delegation['expires_at'])} ({delegation['id']}).",
        "Its program gets the token that acts for you, with the service account's own token in BATON_TOKEN: "
        f"baton delegation token {delegation['id']}",
    )
    context.emit(delegation, text)
    return DONE


def _projects(count: int) -> str:
    return f"{count} project" if count == 1 else f"{count} projects"


def _end(delegation: Any) -> str:
    if delegation.get("revoked_at"):
        return f"revoked {render.moment(delegation['revoked_at'])}"
    return f"until {render.moment(delegation['expires_at'])}"


def delegation_ls(context: Context, options: argparse.Namespace) -> int:
    filters: dict[str, Any] = {"as_of": options.as_of} if options.as_of else {}
    with context.client() as client:
        delegations = list(client.iterate(client.list_delegations, **filters))
    rows = [
        [
            delegation["id"],
            render.name(delegation["member"]),
            delegation["service_account"],
            f"{', '.join(delegation['scopes'])} in {_projects(len(delegation['projects']))}",
            _end(delegation),
        ]
        for delegation in delegations
    ]
    context.emit({"items": delegations}, render.table(rows) or "No delegations.")
    return DONE


def delegation_revoke(context: Context, options: argparse.Namespace) -> int:
    require_person(context, "baton delegation revoke", "revokes a delegation")
    with context.client() as client:
        delegation = client.revoke_delegation(options.delegation)
    context.emit(
        delegation,
        f"Revoked the delegation {delegation['id']} to {delegation['service_account']}: its tokens stop working "
        "within 5 seconds.",
    )
    return DONE


def delegation_token(context: Context, options: argparse.Namespace) -> int:
    given: str = options.delegation
    with context.client() as client:
        try:
            issued = client.create_delegated_token(given)
        except BatonProblemError as problem:
            if problem.status != 404 or problem.slug != "not-found":
                raise
            context.emit(problem.problem, "")
            context.warn(
                f"baton: no delegation {given} to this service account: run baton delegation token with the service "
                "account's own token in BATON_TOKEN and the server in BATON_URL"
            )
            return NOT_FOUND
    info = issued["token_info"]
    show_secret(
        context,
        issued,
        f"issued {info['id']}, which acts for the member of {given} with {', '.join(info['scopes'])} until "
        f"{render.moment(info['expires_at'])}",
    )
    return DONE


def register(commands: Commands) -> None:
    delegation = commands.group(
        "delegation",
        "let a service account's program act for you on a job you asked for, and the token it obtains for that",
        examples=(
            "baton delegation grant sva_01jfb0q4z6x8n2m4k6h8g0f2d4 --scope read --scope claims --project "
            "acme/market-study --days 30",
            "BATON_URL=https://baton.acme.example BATON_TOKEN=<service token> baton delegation token "
            "dlg_01jfb0q4z6x8n2m4k6h8g0f2d4",
            "baton delegation revoke dlg_01jfb0q4z6x8n2m4k6h8g0f2d4",
        ),
    )
    grant = delegation.add(
        "grant",
        "let a service account act for you, in the projects and with the scopes you name, for 1 to 30 days",
        delegation_grant,
    )
    grant.epilog = (
        "your admin creates the service account and gives you its sva_ id (baton service-account ls)\n\n"
        "exit codes: 0 granted; 2 refused (--days outside 1 to 30, the API tokens surface is off, or inside an\n"
        "agent session); 4 no such service account or project"
    )
    grant.add_argument("account", metavar="<sva_ id>", help="the service account your admin created for the program")
    add_scopes(grant)
    grant.add_argument(
        "--project",
        action="append",
        required=True,
        metavar="<project>",
        help="a project it may act in, by key or prj_ id (repeat)",
    )
    grant.add_argument("--days", type=int, required=True, help="how long it lasts: 1 to 30 days")
    listing = delegation.add(
        "ls",
        "the delegations you granted, newest first (admins and auditors: everyone's)",
        delegation_ls,
        read=True,
    )
    listing.epilog = "the tokens obtained with them: baton token ls --kind delegated\n\nexit codes: 0 listed"
    revoke = delegation.add(
        "revoke", "revoke a delegation: every token obtained with it stops working", delegation_revoke
    )
    revoke.epilog = (
        "exit codes: 0 revoked, also when it was revoked already; 2 refused (inside an agent session); 4 no such\n"
        "delegation of yours"
    )
    revoke.add_argument("delegation", metavar="<dlg_ id>")
    token = delegation.add(
        "token",
        "for the program: obtain the token that acts for the delegation's member, with the service account's own "
        "token in BATON_TOKEN; shown once, the secret alone on standard output",
        delegation_token,
    )
    token.epilog = (
        "it carries the delegation's scopes and projects and ends with it. Rotating it: obtain a new one, switch\n"
        "the program to it, then the member revokes the old one with baton token revoke <tok_ id>\n\n"
        "exit codes: 0 issued; 2 refused (the delegation ended, or the API tokens surface is off); 4 no such\n"
        "delegation to this service account (run it with the service account's token)"
    )
    token.add_argument("delegation", metavar="<dlg_ id>", help="the delegation the member granted")
