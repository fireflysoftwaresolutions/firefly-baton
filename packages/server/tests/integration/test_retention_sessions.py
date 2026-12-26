# ruff: noqa: S608
# The SQL names tables from the test itself, never from input.
"""Ended sessions follow the organization's journal retention (D548, D573; data-model.md, "Retention, partitions and
erasure"): the nightly ``SessionRetention`` removes the sessions that ended before the cutoff, with the rows that are
only theirs, and the records that stay let go of them.

- A session that ended before the cutoff goes, with its lane, activity, status block, log line and session token; the
  result, decision, handoff, comment and run step that named it, its lane or its activity stay and name none of
  them, and the results' history keeps the version that named it. The session leaves no history row of its own.
- A session that ended inside the retention stays, as does a live one, and one a run, a run step or a handoff (as
  its sender, receiving or accepting session) that changed inside the retention names (their journal entries still
  name the session), and one a claim holds, whatever the claim's age. A run unchanged since before the cutoff lets
  go of its session as the other records do: it keeps its owner and state, with no session (``Run.session`` may be
  null, D573), and its history keeps the version that named the session; so do a run step and a handoff last
  changed before the cutoff, and a run message the session sent.
- A session also stays while a claim names one of its activities or lanes (an activity claim another session holds,
  a parked claim that keeps its activity) or another session's activity names one of its lanes; the batch still
  removes the sessions nothing names, where it failed on ``claims_activity_id_fk`` before revision 0058.
- Each batch is journaled as ``retention.state_removed``; a legal hold removes nothing, one an admin sets while the
  batch reads the organization too.
- An organization whose batch is refused keeps its sessions; the others still run, and the run then ends failed.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest

from baton_server.execution.application.jobs import SessionRetention, SessionRetentionError
from baton_server.journal.adapters.persistence import JournalRepository
from baton_server.journal.application.api import Journal
from baton_server.shared.persistence.clock import PostgresDatabaseClock
from baton_server.shared.persistence.maintenance import EndedSessions
from packages.server.tests.integration.conftest import BatonDatabase, Organization
from packages.server.tests.integration.units import slice_of

PAST, INSIDE = "4 months", "2 months"
"""Ages of an ended session against the three months the organization keeps."""
SALT, COMMITMENT = b"s" * 16, b"c" * 32


@pytest.fixture
async def retention(baton: BatonDatabase) -> AsyncIterator[SessionRetention]:
    async with slice_of(baton, JournalRepository, pool_size=3):
        yield SessionRetention(EndedSessions(), Journal(JournalRepository(), PostgresDatabaseClock()))


@dataclasses.dataclass(frozen=True)
class Seeded:
    past: uuid.UUID
    run_named: uuid.UUID
    handed_off: uuid.UUID
    inside: uuid.UUID
    live: uuid.UUID
    lane: uuid.UUID
    activity: uuid.UUID
    result: uuid.UUID
    decision: uuid.UUID
    handoff: uuid.UUID
    comment: uuid.UUID
    step: uuid.UUID
    token: uuid.UUID


async def keep_three_months(baton: BatonDatabase, org: Organization, *, legal_hold: bool = False) -> None:
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE baton.organizations SET retention_months = 3, legal_hold = $2 WHERE id = $1", org.id, legal_hold
        )


async def seeded(baton: BatonDatabase, org: Organization) -> Seeded:
    """Five sessions and what names them, written as the server writes them, then dated by the superuser."""
    ids = Seeded(*(uuid.uuid4() for _ in dataclasses.fields(Seeded)))
    item, text, goal, run = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        for session in (ids.past, ids.run_named, ids.handed_off, ids.inside, ids.live):
            ended = session != ids.live
            await connection.execute(
                "INSERT INTO baton.sessions (org_id, id, member_id, agent_id, device_id, project_id, host_kind, "
                "liveness, trust, state, lease_end, ended_at, end_reason) VALUES ($1, $2, $3, $4, $5, $6, "
                "'claude-code', 'heartbeat', 'device_hook', $7, now() + interval '10 minutes', "
                "CASE WHEN $8::boolean THEN now() END, CASE WHEN $8::boolean THEN 'host_end' END)",
                org.id,
                session,
                org.member_id,
                org.agent_id,
                org.device_id,
                org.project_id,
                "ended" if ended else "active",
                ended,
            )
        for text_id, field in ((text, "note"), (goal, "goal")):
            await connection.execute(
                "INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment) "
                "VALUES ($1, $2, $3, $4, 'A note', $5, $6)",
                org.id,
                text_id,
                field,
                org.member_id,
                SALT,
                COMMITMENT,
            )
        await connection.execute(
            "INSERT INTO baton.work_items (org_id, id, human_id, type, project_id, title, state) "
            "VALUES ($1, $2, 'T-000000000001', 'task', $3, 'Interview the installers', 'ready')",
            org.id,
            item,
            org.project_id,
        )
        await connection.execute(
            "INSERT INTO baton.lanes (org_id, id, session_id, label) VALUES ($1, $2, $3, 'reviewer')",
            org.id,
            ids.lane,
            ids.past,
        )
        await connection.execute(
            "INSERT INTO baton.activities (org_id, id, session_id, lane_id, item_id, title) "
            "VALUES ($1, $2, $3, $4, $5, 'Read the interview notes')",
            org.id,
            ids.activity,
            ids.past,
            ids.lane,
            item,
        )
        await connection.execute(
            "INSERT INTO baton.status_blocks (org_id, id, session_id, project_id, text_id) VALUES ($1, $2, $3, $4, $5)",
            org.id,
            uuid.uuid4(),
            ids.past,
            org.project_id,
            text,
        )
        await connection.execute(
            "INSERT INTO baton.session_log_lines (org_id, id, project_id, session_id, outcome_text_id, at) "
            "VALUES ($1, $2, $3, $4, $5, now())",
            org.id,
            uuid.uuid4(),
            org.project_id,
            ids.past,
            text,
        )
        await connection.execute(
            "INSERT INTO baton.results (org_id, id, kind, natural_key, source, project_id, item_id, session_id, "
            "lane_id, activity_id, details) VALUES ($1, $2, 'report', $2::uuid::text, 'reported', $3, $4, $5, $6, $7, "
            "'{}'::jsonb)",
            org.id,
            ids.result,
            org.project_id,
            item,
            ids.past,
            ids.lane,
            ids.activity,
        )
        await connection.execute(
            "INSERT INTO baton.decisions (org_id, id, project_id, question_text_id, options, recommended, mode, "
            "asked_by_session_id, asked_by_lane_id) VALUES ($1, $2, $3, $4, "
            '\'[{"letter": "A", "text": "Go"}, {"letter": "B", "text": "Wait"}]\'::jsonb, \'A\', \'auto\', '
            "$5, $6)",
            org.id,
            ids.decision,
            org.project_id,
            text,
            ids.past,
            ids.lane,
        )
        for handoff, sender in ((ids.handoff, ids.past), (uuid.uuid4(), ids.handed_off)):
            await connection.execute(
                "INSERT INTO baton.handoffs (org_id, id, project_id, sender_kind, sender_session_id, "
                "sender_member_id, receiver_kind, receiver_member_id, context, expires_at) VALUES ($1, $2, $3, "
                "'session', $4, $5, 'next_session', $5, '{}'::jsonb, now() + interval '16 hours')",
                org.id,
                handoff,
                org.project_id,
                sender,
                org.member_id,
            )
        await connection.execute(
            "INSERT INTO baton.comments (org_id, id, item_id, author_member_id, session_id, text_id) "
            "VALUES ($1, $2, $3, $4, $5, $6)",
            org.id,
            ids.comment,
            item,
            org.member_id,
            ids.past,
            text,
        )
        await connection.execute(
            "INSERT INTO baton.progress_runs (org_id, id, session_id, owner_member_id, project_id, goal_text_id) "
            "VALUES ($1, $2, $3, $4, $5, $6)",
            org.id,
            run,
            ids.run_named,
            org.member_id,
            org.project_id,
            goal,
        )
        await connection.execute(
            "INSERT INTO baton.run_steps (org_id, id, run_id, number, name, state, session_id, evidence) "
            "VALUES ($1, $2, $3, 1, 'Read the notes', 'done', $4, '{\"glyph\": \"\u2713\"}'::jsonb)",
            org.id,
            ids.step,
            run,
            ids.past,
        )
        await connection.execute(
            "INSERT INTO baton.tokens (org_id, id, kind, token_hash, subject_member_id, actor_agent_id, device_id, "
            "session_id, scopes, family_id, expires_at) VALUES ($1, $2, 'session', sha256(uuid_send($2::uuid)), "
            "$3, $4, $5, $6, ARRAY['read'], $2, now() + interval '1 hour')",
            org.id,
            ids.token,
            org.member_id,
            org.agent_id,
            org.device_id,
            ids.past,
        )
    async with baton.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL session_replication_role = replica")
        for session, age in ((ids.past, PAST), (ids.run_named, PAST), (ids.handed_off, PAST), (ids.inside, INSIDE)):
            await connection.execute(
                f"UPDATE baton.sessions SET ended_at = now() - interval '{age}', "
                f"started_at = now() - interval '{age}' - interval '2 hours', sys_from_at = now() - interval '{age}' "
                "WHERE org_id = $1 AND id = $2",
                org.id,
                session,
            )
        # the handoff and the step that name the session that goes last changed before the cutoff
        for table, row in (("handoffs", ids.handoff), ("run_steps", ids.step)):
            await connection.execute(
                f"UPDATE baton.{table} SET sys_from_at = now() - interval '{PAST}' WHERE org_id = $1 AND id = $2",
                org.id,
                row,
            )
    return ids


async def present(baton: BatonDatabase, table: str, row: uuid.UUID) -> bool:
    async with baton.connect() as connection:
        return bool(await connection.fetchval(f"SELECT count(*) FROM baton.{table} WHERE id = $1", row))


async def test_a_session_past_retention_goes_and_the_records_that_named_it_let_go_of_it(
    baton: BatonDatabase, retention: SessionRetention, organization: Organization
) -> None:
    await keep_three_months(baton, organization)
    ids = await seeded(baton, organization)

    removed = await retention.remove_past_retention()

    assert removed == 1
    async with baton.connect() as connection:
        gone = {
            table: await connection.fetchval(f"SELECT count(*) FROM baton.{table} WHERE session_id = $1", ids.past)
            for table in ("lanes", "activities", "status_blocks", "session_log_lines")
        }
        named = {
            "result": await connection.fetchrow(
                "SELECT session_id, lane_id, activity_id FROM baton.results WHERE id = $1", ids.result
            ),
            "decision": await connection.fetchrow(
                "SELECT asked_by_session_id, asked_by_lane_id FROM baton.decisions WHERE id = $1", ids.decision
            ),
            "handoff": await connection.fetchrow(
                "SELECT sender_session_id FROM baton.handoffs WHERE id = $1", ids.handoff
            ),
            "comment": await connection.fetchrow("SELECT session_id FROM baton.comments WHERE id = $1", ids.comment),
            "step": await connection.fetchrow("SELECT session_id FROM baton.run_steps WHERE id = $1", ids.step),
        }
        result_history = await connection.fetchval(
            "SELECT count(*) FROM baton.results_history WHERE id = $1 AND session_id = $2", ids.result, ids.past
        )
        session_history = await connection.fetchval(
            "SELECT count(*) FROM baton.sessions_history WHERE id = $1 AND sys_to_at > now() - interval '1 hour'",
            ids.past,
        )
        entry = await connection.fetchrow(
            "SELECT payload, trust FROM baton.journal_entries WHERE org_id = $1 AND type = 'retention.state_removed'",
            organization.id,
        )

    assert not await present(baton, "sessions", ids.past)
    assert not await present(baton, "tokens", ids.token)  # a session token names its session: it goes with it
    assert gone == dict.fromkeys(gone, 0)
    assert {name: list(row.values()) if row else None for name, row in named.items()} == {
        "result": [None, None, None],
        "decision": [None, None],
        "handoff": [None],
        "comment": [None],
        "step": [None],
    }
    assert (result_history, session_history) == (1, 0)
    assert entry is not None
    payload = json.loads(entry["payload"])
    assert (payload["table"], payload["rows"], entry["trust"]) == ("sessions", 1, "system")
    for kept in (ids.run_named, ids.handed_off, ids.inside, ids.live):
        assert await present(baton, "sessions", kept), kept


async def test_a_run_unchanged_since_the_cutoff_lets_go_of_its_session_and_keeps_its_owner_and_state(
    baton: BatonDatabase, retention: SessionRetention, organization: Organization
) -> None:
    await keep_three_months(baton, organization)
    ids = await seeded(baton, organization)
    async with baton.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL session_replication_role = replica")
        run = await connection.fetchval(
            "UPDATE baton.progress_runs SET state = 'done', ended_at = now() - interval '4 months', "
            f"sys_from_at = now() - interval '{PAST}' WHERE org_id = $1 AND session_id = $2 RETURNING id",
            organization.id,
            ids.run_named,
        )

    removed = await retention.remove_past_retention()

    async with baton.connect() as connection:
        after = await connection.fetchrow(
            "SELECT session_id, owner_member_id, state, version FROM baton.progress_runs WHERE id = $1", run
        )
    async with baton.transaction("baton_app", organization.id) as connection:  # a later change of the run
        await connection.execute(
            "UPDATE baton.progress_runs SET version = 2 WHERE org_id = $1 AND id = $2", organization.id, run
        )
    async with baton.connect() as connection:
        history = await connection.fetch(
            "SELECT session_id FROM baton.progress_runs_history WHERE id = $1 ORDER BY sys_from_at", run
        )
    assert removed == 2  # the session nothing names, and the one only the unchanged run named
    assert not await present(baton, "sessions", ids.run_named)
    assert after is not None
    assert dict(after) == {"session_id": None, "owner_member_id": organization.member_id, "state": "done", "version": 1}
    assert [row["session_id"] for row in history] == [ids.run_named, None]
    for kept in (ids.handed_off, ids.inside, ids.live):
        assert await present(baton, "sessions", kept), kept


@dataclasses.dataclass(frozen=True)
class Parts:
    """Sessions that ended before the cutoff and are kept by what still names one of their lanes or activities."""

    activity_claimed: uuid.UUID  # an activity claim another session holds names its activity
    activity_parked: uuid.UUID  # a parked claim keeps its activity (parked claims keep their resource)
    lane_claimed: uuid.UUID  # a claim another session holds names its lane
    lane_worked: uuid.UUID  # another session's activity names its lane
    claims: tuple[uuid.UUID, ...]
    activity: uuid.UUID  # the other session's activity in lane_worked's lane


async def kept_by_their_parts(baton: BatonDatabase, org: Organization, live: uuid.UUID) -> Parts:
    sessions = [uuid.uuid4() for _ in range(4)]
    lanes = [uuid.uuid4() for _ in sessions]
    activities = [uuid.uuid4() for _ in sessions]
    claims = tuple(uuid.uuid4() for _ in range(3))
    item, handoff, worked = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.work_items (org_id, id, human_id, type, project_id, title, state) "
            "VALUES ($1, $2, 'T-000000000002', 'task', $3, 'Survey the installers', 'ready')",
            org.id,
            item,
            org.project_id,
        )
        for session, lane, activity in zip(sessions, lanes, activities, strict=True):
            await connection.execute(
                "INSERT INTO baton.sessions (org_id, id, member_id, agent_id, device_id, project_id, host_kind, "
                "liveness, trust, state, lease_end, ended_at, end_reason) VALUES ($1, $2, $3, $4, $5, $6, "
                "'claude-code', 'heartbeat', 'device_hook', 'ended', now(), now(), 'host_end')",
                org.id,
                session,
                org.member_id,
                org.agent_id,
                org.device_id,
                org.project_id,
            )
            await connection.execute(
                "INSERT INTO baton.lanes (org_id, id, session_id, label) VALUES ($1, $2, $3, 'reviewer')",
                org.id,
                lane,
                session,
            )
            await connection.execute(
                "INSERT INTO baton.activities (org_id, id, session_id, lane_id, item_id, title) "
                "VALUES ($1, $2, $3, $4, $5, 'Read the survey')",
                org.id,
                activity,
                session,
                lane,
                item,
            )
        await connection.execute(
            "INSERT INTO baton.activities (org_id, id, session_id, lane_id, item_id, title) "
            "VALUES ($1, $2, $3, $4, $5, 'Go on with the survey')",
            org.id,
            worked,
            live,
            lanes[3],
            item,
        )
        await connection.execute(
            "INSERT INTO baton.handoffs (org_id, id, project_id, sender_kind, sender_session_id, sender_member_id, "
            "receiver_kind, receiver_member_id, context, expires_at) VALUES ($1, $2, $3, 'session', $4, $5, "
            "'next_session', $5, '{}'::jsonb, now() + interval '16 hours')",
            org.id,
            handoff,
            org.project_id,
            live,
            org.member_id,
        )
        claim = (
            "INSERT INTO baton.claims (org_id, id, kind, scope, scope_key, project_id, lease_class, holder_session_id, "
            "holder_lane_id, holder_member_id, mode, state, activity_id, named_key, created_via, fencing_token, "
            "granted_at, hold_until, lease_end, parked_from_handoff_id) VALUES ($1, $2, $3, $4, "
            "hashtextextended('baton:claim-scope:' || $1::uuid::text || ':' || $4, 0), $5, $6, $7, $8, $9, "
            "'exclusive', 'granted', $10, $11, 'mcp', nextval('baton.fencing_token_seq'), now(), "
            "CASE WHEN $6 = 'parked' THEN NULL ELSE now() + interval '8 hours' END, "
            "CASE WHEN $6 = 'parked' THEN now() + interval '8 hours' END, $12)"
        )
        rows = (
            # kind, scope, lease class, holder session, holder lane, activity, named key, parked from
            ("activity", f"activity:{activities[0]}", "session", live, None, activities[0], None, None),
            ("activity", f"activity:{activities[1]}", "parked", None, None, activities[1], None, handoff),
            ("named", "named:lock:survey", "session", live, lanes[2], None, "lock:survey", None),
        )
        for claim_id, (kind, scope, lease_class, holder, lane, activity, named_key, parked_from) in zip(
            claims, rows, strict=True
        ):
            await connection.execute(
                claim,
                org.id,
                claim_id,
                kind,
                scope,
                org.project_id,
                lease_class,
                holder,
                lane,
                org.member_id,
                activity,
                named_key,
                parked_from,
            )
    async with baton.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL session_replication_role = replica")
        await connection.execute(
            f"UPDATE baton.sessions SET ended_at = now() - interval '{PAST}', "
            f"started_at = now() - interval '{PAST}' - interval '2 hours', sys_from_at = now() - interval '{PAST}' "
            "WHERE org_id = $1 AND id = ANY ($2)",
            org.id,
            sessions,
        )
    return Parts(*sessions, claims=claims, activity=worked)


async def test_a_session_stays_while_a_claim_or_another_sessions_activity_names_its_lane_or_activity(
    baton: BatonDatabase, retention: SessionRetention, organization: Organization
) -> None:
    await keep_three_months(baton, organization)
    ids = await seeded(baton, organization)
    parts = await kept_by_their_parts(baton, organization, ids.live)

    removed = await retention.remove_past_retention()

    assert removed == 1  # the session nothing else names goes; the batch does not fail on what the others own
    assert not await present(baton, "sessions", ids.past)
    for kept in (parts.activity_claimed, parts.activity_parked, parts.lane_claimed, parts.lane_worked):
        assert await present(baton, "sessions", kept), kept
    async with baton.connect() as connection:
        named = await connection.fetch(
            "SELECT c.id, a.session_id AS activity_of, l.session_id AS lane_of FROM baton.claims c "
            "LEFT JOIN baton.activities a ON a.org_id = c.org_id AND a.id = c.activity_id "
            "LEFT JOIN baton.lanes l ON l.org_id = c.org_id AND l.id = c.holder_lane_id "
            "WHERE c.org_id = $1 AND c.id = ANY ($2)",
            organization.id,
            list(parts.claims),
        )
        worked_in = await connection.fetchval(
            "SELECT l.session_id FROM baton.activities a "
            "JOIN baton.lanes l ON l.org_id = a.org_id AND l.id = a.lane_id WHERE a.org_id = $1 AND a.id = $2",
            organization.id,
            parts.activity,
        )
    assert {row["id"]: (row["activity_of"], row["lane_of"]) for row in named} == dict(
        zip(
            parts.claims,
            [(parts.activity_claimed, None), (parts.activity_parked, None), (None, parts.lane_claimed)],
            strict=True,
        )
    )
    assert worked_in == parts.lane_worked


async def test_a_legal_hold_keeps_every_ended_session_of_its_organization_only(
    baton: BatonDatabase, retention: SessionRetention, organization: Organization, other_organization: Organization
) -> None:
    await keep_three_months(baton, organization, legal_hold=True)
    await keep_three_months(baton, other_organization)
    held, other = await seeded(baton, organization), await seeded(baton, other_organization)

    assert await retention.remove_past_retention() == 1
    assert await present(baton, "sessions", held.past)
    assert not await present(baton, "sessions", other.past)


REFERENCES = """
SELECT c.conrelid::regclass::text AS tab, c.conname,
       ARRAY(SELECT a.attname::text FROM unnest(c.conkey) WITH ORDINALITY k (attnum, n)
               JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.attnum ORDER BY k.n) AS cols,
       EXISTS (SELECT 1 FROM pg_index i
                WHERE i.indrelid = c.conrelid AND i.indisvalid
                  AND (i.indpred IS NULL OR pg_get_expr(i.indpred, i.indrelid) LIKE '%IS NOT NULL%')
                  AND (i.indkey::int2[])[0:cardinality(c.conkey) - 1] @> c.conkey
                  AND c.conkey @> (i.indkey::int2[])[0:cardinality(c.conkey) - 1]) AS indexed
  FROM pg_constraint c
 WHERE c.contype = 'f'
   AND c.confrelid = ANY (ARRAY['baton.sessions', 'baton.lanes', 'baton.activities', 'baton.tokens']::regclass[])
   AND c.conrelid::regclass::text NOT LIKE '%history%'
 ORDER BY 1, 2
"""
"""Each foreign key to a row the batch deletes, and whether an index leads with its columns (whole, or partial on the
columns being set): the check of each delete reads it, and without it reads the whole table."""


async def test_every_reference_to_what_the_batch_deletes_has_an_index_its_check_reads(baton: BatonDatabase) -> None:
    async with baton.connect() as connection:
        references = await connection.fetch(REFERENCES)

    assert len(references) > 30
    assert [(row["tab"], row["cols"]) for row in references if not row["indexed"]] == []


async def a_batch_waits(baton: BatonDatabase, removing: asyncio.Future[Any]) -> None:
    """Until the batch waits for a lock, or has ended."""
    deadline = asyncio.get_running_loop().time() + 60
    async with baton.connect() as observer:
        while not removing.done() and asyncio.get_running_loop().time() < deadline:
            if await observer.fetchval(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND usename = 'baton_app' "
                "AND wait_event_type = 'Lock'"
            ):
                return


async def test_a_legal_hold_an_admin_sets_while_the_batch_reads_the_organization_keeps_the_sessions(
    baton: BatonDatabase, retention: SessionRetention, organization: Organization
) -> None:
    await keep_three_months(baton, organization)
    ids = await seeded(baton, organization)
    async with baton.transaction("baton_app", organization.id) as admin:
        await admin.execute("UPDATE baton.organizations SET legal_hold = true WHERE id = $1", organization.id)
        removing = asyncio.ensure_future(retention.remove_past_retention())
        await a_batch_waits(baton, removing)

    assert await asyncio.wait_for(removing, timeout=60) == 0
    assert await present(baton, "sessions", ids.past)


SESSION = (
    "INSERT INTO baton.sessions (org_id, id, member_id, agent_id, device_id, project_id, host_kind, liveness, trust, "
    "state, lease_end, ended_at, end_reason) VALUES ($1, $2, $3, $4, $5, $6, 'claude-code', 'heartbeat', "
    "'device_hook', $7, now() + interval '10 minutes', CASE WHEN $7 = 'ended' THEN now() END, "
    "CASE WHEN $7 = 'ended' THEN 'host_end' END)"
)
NAMING: dict[str, tuple[str, str]] = {
    # what names the session: (table, statement with $1 org, $2 row, $3 session, then the run of a step, or the
    # member and the project of a handoff)
    "run step": (
        "run_steps",
        "INSERT INTO baton.run_steps (org_id, id, run_id, number, name, state, session_id, evidence) "
        "VALUES ($1, $2, $4, (SELECT count(*) + 1 FROM baton.run_steps WHERE org_id = $1 AND run_id = $4), "
        "'Read the notes', 'done', $3, '{\"glyph\": \"✓\"}'::jsonb)",
    ),
    "handoff receiver": (
        "handoffs",
        "INSERT INTO baton.handoffs (org_id, id, project_id, sender_kind, sender_member_id, receiver_kind, "
        "receiver_session_id, receiver_member_id, context, expires_at) VALUES ($1, $2, $5, 'member', $4, 'session', "
        "$3, $4, '{}'::jsonb, now() + interval '16 hours')",
    ),
    "handoff accepting session": (
        "handoffs",
        "INSERT INTO baton.handoffs (org_id, id, project_id, sender_kind, sender_member_id, receiver_kind, "
        "receiver_member_id, state, decided_at, decided_by_member_id, accepting_session_id, context, expires_at) "
        "VALUES ($1, $2, $5, 'member', $4, 'next_session', $4, 'accepted', now(), $4, $3, '{}'::jsonb, "
        "now() + interval '16 hours')",
    ),
}


async def named_sessions(baton: BatonDatabase, org: Organization, what: str) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    """Two sessions that ended before the cutoff, each named by a ``what``: one that changed inside the retention,
    the other last changed before the cutoff; and that second record's id. The run of the run steps lives in a live
    session of its own, so the run keeps neither."""
    table, insert = NAMING[what]
    inside, before, record, other = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    live, run, goal = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        for session, state in ((inside, "ended"), (before, "ended"), (live, "active")):
            await connection.execute(
                SESSION, org.id, session, org.member_id, org.agent_id, org.device_id, org.project_id, state
            )
        await connection.execute(
            "INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment) "
            "VALUES ($1, $2, 'goal', $3, 'Survey the installers', $4, $5)",
            org.id,
            goal,
            org.member_id,
            SALT,
            COMMITMENT,
        )
        await connection.execute(
            "INSERT INTO baton.progress_runs (org_id, id, session_id, owner_member_id, project_id, goal_text_id) "
            "VALUES ($1, $2, $3, $4, $5, $6)",
            org.id,
            run,
            live,
            org.member_id,
            org.project_id,
            goal,
        )
        for row, session in ((other, inside), (record, before)):
            rest = (run,) if table == "run_steps" else (org.member_id, org.project_id)
            await connection.execute(insert, org.id, row, session, *rest)
    async with baton.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL session_replication_role = replica")
        await connection.execute(
            f"UPDATE baton.sessions SET ended_at = now() - interval '{PAST}', "
            f"started_at = now() - interval '{PAST}' - interval '2 hours', sys_from_at = now() - interval '{PAST}' "
            "WHERE org_id = $1 AND id = ANY ($2)",
            org.id,
            [inside, before],
        )
        await connection.execute(
            f"UPDATE baton.{table} SET sys_from_at = now() - interval '{PAST}' WHERE org_id = $1 AND id = $2",
            org.id,
            record,
        )
    return inside, before, record


@pytest.mark.parametrize("what", sorted(NAMING))
async def test_a_session_stays_while_a_record_that_changed_inside_the_retention_names_it(
    baton: BatonDatabase, retention: SessionRetention, organization: Organization, what: str
) -> None:
    """A run step, and a handoff as its receiving or its accepting session, that changed inside the retention keep the
    ended session they name: their journal entries still name it, and state verification compares them. The same
    record last changed before the cutoff lets go of its session, which goes."""
    await keep_three_months(baton, organization)
    inside, before, record = await named_sessions(baton, organization, what)
    table, _ = NAMING[what]
    column = {"run step": "session_id", "handoff receiver": "receiver_session_id"}.get(what, "accepting_session_id")

    removed = await retention.remove_past_retention()

    assert removed == 1
    assert await present(baton, "sessions", inside)
    assert not await present(baton, "sessions", before)
    async with baton.connect() as connection:
        released = await connection.fetchval(f"SELECT {column} FROM baton.{table} WHERE id = $1", record)
    assert released is None


async def test_a_session_stays_while_a_claim_it_holds_remains_whatever_its_age(
    baton: BatonDatabase, retention: SessionRetention, organization: Organization
) -> None:
    """A claim's holder session stays as long as the claim does: the 30-day cleanup of ended claims removes the claim
    first, whenever it last changed. The batch still removes the session nothing names."""
    await keep_three_months(baton, organization)
    held, unnamed, claim = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        for session in (held, unnamed):
            await connection.execute(
                SESSION,
                organization.id,
                session,
                organization.member_id,
                organization.agent_id,
                organization.device_id,
                organization.project_id,
                "ended",
            )
        await connection.execute(
            "INSERT INTO baton.claims (org_id, id, kind, scope, scope_key, project_id, lease_class, holder_session_id, "
            "holder_member_id, mode, state, named_key, created_via, fencing_token, granted_at, hold_until, ended_at) "
            "VALUES ($1, $2, 'named', 'named:lock:survey', "
            "hashtextextended('baton:claim-scope:' || $1::uuid::text || ':named:lock:survey', 0), $3, 'session', $4, "
            "$5, 'exclusive', 'released', 'lock:survey', 'mcp', nextval('baton.fencing_token_seq'), now(), now(), "
            "now())",
            organization.id,
            claim,
            organization.project_id,
            held,
            organization.member_id,
        )
    async with baton.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL session_replication_role = replica")
        await connection.execute(
            f"UPDATE baton.sessions SET ended_at = now() - interval '{PAST}', "
            f"started_at = now() - interval '{PAST}' - interval '2 hours', sys_from_at = now() - interval '{PAST}' "
            "WHERE org_id = $1 AND id = ANY ($2)",
            organization.id,
            [held, unnamed],
        )
        await connection.execute(
            f"UPDATE baton.claims SET sys_from_at = now() - interval '{PAST}', ended_at = now() - interval '{PAST}' "
            "WHERE org_id = $1 AND id = $2",
            organization.id,
            claim,
        )

    removed = await retention.remove_past_retention()

    assert removed == 1
    assert await present(baton, "sessions", held)
    assert not await present(baton, "sessions", unnamed)


async def test_a_run_message_from_a_session_past_the_retention_lets_go_of_it(
    baton: BatonDatabase, retention: SessionRetention, organization: Organization
) -> None:
    """A run's messages keep no session: the one an ended session sent names none once the session goes, and keeps its
    run, sender and text."""
    await keep_three_months(baton, organization)
    ids = await seeded(baton, organization)
    message = uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        run = await connection.fetchval(
            "SELECT id FROM baton.progress_runs WHERE org_id = $1 AND session_id = $2", organization.id, ids.run_named
        )
        text_id = await connection.fetchval(
            "SELECT goal_text_id FROM baton.progress_runs WHERE org_id = $1 AND id = $2", organization.id, run
        )
        await connection.execute(
            "INSERT INTO baton.run_messages (org_id, id, run_id, kind, from_session_id, from_member_id, text_id) "
            "VALUES ($1, $2, $3, 'notice', $4, $5, $6)",
            organization.id,
            message,
            run,
            ids.past,
            organization.member_id,
            text_id,
        )

    await retention.remove_past_retention()

    assert not await present(baton, "sessions", ids.past)
    async with baton.connect() as connection:
        after = await connection.fetchrow(
            "SELECT run_id, from_session_id, from_member_id, text_id FROM baton.run_messages WHERE id = $1", message
        )
    assert after is not None
    assert dict(after) == {
        "run_id": run,
        "from_session_id": None,
        "from_member_id": organization.member_id,
        "text_id": text_id,
    }


async def test_retention_refused_in_one_organization_removes_the_others_sessions_and_then_ends_failed(
    baton: BatonDatabase,
    retention: SessionRetention,
    organization: Organization,
    other_organization: Organization,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An organization whose batch the database refuses keeps its sessions for the next night; the organizations after
    it in the night's order still lose their ended sessions, and the run then ends failed, naming only the
    organizations it could not clean, so a night where every organization fails never reads as a success."""
    refused, other = sorted([organization, other_organization], key=lambda org: org.id)
    await keep_three_months(baton, other)
    ids = await seeded(baton, other)
    batch = EndedSessions.remove_past_retention

    async def refusing(sessions: EndedSessions, org_id: uuid.UUID, limit: int) -> tuple[int, Any]:
        if org_id == refused.id:
            raise PermissionError("permission denied for function baton_sessions_apply_retention")
        return await batch(sessions, org_id, limit)

    monkeypatch.setattr(EndedSessions, "remove_past_retention", refusing)

    with pytest.raises(SessionRetentionError, match=r"session retention failed for 1 of \d+ organizations") as ended:
        await retention.remove_past_retention()

    assert ended.value.failed == (refused.id,)
    assert str(other.id) not in str(ended.value)
    assert ended.value.removed >= 1  # the other organization's session past the retention
    assert not await present(baton, "sessions", ids.past)
    assert await present(baton, "sessions", ids.inside)
