"""``baton-server revocations reapply <file>``: after a restore, apply again every revocation the restore lost, on the
server host, never over HTTP (docs/operations/runbooks/restore.md); ``baton-server revocations reapply --all-tokens``
when no database holds the journal after the restored moment.

``<file>`` is the list ``deploy/postgres/revocations.sql`` writes from a database that still holds the later journal
(the replaced database, or a copy of it restored to the end of the WAL archive); ``-`` reads it from standard input.
The command starts the server's application context in the server's configuration and profiles, with the scheduler off
(as ``baton-server job run`` does), applies each listed revocation the restored database lacks, then ends every console
session (``RevocationReapplication``), and prints one line per revocation, then a total::

    revoked again: token tok_… of organization org_… (journal entry 1042, recorded 2026-12-22T09:00:00.000000Z)
    3 revocations: 1 revoked again, 2 already revoked; 4 console sessions ended

``absent`` is one the restored database does not hold (issued, added or joined after the restored moment). A member
deactivated again whose successor the restored database does not hold as an active person is ``revoked again with no
successor``, and every admin is told. ``last admin`` is a member, or a role, that would leave the organization with no
active admin: nothing changes until the operator makes another active person an admin (``baton-server admins add``)
and runs the command again. A sign-in provider the list turns off that its organization still requires in the restored
database is ``still required``: it stays on, and every admin of the organization is told to check the sign-in
settings. A project grant or a team membership removed or lowered again is ``revoked again``, or ``revoked again with no
successor`` when nobody the restored database holds may take the member's open work, and every admin is told; a team's
only lead in the restored database is ``last lead``: they stay one, and every admin is told. A legal hold set or
released again is ``applied again``; a release says every admin was told, since the
erasures applied next can remove members the hold kept. It prints ids only, never a name or an email.

``--all-tokens`` revokes every token of every organization, sets the revocation watermark of every OAuth connector
client to now and ends every console session: every device, agent, runner and service account enrolls again.

Exit codes: 0 every listed revocation is applied, or needed nothing; 1 a line is the last admin or failed, or the
server's context failed; 2 the list cannot be read, a line of it is not a revocation, or the command was given both a
list and ``--all-tokens``, or neither.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO

from baton_protocol.canonical import format_time
from baton_protocol.ids import encode
from baton_server.identity.application.revocation_reapply import (
    EverythingRevoked,
    ListedRevocation,
    RevocationKind,
    RevocationListError,
    RevocationReapplication,
    RevocationReport,
    Revoked,
    RevokedLine,
    parse_revocations,
)
from baton_server.shared.jobs_command import Start, failure_of, server_context

EXIT_DONE = 0
EXIT_ATTENTION = 1
EXIT_UNREADABLE = 2
PROG = "baton-server revocations reapply"

ATTENTION = frozenset({Revoked.LAST_ADMIN, Revoked.FAILED})
WHAT_TO_DO = {
    Revoked.NO_SUCCESSOR: "every admin was told to hand their open work to another member",
    Revoked.LAST_ADMIN: "the member is the organization's only active admin in the restored database "
    "(organization {org_uuid} in psql): make another active person an admin with baton-server admins add "
    "{organization} <member> --ticket <ticket>, then run this command again",
    Revoked.REQUIRED: "the organization requires it in the restored database, so it stays on: every admin was told to "
    "check the sign-in settings; tell the organization before writes open",
    Revoked.LAST_LEAD: "the member is the team's only lead in the restored database, so nothing changed: every admin "
    "was told to make another person a lead, then change this one again; tell the organization before writes open",
    Revoked.FAILED: "the server's log says why: run this command again once it is fixed",
}
RELEASED = "released: every admin was told, since the erasures applied next can remove members it kept"
NOUNS = {
    RevocationKind.TOKEN: ("token", "tok"),
    RevocationKind.DEVICE: ("device", "dev"),
    RevocationKind.DELEGATION: ("delegation", "dlg"),
    RevocationKind.MEMBER: ("member", "mbr"),
    RevocationKind.ROLE: ("role of member", "mbr"),
    RevocationKind.PROVIDER: ("sign-in provider", "idp"),
    RevocationKind.IDENTITY_LINK: ("identity link", "lnk"),
    RevocationKind.DOMAIN: ("domain", "dom"),
    RevocationKind.SERVICE_ACCOUNT: ("service account", "sva"),
}


def add_arguments(parser: argparse.ArgumentParser) -> None:
    actions = parser.add_subparsers(dest="revocations", required=True, metavar="reapply")
    reapply = actions.add_parser(
        "reapply",
        help="after a restore, apply again the revocations the restore lost",
        epilog="exit codes: 0 every revocation applied or needing nothing; 1 a line is the last admin or failed, or "
        "the server did not start; 2 the list cannot be read, or neither or both of a list and --all-tokens",
    )
    reapply.add_argument(
        "file", nargs="?", help="the list deploy/postgres/revocations.sql wrote, or - for standard input"
    )
    reapply.add_argument(
        "--all-tokens",
        action="store_true",
        help="no database holds the journal after the restored moment: revoke every token, every connector sign-in "
        "and every console session instead",
    )


def _read(name: str, stdin: TextIO) -> list[str]:
    if name == "-":
        return stdin.read().splitlines()
    return Path(name).read_text(encoding="utf-8").splitlines()


def line_of(done: RevokedLine) -> str:
    listed = done.listed
    organization = encode("org", listed.org_id)
    if listed.kind is RevocationKind.WATERMARK:
        what = (
            f"watermark of connector client {json.dumps(listed.client_id)} of member {encode('mbr', listed.subject_id)}"
            f" of organization {organization} (not before {format_time(listed.at)})"
        )
    elif listed.kind in (RevocationKind.GRANT, RevocationKind.TEAM):
        noun, prefix = (
            ("grant on project", "prj") if listed.kind is RevocationKind.GRANT else ("membership in team", "team")
        )
        member = encode("mbr", listed.member_id or listed.subject_id)
        what = (
            f"{noun} {encode(prefix, listed.subject_id)} of member {member} of organization {organization}"
            f" (journal entry {listed.seq}, recorded {format_time(listed.at)})"
        )
    elif listed.kind is RevocationKind.LEGAL_HOLD:
        what = (
            f"legal hold of organization {organization} (journal entry {listed.seq}, recorded {format_time(listed.at)})"
        )
    else:
        noun, prefix = NOUNS[listed.kind]
        what = (
            f"{noun} {encode(prefix, listed.subject_id)} of organization {organization}"
            f" (journal entry {listed.seq}, recorded {format_time(listed.at)})"
        )
    advice = WHAT_TO_DO.get(done.outcome)
    if listed.kind is RevocationKind.LEGAL_HOLD and done.outcome is Revoked.APPLIED and listed.legal_hold is False:
        advice = RELEASED
    line = f"{done.outcome.value}: {what}"
    return f"{line}; {advice.format(organization=organization, org_uuid=listed.org_id)}" if advice else line


def counted(number: int, noun: str) -> str:
    return f"{number} {noun}" if number == 1 else f"{number} {noun}s"


def total_of(report: RevocationReport) -> str:
    counts = Counter(item.outcome for item in report.lines)
    parts = [f"{counts[outcome]} {outcome.value}" for outcome in Revoked if counts[outcome]]
    lines = (
        f"{counted(len(report.lines), 'revocation')}: {', '.join(parts)}"
        if parts
        else "0 revocations: nothing to apply"
    )
    return f"{lines}; {counted(report.console_sessions, 'console session')} ended"


def everything_of(done: EverythingRevoked) -> str:
    return (
        f"every token revoked: {counted(done.tokens, 'token')} and the watermarks of "
        f"{counted(done.clients, 'connector client')} in {counted(done.organizations, 'organization')}; "
        f"{counted(done.console_sessions, 'console session')} ended"
    )


async def _reapply(start: Start, revocations: Sequence[ListedRevocation]) -> RevocationReport:
    async with start() as beans:
        reapplication: RevocationReapplication = beans.get_bean(RevocationReapplication)
        return await reapplication.reapply(revocations)


async def _everything(start: Start) -> EverythingRevoked:
    async with start() as beans:
        reapplication: RevocationReapplication = beans.get_bean(RevocationReapplication)
        return await reapplication.revoke_everything()


def command(
    arguments: argparse.Namespace,
    *,
    start: Start | None = None,
    out: TextIO | None = None,
    err: TextIO | None = None,
    stdin: TextIO | None = None,
) -> int:
    """``baton-server revocations reapply``; the exit code. ``start`` defaults to the server's own context."""
    stdout, stderr = out or sys.stdout, err or sys.stderr
    if (arguments.file is None) == (not arguments.all_tokens):
        stderr.write(f"{PROG}: give it a list of revocations or --all-tokens, not both\n")
        return EXIT_UNREADABLE
    revocations: list[ListedRevocation] = []
    if arguments.file is not None:
        try:
            revocations = parse_revocations(_read(arguments.file, stdin or sys.stdin))
        except (OSError, UnicodeDecodeError, RevocationListError) as error:
            stderr.write(f"{PROG}: {arguments.file}: {error}\n")
            return EXIT_UNREADABLE
    try:
        if arguments.all_tokens:
            stdout.write(f"{everything_of(asyncio.run(_everything(start or server_context)))}\n")
            return EXIT_DONE
        report = asyncio.run(_reapply(start or server_context, revocations))
    except Exception as error:  # the context failed to start or stop: say so and exit 1, as job run does
        stderr.write(f"{PROG}: the server's context failed: {failure_of(error)}\n")
        return EXIT_ATTENTION
    for item in report.lines:
        stdout.write(f"{line_of(item)}\n")
    stdout.write(f"{total_of(report)}\n")
    return EXIT_ATTENTION if any(item.outcome in ATTENTION for item in report.lines) else EXIT_DONE
