"""``baton-server admins add <organization> <member> --ticket <ticket>``: on the server host, never over HTTP, make
another active person an admin of an organization whose only active admin a restore brought back after their erasure,
so that ``baton-server erasures reapply`` can deactivate and erase that admin (docs/operations/runbooks/restore.md).

The organization and the member are given by their ids: ``org_…`` and ``mbr_…`` as ``erasures reapply`` prints them,
or the UUIDs ``psql`` prints. The command starts the server's application context in the server's configuration and
profiles, with the scheduler off (as ``baton-server job run`` does), and makes the change in a unit of its own,
journaled ``member.role_changed`` as ``system`` with a fixed reason and the ticket reference as its text, and tells
every active admin of the organization in their inbox (``RestoreAdmins``). The ticket is one reference (``INC-4711``,
a tracker's URL), never free text, which could name the erased admin; the server host's own audit names who ran it.
It is refused when the organization has another active admin, who makes new admins in the console, and for anyone but
an active person. It prints ids only::

    admin added: member mbr_… of organization org_…

Exit codes: 0 the member is an admin, now or already; 1 refused (another active admin, not an active person, a member
the organization does not hold) or the server's context failed; 2 an id or the ticket cannot be read.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import uuid
from typing import TextIO

from baton_protocol.ids import InvalidTypeIdError, decode, encode
from baton_server.identity.application.people import require_ticket
from baton_server.identity.application.restore import RestoreAdmins
from baton_server.shared.jobs_command import Start, failure_of, server_context
from baton_server.shared.kernel.errors import DomainError

EXIT_DONE = 0
EXIT_REFUSED = 1
EXIT_UNREADABLE = 2
PROG = "baton-server admins add"


def add_arguments(parser: argparse.ArgumentParser) -> None:
    actions = parser.add_subparsers(dest="admins", required=True, metavar="add")
    add = actions.add_parser(
        "add",
        help="after a restore, make another active person an admin of an organization whose only admin is erased",
        epilog="exit codes: 0 the member is an admin; 1 refused, or the server did not start; 2 an id or the ticket "
        "cannot be read",
    )
    add.add_argument("organization", help="the organization: org_… as erasures reapply prints it, or its UUID")
    add.add_argument("member", help="the active person to make an admin: mbr_…, or the member's UUID")
    add.add_argument(
        "--ticket",
        required=True,
        help="the incident or change ticket, recorded in the journal: one reference such as INC-4711, never free text",
    )


def identifier(text: str, prefix: str) -> uuid.UUID:
    """The UUID of ``<prefix>_…`` or of a UUID as written; ``ValueError`` otherwise."""
    try:
        return decode(text, prefix)
    except InvalidTypeIdError:
        try:
            return uuid.UUID(text)
        except ValueError:
            raise ValueError(f"{text!r} is neither a {prefix}_ id nor a UUID") from None


async def _add(start: Start, org_id: uuid.UUID, member_id: uuid.UUID, ticket: str) -> bool:
    async with start() as beans:
        admins: RestoreAdmins = beans.get_bean(RestoreAdmins)
        return await admins.add(org_id, member_id, ticket)


def command(
    arguments: argparse.Namespace,
    *,
    start: Start | None = None,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """``baton-server admins add``; the exit code. ``start`` defaults to the server's own context."""
    stdout, stderr = out or sys.stdout, err or sys.stderr
    try:
        org_id = identifier(arguments.organization, "org")
        member_id = identifier(arguments.member, "mbr")
        ticket = require_ticket(arguments.ticket)
    except (ValueError, DomainError) as error:
        stderr.write(f"{PROG}: {error}\n")
        return EXIT_UNREADABLE
    try:
        added = asyncio.run(_add(start or server_context, org_id, member_id, ticket))
    except DomainError as error:
        stderr.write(f"{PROG}: refused: {error}\n")
        return EXIT_REFUSED
    except Exception as error:  # the context failed to start or stop: say so and exit 1, as job run does
        stderr.write(f"{PROG}: the server's context failed: {failure_of(error)}\n")
        return EXIT_REFUSED
    outcome = "admin added" if added else "already an admin"
    stdout.write(f"{outcome}: member {encode('mbr', member_id)} of organization {encode('org', org_id)}\n")
    return EXIT_DONE
