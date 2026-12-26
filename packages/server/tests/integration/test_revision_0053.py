# ruff: noqa: S608
# The SQL names tables and constraints from the test's own lists, never from input.
"""Revision 0053 on a database at 0052 that holds an organization's rows: a session, a running run, a provider and a
pending sign-in that kept a broker request.

1. Every trust check accepts ``device_watch`` (the kernel's thirteen trust levels, one rule for every table that
   records a trust), and ``session_notices`` accepts every notice kind the domain named then, ``conflict_observed``
   too (later revisions add kinds; revision 0076 tests the domain's kinds of today).
2. ``sign_in_notices_sent`` keeps one mark per kind, member, provider and day under the tenant policy: the runtime
   adds and deletes marks but never changes one, and deleting a provider deletes its marks.
3. ``console_pending_sign_ins`` loses ``broker_request`` and keeps its rows; a later ``alembic upgrade`` does not ask
   for the validation of the check that went with the column.
4. A session a replay created keeps the start of its outage (D456), never after its own start, in history too; and
   ``received_before`` reads one live event past a long replay on ``client_events_live_ix``.
5. A run ends ``ended`` with who ended it, in history too; only a run with an end time names who ended it.

The revision takes its locks before anything else, without waiting while it holds one, so a transaction of the
running version that writes a session and its journal entry while it runs commits.
"""

from __future__ import annotations

import asyncio
import dataclasses
import datetime as dt
import json
import os
import re
import secrets
import sys
import uuid
from collections.abc import AsyncIterator, Callable
from typing import Any

import asyncpg
import pytest
from pyfly.context import ApplicationContext

from baton_server.execution.adapters.persistence.execution import SqlClientEvents
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.transactions import TransactionSettings
from packages.server.tests.integration.conftest import (
    SERVER_PACKAGE,
    BatonDatabase,
    Organization,
    create_organization,
    migrate,
)
from packages.server.tests.integration.test_history_query_plans import captured, walk
from packages.server.tests.integration.units import in_unit, slice_of

BEFORE = "0052"
NOTICE_KINDS = (
    "granted_from_queue", "claim_lost", "broken", "lease_warning", "max_hold_warning", "handoff", "request", "decision",
    "lesson", "conflict_after_outage", "policy_changed", "message", "conflict_observed",
)  # fmt: skip
"""The domain's notice kinds when revision 0053 was written."""

TRUST_CHECKS = {
    ("approvals", "approvals_approver_trust_ck"),
    ("checks", "checks_ran_by_trust_ck"),
    ("comments", "comments_trust_ck"),
    ("corpus_entries", "corpus_entries_added_by_trust_ck"),
    ("document_aliases", "document_aliases_reported_by_trust_ck"),
    ("handoffs", "handoffs_sender_trust_ck"),
    ("initiative_sections", "initiative_sections_updated_by_trust_ck"),
    ("journal_entries", "journal_entries_trust_check"),
    ("lessons", "lessons_recorded_trust_check"),
    ("note_sections", "note_sections_updated_by_trust_ck"),
    ("plan_revisions", "plan_revisions_trust_ck"),
    ("policies", "policies_created_by_trust_ck"),
    ("projects", "projects_archived_by_trust_ck"),
    ("requests", "requests_answered_by_trust_ck"),
    ("requests", "requests_from_trust_ck"),
    ("results", "results_trust_ck"),
    ("sessions", "sessions_trust_check"),
}
"""Every check that lists the trust levels, by table and name (the catalog at 0052 has these and no other)."""

QUOTED = re.compile(r"'([a-z_]+)'::text")


@dataclasses.dataclass(frozen=True)
class Upgraded:
    database: BatonDatabase
    org: Organization
    provider_id: uuid.UUID
    session_id: uuid.UUID
    run_id: uuid.UUID
    text_id: uuid.UUID
    pending_hash: bytes


async def write_before(database: BatonDatabase) -> Upgraded:
    """What a database at 0052 holds: an organization with a provider, a text, a session and its running run; and a
    pending sign-in that kept a broker request (no row of the running version writes one)."""
    org = await create_organization(database)
    provider_id, session_id, run_id, text_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.identity_providers (org_id, id, kind, name, issuer, client_id, secret_ciphertext, "
            "secret_nonce, secret_key_id, secret_last4, secret_set_at, groups_from, created_by_member_id) "
            "VALUES ($1, $2, 'oidc', 'Company sign-in', $3, 'baton', $4, $5, 'k1', 'wxyz', now(), 'none', $6)",
            org.id,
            provider_id,
            f"https://login.{org.slug}.test",
            secrets.token_bytes(40),
            secrets.token_bytes(12),
            org.member_id,
        )
        await connection.execute(
            "INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment) "
            "VALUES ($1, $2, 'note', $3, 'The quarterly review moved to Friday.', $4, $5)",
            org.id,
            text_id,
            org.member_id,
            secrets.token_bytes(16),
            secrets.token_bytes(32),
        )
        await connection.execute(
            "INSERT INTO baton.sessions (org_id, id, member_id, agent_id, device_id, project_id, source_id, "
            "host_kind, liveness, trust, lease_end) VALUES ($1, $2, $3, $4, $5, $6, $7, 'claude-code', 'heartbeat', "
            "'device_hook', now() + interval '1 hour')",
            org.id,
            session_id,
            org.member_id,
            org.agent_id,
            org.device_id,
            org.project_id,
            org.source_id,
        )
        await connection.execute(
            "INSERT INTO baton.progress_runs (org_id, id, session_id, owner_member_id, project_id, goal_text_id) "
            "VALUES ($1, $2, $3, $4, $5, $6)",
            org.id,
            run_id,
            session_id,
            org.member_id,
            org.project_id,
            text_id,
        )
    pending_hash = secrets.token_bytes(32)
    async with database.connect("baton_app") as connection:
        await connection.execute(
            "INSERT INTO baton.console_pending_sign_ins (id_hash, oidc_issuer, oidc_subject, auth_time, return_to, "
            "expires_at, broker_request) VALUES ($1, 'https://id.example.test', $2, now(), '/board', "
            "now() + interval '5 minutes', '{\"state\": \"s-1\"}'::jsonb)",
            pending_hash,
            f"subject-{org.slug}",
        )
    return Upgraded(database, org, provider_id, session_id, run_id, text_id, pending_hash)


@pytest.fixture(scope="module")
def upgraded(database_factory: Callable[..., BatonDatabase]) -> Upgraded:
    database = database_factory("baton_revision_0053", BEFORE)
    before = database.run(write_before(database))
    migrate(database, "0053")
    return before


# -- trust and notice kinds ---------------------------------------------------------------------------------------
async def test_every_trust_check_lists_the_kernels_trust_levels_and_is_valid(upgraded: Upgraded) -> None:
    async with upgraded.database.connect() as connection:
        rows = await connection.fetch(
            "SELECT r.relname, c.conname, c.convalidated, pg_get_constraintdef(c.oid) AS definition "
            "FROM pg_constraint c JOIN pg_class r ON r.oid = c.conrelid "
            "WHERE r.relnamespace = 'baton'::regnamespace AND c.contype = 'c' AND NOT r.relispartition "
            "AND pg_get_constraintdef(c.oid) LIKE '%cloud_reported%'"
        )
        partitions_left = await connection.fetchval(
            "SELECT count(*) FROM pg_constraint c "
            "WHERE c.conname = 'journal_entries_trust_check' AND NOT c.convalidated"
        )

    assert {(row["relname"], row["conname"]) for row in rows} == TRUST_CHECKS
    for row in rows:
        assert set(QUOTED.findall(row["definition"])) == {level.value for level in TrustLevel}, row["conname"]
        assert row["convalidated"], row["conname"]
    assert partitions_left == 0  # every monthly partition of the journal validated too


async def test_a_session_takes_a_notice_of_every_kind_the_domain_named_then(upgraded: Upgraded) -> None:
    org = upgraded.org
    async with upgraded.database.transaction("baton_app", org.id) as connection:
        for kind in NOTICE_KINDS:
            await connection.execute(
                "INSERT INTO baton.session_notices (org_id, id, session_id, kind, payload) "
                "VALUES ($1, gen_random_uuid(), $2, $3, '{}'::jsonb)",
                org.id,
                upgraded.session_id,
                kind,
            )
        stored = await connection.fetch(
            "SELECT kind FROM baton.session_notices WHERE org_id = $1 AND session_id = $2", org.id, upgraded.session_id
        )
    assert sorted(row["kind"] for row in stored) == sorted(NOTICE_KINDS)
    async with upgraded.database.transaction("baton_app", org.id, journaled=False) as connection:
        with pytest.raises(asyncpg.CheckViolationError):  # a kind the domain does not name is refused
            await connection.execute(
                "INSERT INTO baton.session_notices (org_id, id, session_id, kind, payload) "
                "VALUES ($1, gen_random_uuid(), $2, 'not_a_kind', '{}'::jsonb)",
                org.id,
                upgraded.session_id,
            )


# -- sign_in_notices_sent -----------------------------------------------------------------------------------------
MARK = (
    "INSERT INTO baton.sign_in_notices_sent (org_id, kind, member_id, provider_id, day) "
    "VALUES ($1, $2, $3, $4, $5) ON CONFLICT ON CONSTRAINT sign_in_notices_sent_pkey DO NOTHING RETURNING 1"
)


async def test_a_mark_is_added_once_never_changed_by_the_runtime_and_seen_only_by_its_organization(
    upgraded: Upgraded,
) -> None:
    org, day = upgraded.org, dt.date(2026, 12, 23)
    async with upgraded.database.transaction("baton_app", org.id) as connection:
        first = await connection.fetchval(MARK, org.id, "email_of_member", org.member_id, upgraded.provider_id, day)
        again = await connection.fetchval(MARK, org.id, "email_of_member", org.member_id, upgraded.provider_id, day)
        other_kind = await connection.fetchval(MARK, org.id, "groups_unread", org.member_id, upgraded.provider_id, day)
    async with upgraded.database.transaction("baton_app", org.id, journaled=False) as connection:
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await connection.execute("UPDATE baton.sign_in_notices_sent SET day = day + 1 WHERE org_id = $1", org.id)
    async with upgraded.database.transaction("baton_app") as connection:
        unscoped = await connection.fetchval("SELECT count(*) FROM baton.sign_in_notices_sent")
    async with upgraded.database.transaction("baton_readonly", org.id, journaled=False) as connection:
        kinds = await connection.fetch(
            "SELECT kind FROM baton.sign_in_notices_sent WHERE org_id = $1 ORDER BY kind", org.id
        )

    assert (first, again, other_kind) == (1, None, 1)
    assert unscoped == 0
    assert [row["kind"] for row in kinds] == ["email_of_member", "groups_unread"]


async def test_a_mark_names_one_of_the_two_notice_kinds_and_a_member_of_its_organization(
    upgraded: Upgraded,
) -> None:
    org, day = upgraded.org, dt.date(2026, 12, 23)
    async with upgraded.database.transaction("baton_app", org.id, journaled=False) as connection:
        with pytest.raises(asyncpg.CheckViolationError, match="sign_in_notices_sent_kind_check"):
            await connection.execute(MARK, org.id, "signature", org.member_id, upgraded.provider_id, day)
    async with upgraded.database.transaction("baton_app", org.id, journaled=False) as connection:
        with pytest.raises(asyncpg.ForeignKeyViolationError, match="sign_in_notices_sent_org_id_member_id_fkey"):
            await connection.execute(MARK, org.id, "email_of_member", uuid.uuid4(), upgraded.provider_id, day)


async def test_deleting_a_provider_deletes_its_marks(upgraded: Upgraded, make_organization: Any) -> None:
    database = upgraded.database
    org = await make_organization(database)
    provider_id = uuid.uuid4()
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.identity_providers (org_id, id, kind, name, issuer, client_id, secret_ciphertext, "
            "secret_nonce, secret_key_id, secret_last4, secret_set_at, groups_from, created_by_member_id) "
            "VALUES ($1, $2, 'oidc', 'Company sign-in', $3, 'baton', $4, $5, 'k1', 'wxyz', now(), 'none', $6)",
            org.id,
            provider_id,
            f"https://login.{org.slug}.test",
            secrets.token_bytes(40),
            secrets.token_bytes(12),
            org.member_id,
        )
        for day in (dt.date(2026, 12, 22), dt.date(2026, 12, 23)):
            await connection.fetchval(MARK, org.id, "groups_unread", org.member_id, provider_id, day)
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "DELETE FROM baton.identity_providers WHERE org_id = $1 AND id = $2", org.id, provider_id
        )
        left = await connection.fetchval("SELECT count(*) FROM baton.sign_in_notices_sent WHERE org_id = $1", org.id)
    assert left == 0


# -- console_pending_sign_ins ---------------------------------------------------------------------------------------
async def test_the_pending_sign_ins_lose_the_broker_request_and_keep_their_rows(upgraded: Upgraded) -> None:
    async with upgraded.database.connect("baton_app") as connection:
        row = await connection.fetchrow(
            "SELECT * FROM baton.console_pending_sign_ins WHERE id_hash = $1", upgraded.pending_hash
        )
    assert row is not None
    assert "broker_request" not in row
    assert (row["oidc_subject"], row["return_to"]) == (f"subject-{upgraded.org.slug}", "/board")


def test_a_later_upgrade_does_not_ask_for_the_validation_of_the_dropped_broker_request_check(
    upgraded: Upgraded,
) -> None:
    completed = migrate(upgraded.database, "head")
    assert "console_pending_sign_ins_broker_request_check" not in completed.stdout + completed.stderr


# -- a session born offline (D456) ----------------------------------------------------------------------------------
SESSION = (
    "INSERT INTO baton.sessions (org_id, id, member_id, agent_id, device_id, project_id, source_id, host_kind, "
    "liveness, trust, lease_end, outage_from) VALUES ($1, $2, $3, $4, $5, $6, $7, 'codex', 'heartbeat', 'replayed', "
    "now() + interval '1 hour', now() + $8::interval)"
)


async def test_a_session_a_replay_created_keeps_its_outage_start_and_its_history_does_too(
    upgraded: Upgraded,
) -> None:
    org, session_id = upgraded.org, uuid.uuid4()
    async with upgraded.database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            SESSION,
            org.id,
            session_id,
            org.member_id,
            org.agent_id,
            org.device_id,
            org.project_id,
            org.source_id,
            dt.timedelta(minutes=-9),
        )
        started = await connection.fetchrow(
            "SELECT started_at, outage_from FROM baton.sessions WHERE org_id = $1 AND id = $2", org.id, session_id
        )
    async with upgraded.database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE baton.sessions SET state = 'idle', version = version + 1 WHERE org_id = $1 AND id = $2",
            org.id,
            session_id,
        )
        kept = await connection.fetchval(
            "SELECT outage_from FROM baton.sessions_history WHERE org_id = $1 AND id = $2", org.id, session_id
        )

    assert started is not None
    assert started["started_at"] - started["outage_from"] == dt.timedelta(minutes=9)
    assert kept == started["outage_from"]


async def test_an_outage_never_starts_after_the_session_it_created(upgraded: Upgraded) -> None:
    org = upgraded.org
    async with upgraded.database.transaction("baton_app", org.id, journaled=False) as connection:
        with pytest.raises(asyncpg.CheckViolationError, match="sessions_outage_from_ck"):
            await connection.execute(
                SESSION,
                org.id,
                uuid.uuid4(),
                org.member_id,
                org.agent_id,
                org.device_id,
                org.project_id,
                org.source_id,
                dt.timedelta(minutes=1),
            )


# -- how a run ended ------------------------------------------------------------------------------------------------
async def test_a_run_ends_ended_with_who_ended_it_and_why_and_its_history_keeps_them(upgraded: Upgraded) -> None:
    org = upgraded.org
    async with upgraded.database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE baton.progress_runs SET state = 'ended', ended_at = now(), ended_by_member_id = $3, "
            "end_reason_text_id = $4, version = version + 1 WHERE org_id = $1 AND id = $2",
            org.id,
            upgraded.run_id,
            org.member_id,
            upgraded.text_id,
        )
    async with upgraded.database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE baton.progress_runs SET actual_active_minutes = 42.5, version = version + 1 "
            "WHERE org_id = $1 AND id = $2",
            org.id,
            upgraded.run_id,
        )
        ended = await connection.fetchrow(
            "SELECT state, ended_by_member_id, end_reason_text_id FROM baton.progress_runs_history "
            "WHERE org_id = $1 AND id = $2 AND state = 'ended'",
            org.id,
            upgraded.run_id,
        )

    assert ended is not None
    assert (ended["ended_by_member_id"], ended["end_reason_text_id"]) == (org.member_id, upgraded.text_id)


@pytest.mark.parametrize(
    ("change", "refused"),
    [
        pytest.param("state = 'ended'", "progress_runs_ended_at_ck", id="an ended run without an end time"),
        pytest.param("ended_by_member_id = $3", "progress_runs_ended_by_ck", id="who ended a running run"),
        pytest.param(
            "state = 'ended', ended_at = now(), ended_by_member_id = gen_random_uuid()",
            "progress_runs_ended_by_member_id_fk",
            id="a member of no organization ending it",
        ),
    ],
)
async def test_only_a_run_with_an_end_time_names_the_member_who_ended_it(
    upgraded: Upgraded, change: str, refused: str
) -> None:
    org, session_id, run_id = upgraded.org, uuid.uuid4(), uuid.uuid4()
    async with upgraded.database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            SESSION,
            org.id,
            session_id,
            org.member_id,
            org.agent_id,
            org.device_id,
            org.project_id,
            org.source_id,
            dt.timedelta(0),
        )
        await connection.execute(
            "INSERT INTO baton.progress_runs (org_id, id, session_id, owner_member_id, project_id, goal_text_id) "
            "VALUES ($1, $2, $3, $4, $5, $6)",
            org.id,
            run_id,
            session_id,
            org.member_id,
            org.project_id,
            upgraded.text_id,
        )
    async with upgraded.database.transaction("baton_app", org.id, journaled=False) as connection:
        arguments = (org.id, run_id, org.member_id) if "$3" in change else (org.id, run_id)
        with pytest.raises((asyncpg.CheckViolationError, asyncpg.ForeignKeyViolationError), match=refused):
            await connection.execute(
                f"UPDATE baton.progress_runs SET {change} WHERE org_id = $1 AND id = $2", *arguments
            )


# -- query plans -----------------------------------------------------------------------------------------------------
REPLAYED = 5_000
PLAN_DATA = r"""
DO $data$
BEGIN
  -- one session born offline: 3 live events, then a replay of 5,000 (the CLI's 500 per call, ten calls)
  INSERT INTO baton.client_events (org_id, session_id, client_seq, kind, received_at, replayed)
  SELECT md5('plans-org')::uuid, md5('plans-session')::uuid, g, 'tool.done', now() - (6000 - g) * interval '1 second',
         g > 3
    FROM generate_series(1, 3 + 5000) g;
  -- 4,000 other sessions of 50 organizations with a few live events each
  INSERT INTO baton.client_events (org_id, session_id, client_seq, kind)
  SELECT md5('org' || (s % 50))::uuid, md5('session' || s)::uuid, g, 'tool.done'
    FROM generate_series(1, 4000) s, generate_series(1, 5) g;
  -- 50 organizations' marks of the last three days: 2 kinds, 40 members, 2 providers
  INSERT INTO baton.sign_in_notices_sent (org_id, kind, member_id, provider_id, day)
  SELECT md5('org' || o)::uuid, k, md5('member' || m)::uuid, md5('provider' || o || ':' || p)::uuid, current_date - d
    FROM generate_series(1, 50) o, unnest(ARRAY['email_of_member', 'groups_unread']) k, generate_series(1, 40) m,
         generate_series(1, 2) p, generate_series(0, 2) d;
END
$data$;
"""


@pytest.fixture(scope="module")
def planned(upgraded: Upgraded) -> BatonDatabase:
    database = upgraded.database

    async def load() -> None:
        async with database.connect() as connection:
            async with connection.transaction():
                await connection.execute("SET LOCAL session_replication_role = replica")
                await connection.execute(PLAN_DATA)
            await connection.execute("ANALYZE baton.client_events, baton.sign_in_notices_sent")

    database.run(load())
    return database


@pytest.fixture
async def events_context(planned: BatonDatabase) -> AsyncIterator[ApplicationContext]:
    async with slice_of(planned, SqlClientEvents, pool_size=2) as started:
        yield started


async def explained(database: BatonDatabase, org: str, sql: str, arguments: tuple[Any, ...]) -> list[dict[str, Any]]:
    """The plan nodes of ``sql`` as run (``EXPLAIN ANALYZE``) by ``baton_app`` with the tenant policy's organization."""
    async with database.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL ROLE baton_app")
        await connection.execute(f"SELECT set_config('baton.org_id', {org}::text, true)")
        document = json.loads(str(await connection.fetchval(f"EXPLAIN (ANALYZE, FORMAT JSON) {sql}", *arguments)))
    return walk(document[0]["Plan"])


async def test_received_before_reads_one_live_event_past_a_long_replay(
    planned: BatonDatabase, events_context: ApplicationContext
) -> None:
    async with planned.connect() as connection:
        org = await connection.fetchval("SELECT md5('plans-org')::uuid")
        session = await connection.fetchval("SELECT md5('plans-session')::uuid")
        assert isinstance(org, uuid.UUID)
        assert isinstance(session, uuid.UUID)
        definition = await connection.fetchval(
            "SELECT pg_get_indexdef(x.indexrelid) FROM pg_index x "
            "WHERE x.indexrelid = 'baton.client_events_live_ix'::regclass AND x.indisvalid"
        )
        last_live = await connection.fetchval(
            "SELECT received_at FROM baton.client_events WHERE org_id = $1 AND session_id = $2 AND client_seq = 3",
            org,
            session,
        )
    with captured() as sent:
        received = await in_unit(
            TransactionSettings(org, None, "plans"),
            lambda: SqlClientEvents().received_before(org, session, 3 + REPLAYED + 1),
            read_only=True,
        )
    (statement,) = [(sql, arguments) for sql, arguments in sent if "client_events" in sql]
    nodes = await explained(planned, "md5('plans-org')::uuid", *statement)

    assert definition == (
        "CREATE INDEX client_events_live_ix ON baton.client_events USING btree (org_id, session_id, client_seq) "
        "WHERE (replayed IS FALSE)"
    )
    assert received == last_live
    assert [node.get("Index Name") for node in nodes if "Index Name" in node] == ["client_events_live_ix"]
    assert sum(int(node.get("Rows Removed by Filter", 0)) for node in nodes) == 0


@pytest.mark.parametrize(
    ("sql", "types"),
    [
        pytest.param(
            "DELETE FROM baton.sign_in_notices_sent WHERE org_id = $1::uuid AND day < $2::date",
            ("uuid", "date"),
            id="the hourly job forgets the days before yesterday",
        ),
        pytest.param(
            "DELETE FROM ONLY baton.sign_in_notices_sent WHERE org_id = $1::uuid AND provider_id = $2::uuid",
            ("uuid", "uuid"),
            id="a deleted provider's marks",
        ),
    ],
)
async def test_the_deletes_of_marks_read_one_organizations_marks_on_the_key(
    planned: BatonDatabase, sql: str, types: tuple[str, ...]
) -> None:
    async with planned.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL ROLE baton_app")
        await connection.execute("SET LOCAL plan_cache_mode = force_generic_plan")
        await connection.execute("SELECT set_config('baton.org_id', md5('org2')::uuid::text, true)")
        await connection.execute(f"PREPARE forget ({', '.join(types)}) AS {sql}")
        document = json.loads(str(await connection.fetchval("EXPLAIN (FORMAT JSON) EXECUTE forget (NULL, NULL)")))
    nodes = walk(document[0]["Plan"])
    assert [node["Node Type"] for node in nodes if node["Node Type"] == "Seq Scan"] == []
    assert "sign_in_notices_sent_pkey" in [node.get("Index Name") for node in nodes]


# -- the revision beside the running version --------------------------------------------------------------------------
async def revision_waits(database: BatonDatabase, deadline: float) -> None:
    """Until the revision's transaction is waiting, for a lock or between its attempts at the locks."""
    loop = asyncio.get_running_loop()
    async with database.connect() as observer:
        while loop.time() < deadline:
            if await observer.fetchval(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND usename = 'baton_owner' "
                "AND state = 'active' AND wait_event_type IN ('Lock', 'Timeout')"
            ):
                return
    raise AssertionError("revision 0053 never waited for the running version's transaction")


FIRST_WRITES = {
    # sessions comes first in the revision's lock order: it waits there holding nothing, with or without NOWAIT
    "a session's heartbeat": "UPDATE baton.sessions SET last_heartbeat_at = now() WHERE org_id = $1 AND id = $2",
    # projects comes after journal_entries: without NOWAIT the revision would wait there holding the notices and
    # the journal the transaction writes next, and one of them would end in a deadlock
    "its project's name": "UPDATE baton.projects SET name = name || ' (renamed)' WHERE org_id = $1 AND id = $2",
}


async def write_and_notice_while_the_revision_runs(
    database: BatonDatabase, first_write: str
) -> tuple[int | None, str, Any, int]:
    """A transaction of the running version writes a row (``first_write``: a session's heartbeat, or a row of a
    table the revision locks after the journal), the revision starts and waits, the transaction then leaves the
    session a notice and appends its journal entry, and commits. A revision that waited for one lock while it held
    another would deadlock with it."""
    before = await write_before(database)
    org = before.org
    loop = asyncio.get_running_loop()
    async with database.transaction("baton_app", org.id) as connection:
        target = before.session_id if "sessions" in FIRST_WRITES[first_write] else org.project_id
        await connection.execute(FIRST_WRITES[first_write], org.id, target)
        revision = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "alembic",
            "upgrade",
            "0053",
            cwd=SERVER_PACKAGE,
            env={**os.environ, "PYFLY_DATA_RELATIONAL_URL": database.url("baton_owner", driver="asyncpg")},
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        await revision_waits(database, loop.time() + 120)
        await connection.execute(
            "INSERT INTO baton.session_notices (org_id, id, session_id, kind, payload) "
            "VALUES ($1, gen_random_uuid(), $2, 'message', '{}'::jsonb)",
            org.id,
            before.session_id,
        )
    output, _ = await asyncio.wait_for(revision.communicate(), timeout=180)
    async with database.connect() as connection:
        version = await connection.fetchval("SELECT version_num FROM baton.alembic_version")
        notices = await connection.fetchval(
            "SELECT count(*) FROM baton.session_notices WHERE org_id = $1 AND session_id = $2",
            org.id,
            before.session_id,
        )
    return revision.returncode, output.decode(errors="replace")[-2000:], version, int(notices or 0)


@pytest.mark.parametrize("first_write", sorted(FIRST_WRITES))
def test_a_transaction_that_writes_a_row_a_notice_and_the_journal_while_the_revision_runs_still_commits(
    database_factory: Callable[..., BatonDatabase], first_write: str
) -> None:
    database = database_factory("baton_revision_0053_locks", BEFORE)

    returncode, output, version, notices = database.run(write_and_notice_while_the_revision_runs(database, first_write))

    assert returncode == 0, output
    assert (version, notices) == ("0053", 1)
