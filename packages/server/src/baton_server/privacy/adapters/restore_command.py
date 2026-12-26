"""``baton-server erasures reapply <file>``: after a restore, apply again every member erasure the restore lost, on the
server host, never over HTTP (docs/operations/runbooks/restore.md).

``<file>`` is the list ``deploy/postgres/erasures.sql`` writes from a database that still holds the later journal (the
replaced database, or a copy of it restored to the end of the WAL archive); ``-`` reads it from standard input. The
command starts the server's application context in the server's configuration and profiles, with the scheduler off (as
``baton-server job run`` does), applies each listed erasure the restored database lacks (``ErasureReapplication``) and
prints one line per erasure, then a total::

    re-applied: member mbr_… of organization org_… (journal entry 1042, recorded 2026-12-22T09:00:00.000000Z)
    5 erasures: 2 re-applied, 3 already erased

A member the restored database holds active was deactivated after the restored moment too: it is deactivated again
first, its work handed to the successor the original deactivation named, or, when the restored database does not hold
that successor as an active person, to nobody, and every admin is told. A ``last admin`` one, the organization's only
active admin in the restored database, is left as it is: the last-admin rule refuses its deactivation, so the operator
makes another active person an admin first (``baton-server admins add``, ``identity/adapters/admin_command.py``) and
runs the command again. A ``held`` one is deactivated all the same, and only its erasure waits for its organization's
legal hold to end, with the member's erasure request approved by the system (created when the restored database lost
it), so the data request job erases them once the hold ends and the list needs no second run. A request the restored
database holds for an erased member completes, citing the replaced database's ``member.erased`` entry. It prints ids
only, never a name or an email.

Exit codes: 0 every listed erasure is applied, needed nothing (already erased, or a member the restored database does
not hold) or waits for a legal hold with its request approved; 1 a member is the last admin or failed, or the server's
context failed; 2 the list cannot be read or a line of it is not an erasure.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO

from baton_protocol.canonical import format_time
from baton_protocol.ids import encode
from baton_server.privacy.application.restore import (
    ErasureListError,
    ErasureReapplication,
    ListedErasure,
    ReappliedErasure,
    parse_erasures,
)
from baton_server.privacy.application.work import Reapplied
from baton_server.shared.jobs_command import Start, failure_of, server_context

EXIT_DONE = 0
EXIT_ATTENTION = 1
EXIT_UNREADABLE = 2

ATTENTION = frozenset({Reapplied.LAST_ADMIN, Reapplied.FAILED})
WHAT_TO_DO = {
    Reapplied.NO_SUCCESSOR: "every admin was told to hand their open work to another member",
    Reapplied.LAST_ADMIN: "the member is the organization's only active admin in the restored database "
    "(organization {org_uuid} in psql): make another active person an admin with baton-server admins add "
    "{organization} <member> --ticket <ticket>, then run this command again",
    Reapplied.HELD: "the organization is under a legal hold: the member is deactivated and their erasure request is "
    "approved, so the data request job erases them once the hold ends",
    Reapplied.FAILED: "the server's log says why: run this command again once it is fixed",
}


def add_arguments(parser: argparse.ArgumentParser) -> None:
    actions = parser.add_subparsers(dest="erasures", required=True, metavar="reapply")
    reapply = actions.add_parser(
        "reapply",
        help="after a restore, apply again the member erasures the restore lost",
        epilog="exit codes: 0 every erasure applied, needing nothing or held with its request approved; 1 a member is "
        "the last admin or failed, or the server did not start; 2 the list cannot be read",
    )
    reapply.add_argument("file", help="the list deploy/postgres/erasures.sql wrote, or - for standard input")


def _read(name: str, stdin: TextIO) -> list[str]:
    if name == "-":
        return stdin.read().splitlines()
    return Path(name).read_text(encoding="utf-8").splitlines()


def line_of(done: ReappliedErasure) -> str:
    erasure = done.erasure
    member, organization = encode("mbr", erasure.member_id), encode("org", erasure.org_id)
    line = (
        f"{done.outcome.value}: member {member} of organization {organization}"
        f" (journal entry {erasure.seq}, recorded {format_time(erasure.recorded_at)})"
    )
    advice = WHAT_TO_DO.get(done.outcome)
    return f"{line}; {advice.format(organization=organization, org_uuid=erasure.org_id)}" if advice else line


def total_of(done: Sequence[ReappliedErasure]) -> str:
    counts = Counter(item.outcome for item in done)
    parts = [f"{counts[outcome]} {outcome.value}" for outcome in Reapplied if counts[outcome]]
    noun = "erasure" if len(done) == 1 else "erasures"
    return f"{len(done)} {noun}: {', '.join(parts)}" if parts else "0 erasures: nothing to apply"


async def _reapply(start: Start, erasures: Sequence[ListedErasure]) -> list[ReappliedErasure]:
    async with start() as beans:
        reapplication: ErasureReapplication = beans.get_bean(ErasureReapplication)
        return await reapplication.reapply(erasures)


def command(
    arguments: argparse.Namespace,
    *,
    start: Start | None = None,
    out: TextIO | None = None,
    err: TextIO | None = None,
    stdin: TextIO | None = None,
) -> int:
    """``baton-server erasures reapply <file>``; the exit code. ``start`` defaults to the server's own context."""
    stdout, stderr = out or sys.stdout, err or sys.stderr
    try:
        erasures = parse_erasures(_read(arguments.file, stdin or sys.stdin))
    except (OSError, UnicodeDecodeError, ErasureListError) as error:
        stderr.write(f"baton-server erasures reapply: {arguments.file}: {error}\n")
        return EXIT_UNREADABLE
    try:
        done = asyncio.run(_reapply(start or server_context, erasures))
    except Exception as error:  # the context failed to start or stop: say so and exit 1, as job run does
        stderr.write(f"baton-server erasures reapply: the server's context failed: {failure_of(error)}\n")
        return EXIT_ATTENTION
    for item in done:
        stdout.write(f"{line_of(item)}\n")
    stdout.write(f"{total_of(done)}\n")
    return EXIT_ATTENTION if any(item.outcome in ATTENTION for item in done) else EXIT_DONE
