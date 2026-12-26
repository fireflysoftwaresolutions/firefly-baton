"""The restore drill: prove the recovery point (RPO) and the recovery time (RTO) on a real PostgreSQL 17.

NFR-5 and R52.9 set the targets: at most 5 minutes of data lost and service back within 1 hour; ADR 0037 says how
(continuous WAL archiving with ``archive_timeout = 60s``, a base backup, a restore with WAL replay, then the
verification). The drill runs on Docker in a compose project of its own, ``baton-restore-drill``, so it never touches
the development stack's data:

1. It starts the stack's PostgreSQL with archiving (``deploy/compose/compose.yaml`` with ``compose.archive.yaml``),
   installs and migrates baton's database, and loads the NFR-6 data set
   (``packages/server/tests/integration/nfr6_data.sql``) at ``--scale``.
2. It takes a base backup (``pg_basebackup`` into a volume of its own; its WAL comes from the archive).
3. It commits one acknowledged row every 0.2 s, and once ``--write-seconds`` have passed it kills PostgreSQL
   (SIGKILL) shortly before the next archive switch, the worst moment for archive-only recovery. The host is lost:
   its container and data are removed, and only the backup and the archive remain.
4. It restores the base backup into a scratch PostgreSQL 17 and replays the archived WAL to its end.
5. It verifies the restored database: the journal holds the source's entries exactly (count and digest), every
   chain links (each entry's ``prev_hash`` is the hash before it, with no gap in ``seq``), and every head names its
   chain's last entry; the last acknowledged row it holds gives the data lost.
6. It verifies the state against the journal (``verifyState``, ADR 0035 decision 8), as ``baton verify state``
   does after a real restore: the server's own handler runs in this process on the restored database as
   ``baton_app``, one family of each organization at a time, and a family that needs more than the 20-second budget
   of one walk is verified one project at a time. The drill verifies as an active auditor of each organization, or
   an admin when it has no auditor, so it needs no identity provider; an organization with neither stops the drill,
   because each verification records a ``journal.state_verified`` entry attributed to that member.

RPO is the time between the last commit acknowledged before the crash and the last one the restore holds. RTO is
the time from the crash until the restored database is verified, its state included (detection and the decision to
restore are people's time and are not in it). The drill also extrapolates RTO to one year at the NFR-6 rate from the
rates it measured. It fails above either target, measured or extrapolated, and when the state disagrees with the
journal or cannot be verified within the budget even one project at a time.

Not covered: applying again the erasures, revocations and data requests a restore lost (``baton-server erasures
reapply``, ``revocations reapply`` and ``data-requests reapply``), which a restore to the end of the archive never
needs; ``packages/server/tests/integration/test_erasure_reapply_after_restore.py``,
``test_revocations_reapply_after_restore.py``, ``test_access_reapply_after_restore.py`` and
``test_data_requests_reapply.py`` restore a backup taken before them and apply them. The NFR-6 data set's journal
carries placeholder hashes, so the drill checks the links, heads and equality with the source, not baton's hash
recompute (``baton journal verify``).

Usage: uv run python tools/restore_drill.py [--scale 0.1] [--write-seconds 90] [--evidence drill.json] [--keep]

``--write-seconds`` is at least 60, the ``archive_timeout``: a crash sooner comes before the first archive switch, so
no acknowledged commit reaches the archive; the drill refuses it with exit code 2.

Exit codes: 0 both targets met and the restore verified, 1 a target missed or the verification failed, 2 the drill
could not run (the message says why).
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import time
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
COMPOSE_FILE = ROOT / "deploy/compose/compose.yaml"
ARCHIVE_FILE = ROOT / "deploy/compose/compose.archive.yaml"
RUNTIME = ROOT / "deploy/compose/.runtime"
INSTALL = ROOT / "deploy/postgres/install.sql"
DATA_SET = ROOT / "packages/server/tests/integration/nfr6_data.sql"
SERVER = ROOT / "packages/server"

PROJECT = "baton-restore-drill"
ARCHIVE_VOLUME = f"{PROJECT}_postgres-wal-archive"
BACKUP_VOLUME = f"{PROJECT}-backup"
RESTORE_VOLUME = f"{PROJECT}-restore"
RESTORE_CONTAINER = f"{PROJECT}-restore"
ARCHIVE_MOUNT = "/wal-archive"
SUPERUSER = "baton"

RPO_LIMIT_SECONDS = 300.0
RTO_LIMIT_SECONDS = 3600.0
ARCHIVE_TIMEOUT_SECONDS = 60.0
ACK_INTERVAL_SECONDS = 0.2
CRASH_AFTER_ARCHIVE_SECONDS = 50.0
"""The crash comes this long after the last archived segment: close to the next forced switch at 60 s."""

DATA_SET_JOURNAL_ENTRIES = 2_500_000
"""Journal entries of the NFR-6 data set at scale 1 (nfr6_data.sql)."""
YEAR_JOURNAL_ENTRIES = 30_000_000
"""NFR-6: 30 million journal entries a year in one deployment."""
DAY_TRANSACTIONS = YEAR_JOURNAL_ENTRIES // 365
ASSUMED_WAL_PER_TRANSACTION = 16 * 1024
"""Bytes of WAL per writing transaction for the extrapolation: a journal entry, its state rows, their history rows
and the live event; an assumption, above what the drill's single-row commits write."""

SCALED = (
    re.compile(r"generate_series\(1, (\d{4,})\)"),
    re.compile(r"\(g % (120000)\)"),
    re.compile(r"\bg <= (20000)\b"),
)
"""What ``--scale`` changes in the data set: every row count of 1,000 or more, the number of ended sessions the
terminal claims rotate over, and the monorepo's share of the live claims, so the joins keep finding their rows."""

JOURNAL_DIGEST = (
    "SELECT count(*), coalesce(sum(hashtextextended(chain_id::text || ':' || seq || ':' || encode(hash, 'hex'), 0)"
    "::numeric), 0) FROM baton.journal_entries"
)
JOURNAL_LINKS = (
    "SELECT count(*) FILTER (WHERE before IS NOT NULL AND prev_hash <> before), "
    "count(*) FILTER (WHERE seq_before IS NOT NULL AND seq <> seq_before + 1) "
    "FROM (SELECT seq, prev_hash, lag(hash) OVER w AS before, lag(seq) OVER w AS seq_before "
    "FROM baton.journal_entries WINDOW w AS (PARTITION BY org_id, chain_id ORDER BY seq)) links"
)
JOURNAL_HEADS = (
    "SELECT count(*) FROM baton.journal_heads h LEFT JOIN LATERAL (SELECT e.seq, e.hash FROM baton.journal_entries e "
    "WHERE e.org_id = h.org_id AND e.chain_id = h.chain_id ORDER BY e.seq DESC LIMIT 1) last ON true "
    "WHERE h.seq <> coalesce(last.seq, 0) OR (last.seq IS NOT NULL AND h.hash <> last.hash)"
)
JOURNAL_BYTES = (
    "SELECT coalesce(sum(pg_total_relation_size(c.oid)), 0) FROM pg_class c "
    "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'baton' AND c.relkind = 'r' "
    "AND (c.relname LIKE 'journal\\_entries%' OR c.relname LIKE 'journal\\_paths%')"
)
ACKNOWLEDGED = "SELECT coalesce(max(n), 0), count(*), coalesce(extract(epoch FROM max(at)), 0) FROM drill.acknowledged"

STATE_FAMILIES = ("claims", "work_items", "handoffs", "runs")
"""verifyState's families, in the order it walks them."""
STATE_REQUEST_ID = "restore-drill"
AUDITORS = (
    "SELECT o.id, (SELECT m.id || '|' || m.org_role FROM baton.members m WHERE m.org_id = o.id AND m.status = 'active' "
    "AND m.org_role IN ('admin', 'auditor') ORDER BY m.org_role = 'auditor' DESC, m.id LIMIT 1) "
    "FROM baton.organizations o ORDER BY o.id"
)
"""Each organization with the member the drill verifies as: its oldest active auditor, else its oldest active admin."""
PROJECTS = "SELECT org_id, id FROM baton.projects ORDER BY org_id, id"


class DrillError(Exception):
    """The drill could not run; the message says which step and what to do."""


class TooLargeError(Exception):
    """One state verification needs more than its time budget: the drill narrows it to one project at a time."""


@dataclass(frozen=True)
class Auditor:
    """An organization of the restored database and the member the drill verifies its state as."""

    org_id: str
    member_id: str
    admin: bool
    projects: tuple[str, ...] = ()


@dataclass(frozen=True)
class RestoredProjects:
    """The project directory of the drill's verifier (journal's ``Readers``, portfolio's answer): every project of an
    auditor's organization, as portfolio answers an admin or auditor, and ``NO_PROJECT``, since they see the subjects
    of no project too (the drill's last narrowed walk). Without one the verifier refuses every walk narrowed to a
    project (404), since it cannot tell whether the caller sees it."""

    auditors: Sequence[Auditor]

    async def visible_projects(self, principal: Any) -> frozenset[uuid.UUID]:
        seen = [auditor for auditor in self.auditors if uuid.UUID(auditor.org_id) == principal.org_id]
        return frozenset(uuid.UUID(project) for auditor in seen for project in (*auditor.projects, NO_PROJECT))

    async def item_id(self, org_id: uuid.UUID, human_id: str) -> uuid.UUID | None:
        return None

    async def case_sensitive(self, org_id: uuid.UUID, project_id: uuid.UUID) -> bool:
        return False


@dataclass(frozen=True)
class StateCheck:
    """One verification: an organization's family, or one project of it, and its outcome without the values."""

    org_id: str
    family: str
    project_id: str | None
    agree: bool
    checked: int
    position: int
    difference: dict[str, Any] | None = None


Verify = Callable[[Auditor, str, str | None], Awaitable[dict[str, Any]]]
"""Runs ``verifyState`` for one family of one organization (or one project of it), answering its body; raises
:class:`TooLargeError` past the budget."""


def state_check(auditor: Auditor, family: str, project_id: str | None, body: dict[str, Any]) -> StateCheck:
    found: dict[str, Any] | None = body.get("difference")
    difference = (
        None
        if found is None
        else {key: found.get(key) for key in ("family", "subject", "field", "missing_in", "journal_position")}
    )
    return StateCheck(
        auditor.org_id,
        family,
        project_id,
        bool(body["agree"]),
        int(body.get("checked", {}).get(family, 0)),
        int(body["position"]),
        difference,
    )


NO_PROJECT = str(uuid.UUID(int=0))
"""The server's ``journal.domain.state.NO_PROJECT``: a walk narrowed to the subjects of no project (a run started
outside a project, a claim of no project), in place of a project's id."""


async def check_state(auditors: Sequence[Auditor], verify: Verify) -> tuple[list[StateCheck], list[str]]:
    """Every family of every organization, one verification each; a family too large for one walk is verified one
    project at a time, then over the subjects of no project, as the nightly job does. Answers the checks and the
    families that could not be verified even per project."""
    checks: list[StateCheck] = []
    unfinished: list[str] = []
    for auditor in auditors:
        for family in STATE_FAMILIES:
            try:
                checks.append(state_check(auditor, family, None, await verify(auditor, family, None)))
                continue
            except TooLargeError:
                if not auditor.projects:  # every subject is of no project: that walk is the one that was too large
                    unfinished.append(f"{family} of organization {auditor.org_id}")
                    continue
            for project_id in (*auditor.projects, NO_PROJECT):
                try:
                    checks.append(state_check(auditor, family, project_id, await verify(auditor, family, project_id)))
                except TooLargeError:
                    unfinished.append(
                        f"{family} of the subjects of no project of organization {auditor.org_id}"
                        if project_id == NO_PROJECT
                        else f"{family} of project {project_id}"
                    )
    return checks, unfinished


def scaled_data_set(sql: str, scale: float) -> str:
    """The NFR-6 data set with its row counts multiplied by ``scale`` (0 < scale <= 1); at 1 it is unchanged."""
    if not 0 < scale <= 1:
        raise ValueError("the scale is above 0 and at most 1")
    for pattern in SCALED:
        if pattern.search(sql) is None:
            raise DrillError(f"nfr6_data.sql no longer matches {pattern.pattern!r}: update the drill's SCALED patterns")

        def scaled(match: re.Match[str]) -> str:
            start, end = match.span(1)
            count = max(1, round(int(match.group(1)) * scale))
            return match.group(0)[: start - match.start()] + str(count) + match.group(0)[end - match.start() :]

        sql = pattern.sub(scaled, sql)
    return sql


def recovery_settings(archive: str) -> str:
    """The lines a restored data directory appends to ``postgresql.auto.conf`` (with ``recovery.signal``): fetch each
    archived segment until none is left, then end recovery and open."""
    return f"restore_command = 'cp {archive}/%f %p'\nrecovery_target_timeline = 'latest'\n"


WAL_SEGMENT = re.compile(r"[0-9A-F]{24}")
WAL_SEGMENT_BYTES = 16 * 1024 * 1024


def segments(names: Sequence[str], *, before: str | None = None, start: str | None = None) -> list[str]:
    """The WAL segment files among ``names`` (24 hex digits; never ``.history`` or ``.partial`` files), sorted, and
    only those before ``before`` or from ``start`` on: on one timeline, names sort in WAL order."""
    found = sorted(name for name in names if WAL_SEGMENT.fullmatch(name))
    if before is not None:
        found = [name for name in found if name < before]
    if start is not None:
        found = [name for name in found if name >= start]
    return found


def postgres_image(compose: str) -> str:
    """The pinned image of the ``postgres`` service in compose.yaml."""
    block = re.search(r"^  postgres:\n((?:    .*\n|\n)+)", compose, re.MULTILINE)
    image = re.search(r"^    image: (\S+@sha256:[0-9a-f]{64})$", block.group(1), re.MULTILINE) if block else None
    if image is None:
        raise DrillError("compose.yaml has no postgres service with an image pinned by digest")
    return image.group(1)


@dataclass
class Measurements:
    scale: float
    database_bytes: int = 0
    journal_bytes: int = 0
    journal_entries: int = 0
    backup_bytes: int = 0
    backup_seconds: float = 0.0
    backup_start_segment: str = ""
    archived_segments: int = 0
    acknowledged: int = 0
    acknowledged_at: float = 0.0
    seconds_after_last_archive: float = 0.0
    restored_acknowledged: int = 0
    restored_rows: int = 0
    restored_at: float = 0.0
    replayed_wal_bytes: int = 0
    phases: dict[str, float] = field(default_factory=dict[str, float])
    journal: dict[str, int] = field(default_factory=dict[str, int])
    state: list[StateCheck] = field(default_factory=list[StateCheck])
    state_unfinished: list[str] = field(default_factory=list[str])

    @property
    def rpo_seconds(self) -> float:
        return max(0.0, self.acknowledged_at - self.restored_at)

    @property
    def lost_commits(self) -> int:
        return self.acknowledged - self.restored_acknowledged

    @property
    def rto_seconds(self) -> float:
        return sum(
            self.phases.get(name, 0.0)
            for name in ("lose the host", "copy the backup", "replay", "verify", "verify state")
        )


def year_estimate(measured: Measurements) -> dict[str, float]:
    """RTO for one year of data at the NFR-6 rate, from the rates the drill measured: the database copied at the
    copy rate, one day of WAL replayed at the replay rate, every journal entry checked at the check rate, and the
    state verified at the rate it took per journal entry (the fold reads every entry's ``after``)."""
    journal_factor = YEAR_JOURNAL_ENTRIES / DATA_SET_JOURNAL_ENTRIES
    other = max(0, measured.database_bytes - measured.journal_bytes) / measured.scale
    year_bytes = other + measured.journal_bytes / measured.scale * journal_factor
    copy_rate = measured.database_bytes / max(measured.phases["copy the backup"], 1e-3)
    replay_rate = max(measured.replayed_wal_bytes, 1) / max(measured.phases["replay"], 1e-3)
    check_rate = max(measured.journal_entries, 1) / max(measured.phases["verify"], 1e-3)
    copy = year_bytes / copy_rate
    replay = DAY_TRANSACTIONS * ASSUMED_WAL_PER_TRANSACTION / replay_rate
    verify = YEAR_JOURNAL_ENTRIES / check_rate
    state = measured.phases.get("verify state", 0.0) * YEAR_JOURNAL_ENTRIES / max(measured.journal_entries, 1)
    return {
        "database_bytes": year_bytes,
        "copy_seconds": copy,
        "replay_seconds": replay,
        "verify_seconds": verify,
        "state_seconds": state,
        "rto_seconds": measured.phases.get("lose the host", 0.0) + copy + replay + verify + state,
    }


def verdict(measured: Measurements, estimate: dict[str, float]) -> list[str]:
    """Every way the drill failed; empty when the restore verified and both targets hold."""
    failures: list[str] = []
    journal = measured.journal
    if journal.get("restored_entries") != journal.get("source_entries") or journal.get(
        "restored_digest"
    ) != journal.get("source_digest"):
        failures.append("the restored journal differs from the source's")
    if journal.get("broken_links") or journal.get("seq_gaps") or journal.get("stale_heads"):
        failures.append(
            f"the restored journal does not link: {journal.get('broken_links')} broken links, "
            f"{journal.get('seq_gaps')} gaps in seq, {journal.get('stale_heads')} heads not at their chain's end"
        )
    if measured.restored_rows != measured.restored_acknowledged:
        failures.append("the restored acknowledgements have holes: a commit before the last one restored is missing")
    disagree = [check for check in measured.state if not check.agree]
    if not measured.state and not measured.state_unfinished:
        failures.append("the restored state was not verified")
    if disagree:
        first = disagree[0]
        found = first.difference or {}
        failures.append(
            f"the restored state disagrees with its journal in {len(disagree)} of {len(measured.state)} "
            f"verifications; the first: {first.family} {found.get('subject')} field {found.get('field')} "
            f"(missing in {found.get('missing_in')}, journal position {found.get('journal_position')})"
        )
    if measured.state_unfinished:
        failures.append(
            "the state could not be verified within the 20-second budget even one project at a time: "
            + ", ".join(measured.state_unfinished)
        )
    if measured.rpo_seconds > RPO_LIMIT_SECONDS:
        failures.append(f"RPO {measured.rpo_seconds:.0f} s is above {RPO_LIMIT_SECONDS:.0f} s")
    if measured.rto_seconds > RTO_LIMIT_SECONDS:
        failures.append(f"RTO {measured.rto_seconds:.0f} s is above {RTO_LIMIT_SECONDS:.0f} s")
    if estimate["rto_seconds"] > RTO_LIMIT_SECONDS:
        failures.append(f"RTO for one year at the NFR-6 rate, {estimate['rto_seconds']:.0f} s, is above the target")
    return failures


def report(measured: Measurements, estimate: dict[str, float], failures: Sequence[str]) -> str:
    mb = 1024 * 1024
    lines = [
        f"restore drill at scale {measured.scale:g} of the NFR-6 data set "
        f"({measured.journal_entries:,} journal entries, database {measured.database_bytes / mb:,.0f} MB)",
        f"  base backup        {measured.backup_bytes / mb:,.0f} MB in {measured.backup_seconds:.1f} s",
        f"  crash              {measured.seconds_after_last_archive:.0f} s after the last archived segment; "
        f"{measured.acknowledged:,} commits acknowledged",
        f"  RPO                {measured.rpo_seconds:.1f} s ({measured.lost_commits} commits lost; target "
        f"{RPO_LIMIT_SECONDS:.0f} s)",
        f"  RTO                {measured.rto_seconds:.1f} s (target {RTO_LIMIT_SECONDS:.0f} s): "
        + ", ".join(f"{name} {seconds:.1f} s" for name, seconds in measured.phases.items()),
        f"  RTO, one year      {estimate['rto_seconds']:.0f} s for {estimate['database_bytes'] / mb:,.0f} MB: copy "
        f"{estimate['copy_seconds']:.0f} s, one day of WAL {estimate['replay_seconds']:.0f} s, journal check "
        f"{estimate['verify_seconds']:.0f} s, state check {estimate.get('state_seconds', 0.0):.0f} s",
        f"  journal            {measured.journal.get('restored_entries', 0):,} entries restored of "
        f"{measured.journal.get('source_entries', 0):,}; links broken {measured.journal.get('broken_links')}, "
        f"seq gaps {measured.journal.get('seq_gaps')}, heads off {measured.journal.get('stale_heads')}",
        f"  state              {sum(check.agree for check in measured.state)} of {len(measured.state)} "
        f"verifications agree ({sum(check.checked for check in measured.state):,} subjects checked; "
        f"{sum(check.project_id is not None for check in measured.state)} narrowed to one project); "
        f"{len(measured.state_unfinished)} past the budget",
        "  not verified       erasures re-applied after the restore",
    ]
    lines.append("FAILED: " + "; ".join(failures) if failures else "PASSED: both targets met and the restore verified")
    return "\n".join(lines)


# Docker ------------------------------------------------------------------------------------------------------------


def failure(argv: Sequence[str], output: str, hidden: Sequence[str] = ()) -> DrillError:
    """The error of a failed command: its first words and the last three lines of its output, with every value of
    ``hidden`` (a password it was given) replaced, since a tool may echo its input or its URL."""
    tail = " / ".join(output.strip().splitlines()[-3:]) or "no output"
    for value in hidden:
        if value:
            tail = tail.replace(value, "…")
    return DrillError(f"{' '.join(argv[:4])} … failed: {tail}")


def run(
    argv: Sequence[str],
    *,
    input: str | None = None,
    env: dict[str, str] | None = None,
    cwd: Path | None = None,
    timeout: float = 1800,
    hidden: Sequence[str] = (),
) -> str:
    """Run a command (with ``env`` added to this process's environment); its standard output, or
    :class:`DrillError` with the end of its error output, ``hidden`` values removed."""
    try:
        done = subprocess.run(
            list(argv),
            input=input,
            env={**os.environ, **env} if env else None,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as error:
        raise DrillError(f"{argv[0]} is not on the PATH: install and start Docker (dev docker up)") from error
    if done.returncode != 0:
        raise failure(argv, done.stderr or done.stdout, hidden)
    return done.stdout


def compose(*arguments: str) -> list[str]:
    return ["docker", "compose", "-p", PROJECT, "-f", str(COMPOSE_FILE), "-f", str(ARCHIVE_FILE), *arguments]


def source_sql(sql: str, *, timeout: float = 1800, hidden: Sequence[str] = ()) -> str:
    """``sql`` as the superuser on the source, over its local socket; the output unaligned, without headers."""
    return run(
        compose(
            "exec",
            "-T",
            "postgres",
            "psql",
            f"--username={SUPERUSER}",
            "--dbname=baton",
            "-v",
            "ON_ERROR_STOP=1",
            "--quiet",
            "-At",
        ),
        input=sql,
        timeout=timeout,
        hidden=hidden,
    ).strip()


def restored_sql(sql: str, *, hidden: Sequence[str] = ()) -> str:
    return run(
        [
            "docker",
            "exec",
            "-i",
            RESTORE_CONTAINER,
            "psql",
            f"--username={SUPERUSER}",
            "--dbname=baton",
            "-v",
            "ON_ERROR_STOP=1",
            "--quiet",
            "-At",
        ],
        input=sql,
        hidden=hidden,
    ).strip()


def volume_bytes(image: str, volume: str, path: str = ".") -> int:
    out = run(["docker", "run", "--rm", "-v", f"{volume}:/v:ro", "--entrypoint", "du", image, "-sb", f"/v/{path}"])
    return int(out.split()[0])


def free_bytes(image: str) -> int:
    out = run(["docker", "run", "--rm", "--entrypoint", "df", image, "-Pk", "/var/lib"])
    return int(out.strip().splitlines()[-1].split()[3]) * 1024


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def remove_everything() -> None:
    """Remove what the drill creates, and only that: its compose project with its volumes, the restored server and
    its two volumes."""
    subprocess.run(["docker", "rm", "--force", RESTORE_CONTAINER], capture_output=True, check=False)
    subprocess.run(compose("down", "--volumes", "--timeout", "5"), capture_output=True, check=False)
    subprocess.run(
        ["docker", "volume", "rm", "--force", BACKUP_VOLUME, RESTORE_VOLUME], capture_output=True, check=False
    )


def superuser_password() -> str:
    for line in (RUNTIME / "postgres.env").read_text(encoding="utf-8").splitlines():
        name, _, value = line.partition("=")
        if name.strip() == "POSTGRES_PASSWORD":
            return value.strip().strip("'\"")
    raise DrillError("deploy/compose/.runtime/postgres.env has no POSTGRES_PASSWORD: run tools/compose_secrets.py")


# The drill ---------------------------------------------------------------------------------------------------------


@dataclass
class Clock:
    say: Callable[[str], None]
    phases: dict[str, float]
    started: float = field(default_factory=time.monotonic)

    def phase(self, name: str, began: float) -> None:
        self.phases[name] = time.monotonic() - began
        self.say(f"{name}: {self.phases[name]:.1f} s")


def prepare_source(image: str, scale: float, port: int, say: Callable[[str], None], measured: Measurements) -> None:
    if not (RUNTIME / "postgres.env").is_file():
        say("the stack has no secrets yet: running tools/compose_secrets.py (it keeps existing values)")
        run([sys.executable, str(ROOT / "tools/compose_secrets.py")])
    need = int((1 + 20 * scale) * 1024**3)
    if (free := free_bytes(image)) < need:
        raise DrillError(
            f"Docker has {free / 1024**3:.1f} GB free and the drill at scale {scale:g} needs about "
            f"{need / 1024**3:.1f} GB: pass a smaller --scale or free space (never by pruning others' volumes)"
        )
    say(f"starting PostgreSQL with WAL archiving (compose project {PROJECT}, port {port})")
    run(compose("up", "--detach", "--wait", "postgres"), env={"BATON_POSTGRES_PORT": str(port)}, timeout=300)
    source_sql(INSTALL.read_text(encoding="utf-8"))
    owner = secrets.token_hex(24)
    # Keep the password out of the server's log: neither logged as a statement nor quoted by a failing one.
    source_sql(
        "SET log_statement = 'none'; SET log_min_error_statement = 'panic'; "
        f"ALTER ROLE baton_owner PASSWORD '{owner}';",
        hidden=(owner,),
    )
    run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        env={"PYFLY_DATA_RELATIONAL_URL": f"postgresql+asyncpg://baton_owner:{owner}@127.0.0.1:{port}/baton"},
        cwd=SERVER,
        hidden=(owner,),
    )
    say("installed and migrated baton's database")
    began = time.monotonic()
    source_sql(scaled_data_set(DATA_SET.read_text(encoding="utf-8"), scale), timeout=3600)
    source_sql("CREATE SCHEMA drill; CREATE TABLE drill.acknowledged (n bigint PRIMARY KEY, at timestamptz NOT NULL);")
    say(f"loaded the NFR-6 data set at scale {scale:g} in {time.monotonic() - began:.0f} s")
    count, digest = source_sql(JOURNAL_DIGEST).split("|")
    measured.journal.update(source_entries=int(count), source_digest=int(digest))
    measured.journal_entries = int(count)
    measured.database_bytes = int(source_sql("SELECT pg_database_size('baton')"))
    measured.journal_bytes = int(source_sql(JOURNAL_BYTES))


def base_backup(image: str, say: Callable[[str], None], measured: Measurements) -> None:
    """``pg_basebackup`` streamed as a compressed tar into the backup volume; its WAL is taken from the archive."""
    run(["docker", "volume", "create", BACKUP_VOLUME])
    measured.backup_start_segment = source_sql("SELECT pg_walfile_name(pg_current_wal_lsn())")
    began = time.monotonic()
    producer = subprocess.Popen(
        compose(
            "exec",
            "-T",
            "postgres",
            "pg_basebackup",
            f"--username={SUPERUSER}",
            "--pgdata=-",
            "--format=tar",
            "--wal-method=none",
            "--checkpoint=fast",
            "--compress=gzip:1",
        ),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    consumer = subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "-i",
            "-v",
            f"{BACKUP_VOLUME}:/backup",
            "--entrypoint",
            "sh",
            image,
            "-c",
            "cat > /backup/base.tar.gz",
        ],
        stdin=producer.stdout,
        capture_output=True,
        check=False,
    )
    if producer.stdout is not None:
        producer.stdout.close()
    _, errors = producer.communicate(timeout=1800)
    if producer.returncode != 0 or consumer.returncode != 0:
        raise DrillError(
            f"the base backup failed: {(errors or consumer.stderr).decode(errors='replace').strip()[-300:]}"
        )
    measured.backup_seconds = time.monotonic() - began
    measured.backup_bytes = volume_bytes(image, BACKUP_VOLUME, "base.tar.gz")
    say(f"base backup: {measured.backup_bytes / 1024**2:,.0f} MB in {measured.backup_seconds:.1f} s")
    # The restore needs the backup and the WAL from its start on: drop the older segments (the bulk load's), as an
    # archive's retention does once a newer backup exists, so the drill's disk stays small.
    older = segments(archive_names(image), before=measured.backup_start_segment)
    if older:
        run(
            [
                "docker",
                "run",
                "--rm",
                "-v",
                f"{ARCHIVE_VOLUME}:/a",
                "--entrypoint",
                "rm",
                image,
                *(f"/a/{name}" for name in older),
            ]
        )
        say(f"dropped {len(older)} archived segments older than the base backup")


def archive_names(image: str) -> list[str]:
    out = run(["docker", "run", "--rm", "-v", f"{ARCHIVE_VOLUME}:/a:ro", "--entrypoint", "ls", image, "/a"])
    return out.split()


async def write_until_crash(
    port: int, write_seconds: float, say: Callable[[str], None], measured: Measurements
) -> float:
    """Commit one row every 0.2 s, each acknowledged with its database time; after ``write_seconds``, kill
    PostgreSQL shortly before the next archive switch. Answers the moment of the crash (monotonic)."""
    driver: Any = importlib.import_module("asyncpg")  # the server's driver; it has no type stubs
    connection: Any = await driver.connect(
        host="127.0.0.1", port=port, user=SUPERUSER, password=superuser_password(), database="baton"
    )
    began = time.monotonic()
    killed: float | None = None
    kill: asyncio.subprocess.Process | None = None
    n = 0
    try:
        while True:
            n += 1
            at = await connection.fetchval(
                "INSERT INTO drill.acknowledged (n, at) VALUES ($1, clock_timestamp()) "
                "RETURNING extract(epoch FROM at)::float8",
                n,
            )
            measured.acknowledged, measured.acknowledged_at = n, float(at)
            if time.monotonic() - began >= write_seconds and killed is None:
                since = float(
                    await connection.fetchval(
                        "SELECT coalesce(extract(epoch FROM clock_timestamp() - last_archived_time), 0)::float8 "
                        "FROM pg_stat_archiver"
                    )
                )
                if (
                    since >= CRASH_AFTER_ARCHIVE_SECONDS
                    or time.monotonic() - began >= write_seconds + 2 * ARCHIVE_TIMEOUT_SECONDS
                ):
                    measured.seconds_after_last_archive = since
                    killed = time.monotonic()
                    kill = await asyncio.create_subprocess_exec(
                        *compose("kill", "--signal", "SIGKILL", "postgres"),
                        stdout=asyncio.subprocess.DEVNULL,
                        stderr=asyncio.subprocess.DEVNULL,
                    )
            await asyncio.sleep(ACK_INTERVAL_SECONDS)
    except (OSError, driver.PostgresError, driver.InterfaceError) as error:
        if killed is None:
            raise DrillError(f"the writer lost PostgreSQL before the crash: {error}") from error
    finally:
        if kill is not None:
            await kill.wait()
        connection.terminate()
    say(f"crash: PostgreSQL killed after {measured.acknowledged:,} acknowledged commits")
    return killed


def restore(image: str, clock: Clock, measured: Measurements, port: int) -> None:
    measured.archived_segments = len(segments(archive_names(image), start=measured.backup_start_segment))
    began = time.monotonic()
    run(["docker", "volume", "create", RESTORE_VOLUME])
    run(
        [
            "docker",
            "run",
            "--rm",
            "-e",
            f"RECOVERY={recovery_settings(ARCHIVE_MOUNT)}",
            "-v",
            f"{BACKUP_VOLUME}:/backup:ro",
            "-v",
            f"{RESTORE_VOLUME}:/var/lib/postgresql/data",
            "--entrypoint",
            "bash",
            image,
            "-c",
            "set -e; cd /var/lib/postgresql/data; tar -xzf /backup/base.tar.gz; touch recovery.signal; "
            'printf "%s" "$RECOVERY" >> postgresql.auto.conf; chown -R postgres:postgres .; chmod 0700 .',
        ],
    )
    clock.phase("copy the backup", began)
    began = time.monotonic()
    run(
        [
            "docker",
            "run",
            "--detach",
            "--name",
            RESTORE_CONTAINER,
            "--publish",
            f"127.0.0.1:{port}:5432",
            "-v",
            f"{RESTORE_VOLUME}:/var/lib/postgresql/data",
            "-v",
            f"{ARCHIVE_VOLUME}:{ARCHIVE_MOUNT}:ro",
            image,
        ]
    )
    deadline = time.monotonic() + RTO_LIMIT_SECONDS
    while True:
        try:
            if restored_sql("SELECT pg_is_in_recovery()") == "f":
                break
        except DrillError:
            pass
        if time.monotonic() > deadline:
            raise DrillError("the restored PostgreSQL did not finish its recovery within an hour")
        time.sleep(0.5)
    clock.phase("replay", began)
    measured.replayed_wal_bytes = measured.archived_segments * WAL_SEGMENT_BYTES


def verify(clock: Clock, measured: Measurements) -> None:
    began = time.monotonic()
    count, digest = restored_sql(JOURNAL_DIGEST).split("|")
    broken, gaps = restored_sql(JOURNAL_LINKS).split("|")
    stale = restored_sql(JOURNAL_HEADS)
    last, rows, at = restored_sql(ACKNOWLEDGED).split("|")
    clock.phase("verify", began)
    measured.journal.update(
        restored_entries=int(count),
        restored_digest=int(digest),
        broken_links=int(broken),
        seq_gaps=int(gaps),
        stale_heads=int(stale),
    )
    measured.restored_acknowledged, measured.restored_rows, measured.restored_at = int(last), int(rows), float(at)


def auditors() -> list[Auditor]:
    """The restored database's organizations, each with the member the drill verifies as and its projects."""
    projects: dict[str, list[str]] = {}
    for line in restored_sql(PROJECTS).splitlines():
        org_id, _, project_id = line.partition("|")
        projects.setdefault(org_id, []).append(project_id)
    found: list[Auditor] = []
    for line in restored_sql(AUDITORS).splitlines():
        org_id, _, member = line.partition("|")
        member_id, _, role = member.partition("|")
        if not member_id:
            raise DrillError(
                f"organization {org_id} of the restored database has no active auditor or admin: the state "
                "verification records its entry as one of them, never as another member"
            )
        found.append(Auditor(org_id, member_id, role == "admin", tuple(projects.get(org_id, ()))))
    return found


async def server_verify(url: str, organizations: Sequence[Auditor]) -> tuple[list[StateCheck], list[str]]:
    """``verifyState`` through the server's own handler, in a pyfly context of its repositories on ``url``."""
    from pyfly.core.config import Config
    from pyfly.data.transaction import TransactionTemplate
    from pyfly.testing import data_slice

    from baton_server.journal.adapters.persistence import (
        JournalRepository,
        SqlPositions,
        SqlStateFold,
        SqlVerifiedState,
    )
    from baton_server.journal.application.api import Journal
    from baton_server.journal.application.commands import VerifyState
    from baton_server.journal.application.handlers import VerifyStateHandler
    from baton_server.journal.application.state_verification import OverBudget, StateVerifier
    from baton_server.shared.kernel.attribution import TrustLevel
    from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, Scope, Surface
    from baton_server.shared.kernel.transactions import TransactionSettings, bind_transaction_settings
    from baton_server.shared.persistence.clock import PostgresDatabaseClock
    from baton_server.shared.persistence.settings import TransactionSettingsCustomizer

    config = Config({"pyfly": {"data": {"relational": {"enabled": True, "url": url, "pool": {"size": 2}}}}})
    repositories = (JournalRepository, SqlStateFold, SqlVerifiedState, SqlPositions)
    async with await data_slice(TransactionSettingsCustomizer, *repositories, config=config):
        journal = Journal(JournalRepository(), PostgresDatabaseClock())
        directory = RestoredProjects(organizations)
        verifier = StateVerifier(SqlStateFold(), SqlVerifiedState(), SqlPositions(), journal, readers=directory)
        handler = VerifyStateHandler(verifier)

        async def verify(auditor: Auditor, family: str, project_id: str | None) -> dict[str, Any]:
            org_id, member_id = uuid.UUID(auditor.org_id), uuid.UUID(auditor.member_id)
            principal = Principal(
                org_id=org_id,
                kind=PrincipalKind.MEMBER,
                scopes=frozenset({Scope.READ, Scope.JOURNAL_READ}),
                trust=TrustLevel.CONSOLE,
                surface=Surface.CONSOLE,
                member_id=member_id,
                org_role=OrgRole.ADMIN if auditor.admin else OrgRole.AUDITOR,
            )
            command = VerifyState(
                principal, families=(family,), project_id=uuid.UUID(project_id) if project_id else None
            )
            with bind_transaction_settings(TransactionSettings(org_id, member_id, STATE_REQUEST_ID)):
                try:
                    async with TransactionTemplate().transaction():
                        body: dict[str, Any] = await handler.do_handle(command)
                except OverBudget as error:
                    raise TooLargeError(f"{family} of {auditor.org_id}") from error
            return body

        return await check_state(organizations, verify)


def verify_state(port: int, clock: Clock, measured: Measurements) -> None:
    """The state verification on the restored database, as ``baton_app`` with a password of this run only."""
    password = secrets.token_hex(24)
    restored_sql(
        "SET log_statement = 'none'; SET log_min_error_statement = 'panic'; "
        f"ALTER ROLE baton_app PASSWORD '{password}';",
        hidden=(password,),
    )
    organizations = auditors()
    url = f"postgresql+asyncpg://baton_app:{password}@127.0.0.1:{port}/baton"
    began = time.monotonic()
    try:
        measured.state, measured.state_unfinished = asyncio.run(server_verify(url, organizations))
    except Exception as error:  # the server's own failure, reported without the URL that holds the password
        message = f"the state verification failed: {type(error).__name__}: {error}".replace(password, "…")
        raise DrillError(message) from None
    clock.phase("verify state", began)


def drill(scale: float, write_seconds: float, say: Callable[[str], None]) -> Measurements:
    image = postgres_image(COMPOSE_FILE.read_text(encoding="utf-8"))
    measured = Measurements(scale)
    clock = Clock(say, measured.phases)
    port = free_port()
    remove_everything()
    prepare_source(image, scale, port, say, measured)
    base_backup(image, say, measured)
    killed = asyncio.run(write_until_crash(port, write_seconds, say, measured))
    subprocess.run(compose("rm", "--force", "--stop", "postgres"), capture_output=True, check=False)
    subprocess.run(["docker", "volume", "rm", "--force", f"{PROJECT}_postgres-data"], capture_output=True, check=False)
    clock.phase("lose the host", killed)
    restored = free_port()
    restore(image, clock, measured, restored)
    verify(clock, measured)
    verify_state(restored, clock, measured)
    return measured


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--scale", type=float, default=0.1, help="share of the NFR-6 data set to load (default 0.1)")
    parser.add_argument(
        "--write-seconds",
        type=float,
        default=90.0,
        help=f"seconds of acknowledged commits before the crash (90; at least {ARCHIVE_TIMEOUT_SECONDS:g}, the "
        "archive_timeout)",
    )
    parser.add_argument("--evidence", type=Path, help="write the measurements as JSON to this file")
    parser.add_argument(
        "--keep",
        action="store_true",
        help="keep the containers and volumes for inspection; they hold the database's data, base backup and WAL, so "
        f"remove them after: docker compose -p {PROJECT} down --volumes; docker rm -f {RESTORE_CONTAINER}; "
        f"docker volume rm {BACKUP_VOLUME} {RESTORE_VOLUME}",
    )
    arguments = parser.parse_args(argv)
    if not arguments.write_seconds >= ARCHIVE_TIMEOUT_SECONDS:
        parser.error(
            f"--write-seconds must be at least {ARCHIVE_TIMEOUT_SECONDS:g}: the WAL is archived every "
            f"{ARCHIVE_TIMEOUT_SECONDS:g} s, so a crash sooner leaves no acknowledged commit in the archive and no "
            "recovery point to measure"
        )

    def say(text: str) -> None:
        print(f"restore drill: {text}", flush=True)

    try:
        measured = drill(arguments.scale, arguments.write_seconds, say)
    except DrillError as error:
        print(f"restore drill could not run: {error}", file=sys.stderr)
        return 2
    finally:
        if not arguments.keep:
            remove_everything()
    estimate = year_estimate(measured)
    failures = verdict(measured, estimate)
    print(report(measured, estimate, failures))
    if arguments.evidence is not None:
        evidence: dict[str, Any] = {
            **asdict(measured),
            "rpo_seconds": measured.rpo_seconds,
            "rto_seconds": measured.rto_seconds,
            "lost_commits": measured.lost_commits,
            "year_estimate": estimate,
            "targets": {"rpo_seconds": RPO_LIMIT_SECONDS, "rto_seconds": RTO_LIMIT_SECONDS},
            "failures": failures,
        }
        arguments.evidence.write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
