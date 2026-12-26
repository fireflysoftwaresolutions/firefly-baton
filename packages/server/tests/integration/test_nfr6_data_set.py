"""The NFR-6 data set (nfr6_data.sql) as its users load it: the plan suite, the performance runs against a real
server, the restore drill's state verification and the nightly one. Loaded into PostgreSQL 17 at a share of its row
counts (the drill's own scaling, ``BATON_NFR6_SCALE``, 0.1 by default as the drill loads it: 65,000 claims and 20,000
work items in 60 projects):

- every family of every organization agrees with its journal (``verifyState`` through the server's own handler, as
  the drill runs it), and every state row was compared, with ``baton_app``'s idle timeout shorter than the walks: the
  unit that records waits for the walk without being cut;
- one project at a time and then without a project, as the nightly job narrows a family past its budget, every
  family still agrees and every state row is compared once;
- a walk narrowed to a project, or to no project, reads the project's journal entries and rows on their indexes, a
  page at a time, and the briefing's claims by others of a source read that source's only;
- every organization has an active auditor or admin, the member the drill verifies as;
- no live claim of any source covers every path: a path nobody claimed is free in each source;
- every waiting claim waits behind a granted claim of its file;
- ``perf/keep_live.sql`` keeps the data set's live sessions and waiting claims off the sweeper's lists;
- a real ``baton-server`` on the data set starts a session with its briefing, grants a claim on a free path (its
  fencing token after the data set's), and does not grant a path a live claim of the data set holds.

Up to the drill's scale of 0.1 every family verifies in one walk. At the full scale (``BATON_NFR6_SCALE=1``) the
claims of the whole organization, and at times its work items, need more than one walk's 20-second budget: the
drill and the nightly job verify them one project at a time (at most 4 seconds a project), so the first test reports
them as narrowed checks there.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import subprocess
import sys
import time
import uuid
from collections.abc import AsyncIterator, Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest
from pyfly.observability.metrics import MetricsRegistry

from baton_protocol.ids import decode, encode
from baton_protocol.paths.overlap import keys_overlap
from baton_protocol.paths.patterns import parse_pattern
from baton_server.coordination.adapters.persistence.claims import ClaimRepository
from baton_server.identity.adapters.persistence.identity import SqlTokens
from baton_server.identity.domain.tokens import TokenKind, generate_token, new_token
from baton_server.journal.adapters.persistence import (
    ChainRepository,
    JournalRepository,
    RetentionRepository,
    SqlPositions,
    SqlStateFold,
    SqlVerifiedState,
)
from baton_server.journal.application.api import Journal
from baton_server.journal.application.jobs import StateVerificationJob
from baton_server.journal.application.state_verification import OverBudget, StateVerification, StateVerifier
from baton_server.journal.domain.state import NO_PROJECT, Family
from baton_server.ledger.domain.refs import NodeRef
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.principal import Scope
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.observability.metrics import BatonMetrics
from baton_server.shared.persistence.clock import PostgresDatabaseClock
from packages.server.tests.integration.conftest import BatonDatabase
from packages.server.tests.integration.test_history_query_plans import captured
from packages.server.tests.integration.test_state_verification_plans import (
    LIMIT,
    PROJECT_SUBJECT_INDEX,
    plans,
    read_from,
)
from packages.server.tests.integration.units import in_unit, slice_of
from packages.server.tests.mcp.support import free_port
from tools.restore_drill import AUDITORS, PROJECTS, STATE_FAMILIES, Auditor, StateCheck, scaled_data_set, server_verify

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the replica is stopped with a POSIX signal")

DATA = Path(__file__).with_name("nfr6_data.sql")
KEEP_LIVE = Path(__file__).with_name("perf") / "keep_live.sql"
SCALE = float(os.environ.get("BATON_NFR6_SCALE", "0.1"))
IDLE_TIMEOUT = "500ms"
"""``baton_app``'s idle timeout while the drill verifies (10 seconds in a deployment): shorter than any walk here."""
ORG = uuid.UUID("0193f000-0000-7000-8000-00000000000a")
STARTUP_SECONDS = 90.0
FREE_PATH = "docs/claims/{}.md"
"""A path no claim of the data set names: under no claimed folder, and not a top-level file."""

STATE_ROWS = {
    "claims": "SELECT count(*) FROM baton.claims WHERE org_id = $1",
    "work_items": "SELECT count(*) FROM baton.work_items WHERE org_id = $1",
    "handoffs": "SELECT count(*) FROM baton.handoffs WHERE org_id = $1",
    "runs": "SELECT (SELECT count(*) FROM baton.progress_runs WHERE org_id = $1) "
    "+ (SELECT count(*) FROM baton.run_steps WHERE org_id = $1)",
}
"""The state rows of each family, every one of which a verification compares with its journal fold."""
JOB_REPOSITORIES = (
    JournalRepository,
    ChainRepository,
    RetentionRepository,
    SqlStateFold,
    SqlVerifiedState,
    SqlPositions,
)
LARGEST_PROJECT = (
    "SELECT project_id FROM baton.claims WHERE org_id = $1 AND state IN ('granted', 'waiting') "
    "GROUP BY project_id ORDER BY count(*) DESC, project_id LIMIT 1"
)
SMALLEST_SOURCE = (
    "SELECT source_id FROM baton.claims WHERE org_id = $1 AND state = 'granted' "
    "GROUP BY source_id ORDER BY count(*), source_id LIMIT 1"
)
SEAT = """
SELECT m.id AS member_id, d.id AS device_id, s.id AS source_id, s.normalized_url
  FROM baton.claims c
  JOIN baton.sources s ON s.org_id = c.org_id AND s.id = c.source_id
  JOIN baton.source_bindings b ON b.org_id = s.org_id AND b.source_id = s.id
  JOIN baton.projects p ON p.org_id = b.org_id AND p.id = b.project_id
  JOIN baton.team_members tm ON tm.org_id = p.org_id AND tm.team_id = p.team_id
  JOIN baton.members m ON m.org_id = tm.org_id AND m.id = tm.member_id AND m.status = 'active' AND m.org_role = 'member'
  JOIN baton.devices d ON d.org_id = m.org_id AND d.member_id = m.id
 WHERE c.org_id = $1 AND c.state IN ('granted', 'waiting')
 GROUP BY m.id, d.id, s.id, s.normalized_url
 ORDER BY count(*) DESC, m.id LIMIT 1
"""
"""A member of the team of the source with the most live claims (the monorepo), and that source: neither its admin nor
its auditor, who views the projects without working in them."""


@pytest.fixture(scope="module")
def nfr6(database_factory: Callable[..., BatonDatabase]) -> BatonDatabase:
    database = database_factory("baton_nfr6_data")

    async def load() -> None:
        async with database.connect() as connection:
            await connection.execute(scaled_data_set(DATA.read_text(encoding="utf-8"), SCALE), timeout=3600)
            await connection.execute("VACUUM ANALYZE", timeout=3600)

    database.run(load())
    return database


async def organizations(database: BatonDatabase) -> list[Auditor]:
    """Each organization with the member the drill verifies as and its projects (the drill's ``auditors``)."""
    async with database.connect() as connection:
        projects: dict[str, list[str]] = {}
        for row in await connection.fetch(PROJECTS):
            projects.setdefault(str(row["org_id"]), []).append(str(row["id"]))
        found = []
        for row in await connection.fetch(AUDITORS):
            org_id, member = str(row[0]), row[1]
            assert member is not None, f"organization {org_id} has no active auditor or admin"
            member_id, _, role = member.partition("|")
            found.append(Auditor(org_id, member_id, role == "admin", tuple(projects.get(org_id, ()))))
    return found


async def scalar(connection: Any, sql: str, *arguments: object) -> int:
    value = await connection.fetchval(sql, *arguments)
    assert value is not None, sql
    return int(value)


def _checked(checks: list[StateCheck], org_id: str, family: str) -> list[int]:
    whole = [check.checked for check in checks if check.org_id == org_id and check.family == family]
    return whole if whole else [0]


async def idle_timeout(database: BatonDatabase, value: str | None) -> None:
    """``baton_app``'s idle timeout in the database, for the connections opened from now on (None: the role's)."""
    setting = (
        f"SET idle_in_transaction_session_timeout = '{value}'" if value else "RESET idle_in_transaction_session_timeout"
    )
    async with database.connect() as connection:
        await connection.execute(f'ALTER ROLE baton_app IN DATABASE "{database.name}" {setting}')


async def test_every_family_of_every_organization_agrees_with_its_journal(nfr6: BatonDatabase) -> None:
    auditors = await organizations(nfr6)
    assert len(auditors) == 2
    await idle_timeout(nfr6, IDLE_TIMEOUT)
    try:
        checks, unfinished = await server_verify(nfr6.url("baton_app", driver="asyncpg"), auditors)
    finally:
        await idle_timeout(nfr6, None)
    assert unfinished == []  # past the budget at the full scale, a family is verified one project at a time
    differences = [check for check in checks if not check.agree]
    assert differences == [], differences
    async with nfr6.connect() as connection:
        for auditor in auditors:
            for family in STATE_FAMILIES:
                rows = await scalar(connection, STATE_ROWS[family], uuid.UUID(auditor.org_id))
                compared = sum(_checked(checks, auditor.org_id, family))
                assert compared == rows, (auditor.org_id, family, compared, rows)
        assert await scalar(connection, STATE_ROWS["claims"], ORG) > 0  # the walk compared real rows


class WholeOrganizationsPastTheBudget(StateVerifier):
    """A verifier whose walks over a whole organization run past the budget, as the largest one's claims do at the
    full scale: the nightly job narrows every family."""

    def __init__(self) -> None:
        super().__init__(SqlStateFold(), SqlVerifiedState(), SqlPositions(), Journal(JournalRepository(), clock()))

    async def compare(
        self,
        org_id: uuid.UUID,
        families: Sequence[Family],
        *,
        project_id: uuid.UUID | None = None,
        up_to_position: int | None = None,
    ) -> StateVerification:
        if project_id is None:
            raise OverBudget()
        return await super().compare(org_id, families, project_id=project_id, up_to_position=up_to_position)


def clock() -> PostgresDatabaseClock:
    return PostgresDatabaseClock()


async def test_one_project_at_a_time_and_then_without_a_project_every_row_is_compared_once(nfr6: BatonDatabase) -> None:
    async with nfr6.connect() as connection:
        recorded = await scalar(connection, "SELECT count(*) FROM baton.journal_entries WHERE trust = 'system'")
    async with slice_of(nfr6, *JOB_REPOSITORIES, pool_size=4):
        job = StateVerificationJob(
            WholeOrganizationsPastTheBudget(), RetentionRepository(), BatonMetrics(MetricsRegistry())
        )
        checks = await job.verify_state()

    narrowed = [check for check in checks if check.project_id is not None]
    assert {check.project_id for check in narrowed} >= {NO_PROJECT}
    assert [check for check in narrowed if check.agree is not True] == []
    assert {(check.org_id, check.family) for check in checks if check.project_id is None and check.over_budget} == {
        (org_id, family) for org_id in {check.org_id for check in checks} for family in Family
    }
    compared: dict[tuple[uuid.UUID, str], int] = {}
    async with nfr6.connect() as connection:
        entries = await connection.fetch(
            "SELECT org_id, payload FROM baton.journal_entries WHERE type = 'journal.state_verified' "
            "AND trust = 'system' ORDER BY recorded_at OFFSET $1",
            recorded,
        )
        for entry in entries:
            for family, count in json.loads(entry["payload"])["checked"].items():
                compared[(entry["org_id"], family)] = compared.get((entry["org_id"], family), 0) + count
        for org_id in {check.org_id for check in checks}:
            for family in STATE_FAMILIES:
                rows = await scalar(connection, STATE_ROWS[family], org_id)
                assert compared.get((org_id, family), 0) == rows, (org_id, family)


async def test_a_narrowed_walk_and_the_briefing_read_on_their_indexes_a_page_at_a_time(nfr6: BatonDatabase) -> None:
    async with nfr6.connect() as connection:
        project = await connection.fetchval(LARGEST_PROJECT, ORG)
        source = await connection.fetchval(SMALLEST_SOURCE, ORG)
        member = await connection.fetchval("SELECT id FROM baton.members WHERE org_id = $1 ORDER BY id LIMIT 1", ORG)
        bound = await connection.fetchval(
            "SELECT project_id FROM baton.source_bindings WHERE org_id = $1 AND source_id = $2 LIMIT 1", ORG, source
        )
    assert project is not None
    assert source is not None
    assert bound is not None
    assert member is not None
    fold, state, positions, claims = SqlStateFold(), SqlVerifiedState(), SqlPositions(), ClaimRepository()

    async def pages() -> None:
        moment = await positions.resolve(ORG, await positions.head(ORG))
        for subject_type in ("claim", "item"):
            for narrowed in (project, NO_PROJECT):
                _, cursor = await fold.folded(ORG, subject_type, moment, project_id=narrowed, after=None, limit=LIMIT)
                if cursor is not None:
                    await fold.folded(ORG, subject_type, moment, project_id=narrowed, after=cursor, limit=LIMIT)
                rows = await state.stated(ORG, subject_type, moment, project_id=narrowed, after=None, limit=LIMIT)
                if rows:
                    await state.stated(
                        ORG, subject_type, moment, project_id=narrowed, after=rows[-1].subject, limit=LIMIT
                    )
        await claims.others_in_source(ORG, source, besides_session=None, branch_keys=None, limit=5, project_id=bound)
        await claims.others_by_branch(ORG, source, besides_session=None, project_id=bound)

    async with slice_of(nfr6, SqlStateFold, SqlVerifiedState, SqlPositions, ClaimRepository, pool_size=2):
        with captured() as sent:
            await in_unit(TransactionSettings(ORG, member, "nfr6-data-set"), pages, read_only=True, snapshot=True)
    found = await plans(nfr6, ORG, sent)

    probes = [plan for plan in found if plan.sql.lstrip().upper().startswith("WITH RECURSIVE")]
    assert len(probes) >= 4
    for plan in probes:  # one probe per subject, in the project index's order
        assert any(PROJECT_SUBJECT_INDEX.match(name) for name in plan.indexes), (plan.sql[:300], plan.indexes)
        assert not [node for node in plan.forced if node["Node Type"] == "Sort"], plan.described()
    for table, index in (("claims", "claims_project_id_ix"), ("work_items", "work_items_project_id_ix")):
        pages_of = [  # the state side's pages: the as_of union of the table and its history, a page at a time
            plan for plan in found if f"FROM baton.{table} " in plan.sql and ") AS as_of ORDER BY" in plan.sql
        ]
        assert len(pages_of) >= 3, table
        for plan in pages_of:
            assert index in plan.indexes, (table, plan.indexes)
            assert read_from(plan.forced, table) <= 2 * LIMIT, (table, read_from(plan.forced, table))
    shown = [plan for plan in found if "baton.claims.source_id = " in plan.sql and " LIMIT " in plan.sql]
    counted = [plan for plan in found if "GROUP BY baton.claims.branch_key" in plan.sql]
    assert (len(shown), len(counted)) == (1, 1), "the briefing's limited read and its narrow count"
    assert " OVER " not in shown[0].sql
    for plan in (*shown, *counted):
        assert "claims_source_live_ix" in plan.indexes, (plan.sql[:200], plan.indexes)


async def test_no_live_claim_of_a_source_covers_a_path_nobody_claimed(nfr6: BatonDatabase) -> None:
    free = parse_pattern(FREE_PATH.format("new")).key
    async with nfr6.connect() as connection:
        root_like = await connection.fetch(
            "SELECT cp.source_id, cp.pattern_key, c.state FROM baton.claim_patterns cp "
            "JOIN baton.claims c ON c.org_id = cp.org_id AND c.id = cp.claim_id "
            "WHERE cp.org_id = $1 AND cp.live AND cp.prefix_key = ''",
            ORG,
        )
        sources = await scalar(
            connection,
            "SELECT count(DISTINCT source_id) FROM baton.claims WHERE org_id = $1 AND state IN ('granted', 'waiting')",
            ORG,
        )
    assert root_like, "the data set has root-like claims: every check of a source reads them"
    covering = [row for row in root_like if keys_overlap(free, tuple(row["pattern_key"].split("/")))]
    assert covering == []
    assert [row for row in root_like if row["state"] == "waiting"] == []
    assert len({row["source_id"] for row in root_like}) > 1
    assert sources > 1


async def test_every_waiting_claim_waits_behind_a_granted_claim_of_its_file(nfr6: BatonDatabase) -> None:
    async with nfr6.connect() as connection:
        waiting = await connection.fetch(
            "SELECT w.id, (SELECT count(*) FROM baton.claim_patterns hp "
            "              JOIN baton.claims h ON h.org_id = hp.org_id AND h.id = hp.claim_id "
            "              WHERE hp.org_id = w.org_id AND hp.source_id = wp.source_id AND hp.live "
            "                AND hp.prefix_key = wp.prefix_key AND hp.pattern_key = wp.pattern_key "
            "                AND h.state = 'granted' AND h.granted_at < w.queued_at) AS holders "
            "  FROM baton.claims w JOIN baton.claim_patterns wp ON wp.org_id = w.org_id AND wp.claim_id = w.id "
            " WHERE w.org_id = $1 AND w.state = 'waiting' AND wp.ord = 0",
            ORG,
        )
    assert waiting, "the data set has waiting claims: the queue reads and the claim views read them"
    assert [row["id"] for row in waiting if row["holders"] == 0] == []


AGED = """
BEGIN;
SET LOCAL session_replication_role = replica;
UPDATE baton.sessions
   SET last_heartbeat_at = last_heartbeat_at - interval '1 hour',
       last_activity_at = last_activity_at - interval '1 hour', lease_end = lease_end - interval '1 hour'
 WHERE state IN ('active', 'idle');
UPDATE baton.claims SET wait_until = wait_until - interval '1 hour' WHERE state = 'waiting';
UPDATE baton.claims SET hold_until = hold_until - interval '8 hours'
 WHERE state = 'granted' AND lease_class = 'session';
COMMIT;
"""
"""The data set after a pause, as a measurement run finds it: every lease, wait and idle timer of it run out, and its
held claims past their longest hold (7 hours after the load)."""
DUE = """
SELECT (SELECT count(*) FROM baton.sessions WHERE state IN ('active', 'idle')
           AND (lease_end <= now() + interval '5 minutes' OR last_heartbeat_at < now() - interval '20 seconds'))
         AS sessions,
       (SELECT count(*) FROM baton.sessions WHERE state = 'active' AND last_activity_at < now() - interval '5 minutes')
         AS turning_idle,
       (SELECT count(*) FROM baton.claims WHERE state = 'waiting' AND wait_until <= now() + interval '5 minutes')
         AS waiting,
       (SELECT count(*) FROM baton.claims WHERE state = 'granted' AND lease_class = 'session'
           AND hold_until <= now() + interval '5 minutes') AS held,
       (SELECT count(*) FROM baton.sessions WHERE state IN ('active', 'idle')) AS live
"""
"""What the sweeper would take within five minutes: sessions whose lease ends or heartbeat stopped, active sessions
the idle timer (15 minutes by default) would turn idle, waiters past their wait, held claims past their hold; and the
live sessions there are."""
LIVE_SESSION = (
    "SELECT org_id, id, member_id, device_id FROM baton.sessions WHERE state = 'active' AND org_id = $1 "
    "ORDER BY id OFFSET $2 LIMIT 1"
)
WAITER = (
    "SELECT org_id, id, holder_session_id FROM baton.claims WHERE state = 'waiting' AND org_id = $1 ORDER BY id LIMIT 1"
)
REWRITTEN = (
    "UPDATE baton.sessions SET state = 'idle', sys_from_txn = gen_random_uuid(), sys_from_at = now() "
    "WHERE org_id = $1 AND id = $2",
    "UPDATE baton.claims SET sys_from_txn = gen_random_uuid(), sys_from_at = now() WHERE org_id = $1 AND id = $2",
)
"""A data set session the server's idle timer turned idle, and a waiting claim the server wrote: each a new version."""
OWN_SESSION = """
INSERT INTO baton.sessions (org_id, id, member_id, agent_id, device_id, project_id, source_id, host_kind,
                            host_session_id, liveness, trust, branch, state, started_at, last_heartbeat_at,
                            last_activity_at, lease_end, sys_from_txn, sys_from_at)
SELECT org_id, $3::uuid, member_id, agent_id, device_id, project_id, source_id, host_kind, 'measurement-' || $3::uuid,
       liveness, trust, branch, 'active', now() - interval '2 hours', now() - interval '1 hour',
       now() - interval '1 hour', now() - interval '1 hour', gen_random_uuid(), now() - interval '2 hours'
  FROM baton.sessions WHERE org_id = $1 AND id = $2
"""
"""A session a measurement's own client started on a data set member's device, whose client stopped an hour ago."""


async def test_keep_live_holds_the_live_sessions_and_waiting_claims_off_the_sweep(nfr6: BatonDatabase) -> None:
    async with nfr6.connect() as connection:
        await connection.execute(AGED)
        await connection.execute(KEEP_LIVE.read_text(encoding="utf-8"))
        due = await connection.fetchrow(DUE)
    assert due is not None
    assert (due["sessions"], due["turning_idle"], due["waiting"], due["held"]) == (0, 0, 0, 0)
    assert due["live"] > 0


async def test_keep_live_keeps_the_data_sets_rows_the_server_rewrote_and_leaves_a_measurements_own(
    nfr6: BatonDatabase,
) -> None:
    own_id = uuid7()
    async with nfr6.connect() as connection:
        session = await connection.fetchrow(LIVE_SESSION, ORG, 3)
        waiter = await connection.fetchrow(WAITER, ORG)
        assert session is not None
        assert waiter is not None
        async with connection.transaction():
            await connection.execute("SET LOCAL session_replication_role = replica")
            await connection.execute(REWRITTEN[0], ORG, session["id"])
            await connection.execute(REWRITTEN[1], ORG, waiter["id"])
            await connection.execute(OWN_SESSION, ORG, session["id"], own_id)
        try:
            await connection.execute(AGED)
            own_before = await connection.fetchrow(
                "SELECT last_heartbeat_at, lease_end FROM baton.sessions WHERE org_id = $1 AND id = $2", ORG, own_id
            )
            await connection.execute(KEEP_LIVE.read_text(encoding="utf-8"))
            rewritten = await connection.fetchrow(
                "SELECT s.lease_end > now() + interval '5 minutes' AS leased, "
                "       s.last_heartbeat_at >= now() - interval '20 seconds' AS beating, "
                "       (SELECT c.wait_until > now() + interval '5 minutes' FROM baton.claims c "
                "         WHERE c.org_id = $1 AND c.id = $3) AS waiting "
                "  FROM baton.sessions s WHERE s.org_id = $1 AND s.id = $2",
                ORG,
                session["id"],
                waiter["id"],
            )
            own_after = await connection.fetchrow(
                "SELECT last_heartbeat_at, lease_end FROM baton.sessions WHERE org_id = $1 AND id = $2", ORG, own_id
            )
        finally:
            async with connection.transaction():
                await connection.execute("SET LOCAL session_replication_role = replica")
                await connection.execute("DELETE FROM baton.sessions WHERE org_id = $1 AND id = $2", ORG, own_id)
                await connection.execute(
                    "UPDATE baton.sessions SET state = 'active' WHERE org_id = $1 AND id = $2", ORG, session["id"]
                )
    assert rewritten is not None
    assert dict(rewritten) == {"leased": True, "beating": True, "waiting": True}
    assert own_after == own_before  # the measurement's own client keeps its own timing


async def test_keep_live_holds_one_row_at_a_time_so_a_grant_holding_a_waiter_cannot_deadlock_with_it(
    nfr6: BatonDatabase,
) -> None:
    """A grant locks a waiting claim of the data set, then the row of its holder's session to extend the lease, as
    ``SessionLeases.extend`` does. The keeper holds no row while it waits for another (it holds at most one, and
    skips a row a grant holds), so the two never wait for each other."""
    async with nfr6.connect() as grant, nfr6.connect() as keeper:
        waiter = await grant.fetchrow(WAITER, ORG)
        assert waiter is not None
        transaction = grant.transaction()
        await transaction.start()
        try:
            await grant.execute("SET LOCAL session_replication_role = replica")
            await grant.execute("SET LOCAL lock_timeout = '20s'")
            await grant.execute(
                "SELECT 1 FROM baton.claims WHERE org_id = $1 AND id = $2 FOR UPDATE", ORG, waiter["id"]
            )
            keeping = asyncio.ensure_future(keeper.execute(KEEP_LIVE.read_text(encoding="utf-8")))
            pid = keeper.get_server_pid()
            deadline = time.monotonic() + 120
            while not keeping.done() and time.monotonic() < deadline:  # done, or waiting for a row the grant holds
                state = await grant.fetchval("SELECT wait_event_type FROM pg_stat_activity WHERE pid = $1", pid)
                if state == "Lock":
                    break
            await grant.execute(
                "UPDATE baton.sessions SET lease_end = greatest(lease_end, now() + interval '10 minutes') "
                "WHERE org_id = $1 AND id = $2",
                ORG,
                waiter["holder_session_id"],
            )
        finally:
            await transaction.commit()
        await asyncio.wait_for(keeping, timeout=120)
        await keeper.execute(KEEP_LIVE.read_text(encoding="utf-8"))  # the next run renews the row it skipped
        renewed = await keeper.fetchval(
            "SELECT wait_until > now() + interval '20 minutes' FROM baton.claims WHERE org_id = $1 AND id = $2",
            ORG,
            waiter["id"],
        )
    assert renewed is True


@dataclass(frozen=True)
class Seat:
    url: str
    token: str
    source: str
    remote: str
    held: str
    holder: str
    top_fencing_token: int


async def device_token(database: BatonDatabase, member_id: uuid.UUID, device_id: uuid.UUID) -> str:
    """A real device token of a member of the data set, written through the server's token repository."""
    secret = generate_token(TokenKind.DEVICE)
    token = new_token(
        org_id=ORG,
        token_id=uuid7(),
        secret=secret,
        scopes=frozenset({Scope.READ, Scope.CLAIMS, Scope.WORK}),
        now=dt.datetime.now(dt.UTC),  # a device token lives for days: the clocks' skew does not matter here
        subject_member_id=member_id,
        device_id=device_id,
    )
    tokens = SqlTokens()
    async with slice_of(database, SqlTokens, pool_size=2):
        await in_unit(TransactionSettings(ORG, member_id, "nfr6-data-set"), lambda: tokens.add(token))
    return secret.plaintext


def _answers(url: str) -> bool:
    try:
        return httpx.get(url, timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


@pytest.fixture(scope="module")
def seat(nfr6: BatonDatabase, tmp_path_factory: pytest.TempPathFactory) -> Iterator[Seat]:
    """``baton-server`` on the data set, after one run of the keeper, and a member's device token."""

    async def prepare() -> tuple[str, str, str, str, str, int]:
        async with nfr6.connect() as connection:
            await connection.execute(KEEP_LIVE.read_text(encoding="utf-8"))
            row = await connection.fetchrow(SEAT, ORG)
            assert row is not None
            held = await connection.fetchrow(
                "SELECT cp.pattern, c.id FROM baton.claims c "
                "JOIN baton.claim_patterns cp ON cp.org_id = c.org_id AND cp.claim_id = c.id AND cp.ord = 0 "
                "WHERE c.org_id = $1 AND c.source_id = $2 AND c.state = 'granted' AND c.mode = 'exclusive' "
                "AND cp.is_literal ORDER BY c.id LIMIT 1",
                ORG,
                row["source_id"],
            )
            assert held is not None
            top = await scalar(connection, "SELECT max(fencing_token) FROM baton.claims")
        token = await device_token(nfr6, row["member_id"], row["device_id"])
        remote = f"https://{row['normalized_url']}.git"
        return token, encode("src", row["source_id"]), remote, held["pattern"], encode("clm", held["id"]), top

    token, source, remote, held, holder, top = nfr6.run(prepare())
    port, management = free_port(), free_port()
    url = f"http://127.0.0.1:{port}"
    environment = {key: value for key, value in os.environ.items() if not key.startswith(("PYFLY_", "BATON_"))}
    environment.update(
        {
            "PYFLY_PROFILES_ACTIVE": "test",
            "PYFLY_DATA_RELATIONAL_URL": nfr6.url("baton_app", driver="asyncpg"),
            "PYFLY_SERVER_HOST": "127.0.0.1",
            "PYFLY_SERVER_PORT": str(port),
            "PYFLY_MANAGEMENT_SERVER_PORT": str(management),
            "PYFLY_BATON_PUBLIC_URL": url,
            "PYTHONUTF8": "1",
        }
    )
    log_path = tmp_path_factory.mktemp("nfr6-server") / "baton-server.log"
    with log_path.open("wb") as log:
        process = subprocess.Popen(
            [sys.executable, "-m", "baton_server.main"], env=environment, stdout=log, stderr=subprocess.STDOUT
        )
        try:
            deadline = time.monotonic() + STARTUP_SECONDS
            while not _answers(f"http://127.0.0.1:{management}/actuator/health/readiness"):
                if process.poll() is not None or time.monotonic() > deadline:
                    log.flush()
                    pytest.fail(f"baton-server did not become ready: {log_path.read_text(errors='replace')[-3000:]}")
                time.sleep(0.2)
            yield Seat(url, token, source, remote, held, holder, top)
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


@pytest.fixture
async def client(seat: Seat) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(
        base_url=seat.url, headers={"Authorization": f"Bearer {seat.token}"}, timeout=60
    ) as client:
        yield client


async def start_session(client: httpx.AsyncClient, seat: Seat) -> httpx.Response:
    return await client.post(
        "/v1/sessions",
        headers={"Idempotency-Key": str(uuid.uuid4())},
        json={
            "host_kind": "claude-code",
            "host_session_id": f"nfr6-test-{uuid.uuid4()}",
            "hooks": "active",
            "repo": {"remote": seat.remote, "branch": "main"},
        },
    )


async def claim(client: httpx.AsyncClient, seat: Seat, path: str) -> httpx.Response:
    started = await start_session(client, seat)
    assert started.status_code == 201, started.text[:500]
    body = started.json()
    return await client.post(
        "/v1/claims",
        headers={"Idempotency-Key": str(uuid.uuid4()), "Authorization": f"Bearer {body['session_token']['token']}"},
        json={
            "resource": {"kind": "path", "source": seat.source, "patterns": [path]},
            "mode": "exclusive",
            "session": body["session"]["id"],
        },
    )


async def test_a_session_starts_on_the_data_set_with_its_briefing(client: httpx.AsyncClient, seat: Seat) -> None:
    started = await start_session(client, seat)
    assert started.status_code == 201, started.text[:500]
    body = started.json()
    briefing = await client.get(
        f"/v1/sessions/{body['session']['id']}/briefing",
        headers={"Authorization": f"Bearer {body['session_token']['token']}"},
    )
    assert briefing.status_code == 200, briefing.text[:500]


async def test_a_claim_on_a_path_nobody_claimed_is_granted_after_the_data_sets_fencing_tokens(
    client: httpx.AsyncClient, seat: Seat
) -> None:
    answer = await claim(client, seat, FREE_PATH.format(uuid.uuid4().hex))
    assert answer.status_code == 200, answer.text[:500]
    outcome = answer.json()
    assert outcome["outcome"] == "granted"
    assert outcome["claim"]["fencing_token"] > seat.top_fencing_token


async def test_a_claim_on_a_path_a_live_claim_of_the_data_set_holds_is_not_granted(
    client: httpx.AsyncClient, seat: Seat
) -> None:
    answer = await claim(client, seat, seat.held)
    assert answer.status_code == 409, answer.text[:500]
    assert seat.holder in answer.text


async def test_every_trace_edge_names_its_nodes_as_the_api_does(nfr6: BatonDatabase) -> None:
    async with nfr6.connect() as connection:
        nodes = await connection.fetch(
            "SELECT from_type AS t, from_id AS i FROM baton.trace_edges "
            "UNION SELECT to_type, to_id FROM baton.trace_edges"
        )
        counted = await connection.fetchrow(
            "SELECT count(*) FILTER (WHERE to_type = 'item') AS to_items, "
            "count(*) FILTER (WHERE from_type = 'session') AS from_sessions FROM baton.trace_edges"
        )
    refused = []
    for node in nodes:
        try:
            NodeRef.parse(f"{node['t']}:{node['i']}")
        except ValidationFailed as error:
            refused.append((node["t"], node["i"], str(error)))
    assert refused[:5] == []
    assert counted is not None
    assert counted["to_items"] > 0
    assert counted["from_sessions"] > 0


async def project_of(database: BatonDatabase, source: str) -> uuid.UUID:
    async with database.connect() as connection:
        project = await connection.fetchval(
            "SELECT project_id FROM baton.source_bindings WHERE org_id = $1 AND source_id = $2 LIMIT 1",
            ORG,
            decode(source, "src"),
        )
    assert project is not None
    return project


def moment(at: dt.datetime) -> str:
    return at.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


async def test_a_walk_from_a_work_item_of_the_data_set_reaches_its_activities_results_and_sessions(
    nfr6: BatonDatabase, client: httpx.AsyncClient, seat: Seat
) -> None:
    project = await project_of(nfr6, seat.source)
    async with nfr6.connect() as connection:
        item = await connection.fetchval(
            "SELECT to_id FROM baton.trace_edges WHERE org_id = $1 AND project_id = $2 AND to_type = 'item' "
            "ORDER BY to_id LIMIT 1",
            ORG,
            project,
        )
    assert item is not None
    answer = await client.get("/v1/trace", params={"node": f"item:{item}", "direction": "both", "hops": 3})
    assert answer.status_code == 200, answer.text[:500]
    body = answer.json()
    reached = {node["ref"].split(":", 1)[0] for node in body["nodes"]}
    assert {"activity", "result", "session", "agent"} <= reached, reached
    assert {edge["relation"] for edge in body["edges"]} >= {"used", "wasGeneratedBy"}


async def test_a_claim_the_cleanup_deleted_reads_as_of_each_moment_of_its_life(
    nfr6: BatonDatabase, client: httpx.AsyncClient, seat: Seat
) -> None:
    project = await project_of(nfr6, seat.source)
    async with nfr6.connect() as connection:
        ended = await connection.fetchrow(
            "SELECT h.id, h.sys_from_at AS ended_at, h.sys_to_at AS deleted_at FROM baton.claims_history h "
            "WHERE h.org_id = $1 AND h.project_id = $2 AND h.state = 'released' "
            "AND h.sys_to_at < now() - interval '2 hours' "
            "AND NOT EXISTS (SELECT 1 FROM baton.claims c WHERE c.org_id = h.org_id AND c.id = h.id) "
            "ORDER BY h.sys_to_at DESC, h.id LIMIT 1",
            ORG,
            project,
        )
    assert ended is not None, "the data set holds the year's deleted claims in history"
    path = f"/v1/claims/{encode('clm', ended['id'])}"
    held = await client.get(path, params={"as_of": moment(ended["ended_at"] - dt.timedelta(minutes=10))})
    released = await client.get(path, params={"as_of": moment(ended["ended_at"] + dt.timedelta(days=1))})
    gone = await client.get(path, params={"as_of": moment(ended["deleted_at"] + dt.timedelta(minutes=30))})
    assert held.status_code == 200, held.text[:500]
    assert released.status_code == 200, released.text[:500]
    assert (held.json()["state"], released.json()["state"]) == ("granted", "released")
    assert gone.status_code == 404, gone.text[:500]


async def test_a_work_item_reads_as_of_a_moment_before_its_transition_in_the_backlog(
    nfr6: BatonDatabase, client: httpx.AsyncClient, seat: Seat
) -> None:
    project = await project_of(nfr6, seat.source)
    async with nfr6.connect() as connection:
        item = await connection.fetchrow(
            "SELECT id, state, sys_from_at FROM baton.work_items WHERE org_id = $1 AND project_id = $2 "
            "AND state <> 'backlog' AND sys_from_at BETWEEN now() - interval '20 days' AND now() - interval '2 days' "
            "ORDER BY id LIMIT 1",
            ORG,
            project,
        )
    assert item is not None
    path = f"/v1/items/{encode('itm', item['id'])}"
    before = await client.get(path, params={"as_of": moment(item["sys_from_at"] - dt.timedelta(days=1))})
    after = await client.get(path, params={"as_of": moment(item["sys_from_at"] + dt.timedelta(hours=1))})
    assert before.status_code == 200, before.text[:500]
    assert after.status_code == 200, after.text[:500]
    assert (before.json()["state"], after.json()["state"]) == ("backlog", item["state"])


async def test_the_first_page_of_a_projects_claims_as_of_forty_days_ago_holds_the_claims_of_then(
    nfr6: BatonDatabase, client: httpx.AsyncClient, seat: Seat
) -> None:
    project = await project_of(nfr6, seat.source)
    then = dt.datetime.now(dt.UTC) - dt.timedelta(days=40)
    answer = await client.get("/v1/claims", params={"project": encode("prj", project), "as_of": moment(then)})
    assert answer.status_code == 200, answer.text[:500]
    claims = answer.json()["items"]
    assert claims, "claims of the project existed forty days ago"
    assert [claim["id"] for claim in claims if dt.datetime.fromisoformat(claim["requested_at"]) > then] == []
