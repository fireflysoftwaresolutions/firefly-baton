"""``baton-server data-requests reapply --since <since> <file>``: after a restore and its erasures, create again every
data request the restore lost that was still open, with its first asked time, on the server host, never over HTTP
(ADR 0037 decision 11, D814; docs/operations/runbooks/restore.md).

``<file>`` is the list ``deploy/postgres/data-requests.sql`` writes from a database that still holds the later journal
(the replaced database, or a copy of it restored to the end of the WAL archive); ``-`` reads it from standard input.
``--since`` is the restored database's newest journal entry, which the runbook reads before any write (``$since``), in
the form ``psql`` prints it: the window's lower bound, which the restore's own writes would otherwise move to now.
The command starts the server's application context in the server's configuration and profiles, with the scheduler off
(as ``baton-server job run`` does), creates each listed request again (``DataRequestReapplication``) and prints one
line per request, then a total::

    re-created: erasure request dsr_… of member mbr_… of organization org_… (journal entry 1042, recorded
    2026-12-22T09:00:00.000000Z); every admin was told
    3 data requests: 1 re-created, 2 present

``present`` is a request the restored database holds: running the command twice answers it for every request the
first run created. ``erased``, ``open already`` and ``absent`` need nothing. ``out of window`` is a line whose asked
time cannot be one the restore lost (after the list's head or the database's now, or over an hour before
``--since``): nothing changes, and the operator checks where the list came from. A re-created request
is never approved: an admin approves an erasure again, and an export runs at once. It prints ids only, never a name or
an email.

Exit codes: 0 every listed request is created again or needed nothing; 1 a line is out of window or failed, or the
server's context failed; 2 the list cannot be read, a line of it is not a data request, or it has no head line or
more than one (argparse exits 2 too for a ``--since`` that is missing or has no time zone).
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO

from baton_protocol.canonical import format_time
from baton_protocol.ids import encode
from baton_server.privacy.application.restore import (
    DataRequestList,
    DataRequestListError,
    DataRequestReapplication,
    RecreatedRequest,
    parse_data_requests,
)
from baton_server.privacy.application.work import Recreated
from baton_server.shared.jobs_command import Start, failure_of, server_context

EXIT_DONE = 0
EXIT_ATTENTION = 1
EXIT_UNREADABLE = 2
PROG = "baton-server data-requests reapply"

ATTENTION = frozenset({Recreated.OUT_OF_WINDOW, Recreated.FAILED})
WHAT_TO_DO = {
    Recreated.RECREATED: "every admin was told",
    Recreated.OUT_OF_WINDOW: "its asked time is not one the restore lost: nothing changed; check that the list came "
    "from the replaced database with this restore's since, and that --since is that since",
    Recreated.FAILED: "the server's log says why: run this command again once it is fixed",
}


def add_arguments(parser: argparse.ArgumentParser) -> None:
    actions = parser.add_subparsers(dest="data_requests", required=True, metavar="reapply")
    reapply = actions.add_parser(
        "reapply",
        help="after a restore and its erasures, create again the open data requests the restore lost",
        epilog="exit codes: 0 every request created again or needing nothing; 1 a line is out of window or failed, or "
        "the server did not start; 2 the list cannot be read",
    )
    reapply.add_argument("file", help="the list deploy/postgres/data-requests.sql wrote, or - for standard input")
    reapply.add_argument(
        "--since",
        required=True,
        type=zoned_time,
        help="the restored database's newest journal entry, read before any write (the runbook's $since)",
    )


def zoned_time(value: str) -> dt.datetime:
    """An ISO 8601 time with a zone, as ``psql -At`` prints a ``timestamptz`` (``2026-12-22 09:14:00.123456+00``)."""
    try:
        moment = dt.datetime.fromisoformat(value)
    except ValueError:
        moment = None
    if moment is None or moment.tzinfo is None:
        raise argparse.ArgumentTypeError("not an ISO 8601 time with a time zone")
    return moment


def _read(name: str, stdin: TextIO) -> list[str]:
    if name == "-":
        return stdin.read().splitlines()
    return Path(name).read_text(encoding="utf-8").splitlines()


def line_of(done: RecreatedRequest) -> str:
    request = done.request
    line = (
        f"{done.outcome.value}: {request.kind.value} request {encode('dsr', request.id)} of member "
        f"{encode('mbr', request.member_id)} of organization {encode('org', request.org_id)}"
        f" (journal entry {request.seq}, recorded {format_time(request.recorded_at)})"
    )
    advice = WHAT_TO_DO.get(done.outcome)
    return f"{line}; {advice}" if advice else line


def total_of(done: Sequence[RecreatedRequest]) -> str:
    counts = Counter(item.outcome for item in done)
    parts = [f"{counts[outcome]} {outcome.value}" for outcome in Recreated if counts[outcome]]
    noun = "data request" if len(done) == 1 else "data requests"
    return f"{len(done)} {noun}: {', '.join(parts)}" if parts else "0 data requests: nothing to create again"


async def _reapply(start: Start, listing: DataRequestList, since: dt.datetime) -> list[RecreatedRequest]:
    async with start() as beans:
        reapplication: DataRequestReapplication = beans.get_bean(DataRequestReapplication)
        return await reapplication.reapply(listing, since=since)


def command(
    arguments: argparse.Namespace,
    *,
    start: Start | None = None,
    out: TextIO | None = None,
    err: TextIO | None = None,
    stdin: TextIO | None = None,
) -> int:
    """``baton-server data-requests reapply --since <since> <file>``; the exit code. ``start`` defaults to the server's
    own context."""
    stdout, stderr = out or sys.stdout, err or sys.stderr
    try:
        listing = parse_data_requests(_read(arguments.file, stdin or sys.stdin))
    except (OSError, UnicodeDecodeError, DataRequestListError) as error:
        stderr.write(f"{PROG}: {arguments.file}: {error}\n")
        return EXIT_UNREADABLE
    try:
        done = asyncio.run(_reapply(start or server_context, listing, arguments.since))
    except Exception as error:  # the context failed to start or stop: say so and exit 1, as job run does
        stderr.write(f"{PROG}: the server's context failed: {failure_of(error)}\n")
        return EXIT_ATTENTION
    for item in done:
        stdout.write(f"{line_of(item)}\n")
    stdout.write(f"{total_of(done)}\n")
    return EXIT_ATTENTION if any(item.outcome in ATTENTION for item in done) else EXIT_DONE
