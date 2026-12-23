# ruff: noqa: S608
# The SQL names tables and roles from the catalog or the test itself, never from input.
"""The security-definer functions of data-model.md: lookups before the organization is known, search, retention and
partition maintenance. Each refusal of the design review is a test here.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import uuid
from typing import Any

import asyncpg
import pytest

from baton_server.shared.persistence.positions import TRACKED

ZERO = bytes(32)


def digest(*parts: object) -> bytes:
    return hashlib.sha256("|".join(str(part) for part in parts).encode()).digest()


async def test_a_token_resolves_before_the_organization_is_known(baton: Any, organization: Any) -> None:
    token_hash = digest("secret-token", organization.id)
    token = uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO baton.tokens (org_id, id, kind, token_hash, subject_member_id, device_id, scopes, family_id, "
            "expires_at) VALUES ($1, $2, 'device', $3, $4, $5, ARRAY['claims:write'], $2, now() + interval '1 day')",
            organization.id,
            token,
            token_hash,
            organization.member_id,
            organization.device_id,
        )
    async with baton.connect("baton_app") as connection:
        resolved = await connection.fetch(
            "SELECT org_id, token_id, kind FROM baton.baton_resolve_token($1)", token_hash
        )
        assert [tuple(row) for row in resolved] == [(organization.id, token, "device")]
        assert await connection.fetchval("SELECT count(*) FROM baton.tokens") == 0
        assert await connection.fetch("SELECT * FROM baton.baton_resolve_token($1)", b"short") == []


async def test_a_console_session_and_a_slug_resolve_without_the_setting(baton: Any, organization: Any) -> None:
    session_hash = digest("cookie", organization.id)
    console = uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        baton_session = uuid.uuid4()
        await connection.execute(
            "INSERT INTO baton.sessions (org_id, id, member_id, agent_id, host_kind, liveness, trust, lease_end) "
            "VALUES ($1, $2, $3, $4, 'direct', 'calls', 'console', now() + interval '10 minutes')",
            organization.id,
            baton_session,
            organization.member_id,
            organization.agent_id,
        )
        await connection.execute(
            "INSERT INTO baton.console_sessions (org_id, id, session_hash, csrf_hash, member_id, baton_session_id, "
            "expires_at, idle_expires_at, auth_time) VALUES ($1, $2, $3, $4, $5, $6, now() + interval '12 hours', "
            "now() + interval '8 hours', now())",
            organization.id,
            console,
            session_hash,
            digest("csrf"),
            organization.member_id,
            baton_session,
        )
    async with baton.connect("baton_app") as connection:
        row = await connection.fetchrow(
            "SELECT org_id, console_session_id, member_id FROM baton.baton_resolve_console_session($1)", session_hash
        )
        assert tuple(row) == (organization.id, console, organization.member_id)
        assert (
            await connection.fetchval("SELECT baton.baton_organization_by_slug($1)", organization.slug)
            == organization.id
        )
        assert organization.id in [row[0] for row in await connection.fetch("SELECT baton.baton_organizations()")]


async def test_due_organizations_lists_only_organizations_with_something_due(
    baton: Any, organization: Any, other_organization: Any
) -> None:
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO baton.sessions (org_id, id, member_id, agent_id, device_id, host_kind, liveness, trust, "
            "lease_end) VALUES ($1, $2, $3, $4, $5, 'claude-code', 'heartbeat', 'device_hook', now() - interval '1 s')",
            organization.id,
            uuid.uuid4(),
            organization.member_id,
            organization.agent_id,
            organization.device_id,
        )
    async with baton.connect("baton_app") as connection:
        due = {row[0] for row in await connection.fetch("SELECT baton.baton_due_organizations()")}
    assert organization.id in due
    assert other_organization.id not in due


async def test_the_lookups_answer_nothing_to_a_direct_query(baton: Any, organization: Any) -> None:
    async with baton.connect("baton_app") as connection:
        assert await connection.fetchval("SELECT count(*) FROM baton.organizations") == 0
        assert await connection.fetchval("SELECT count(*) FROM baton.console_sessions") == 0


async def put_under_legal_hold(baton: Any, org_id: uuid.UUID) -> None:
    async with baton.transaction("baton_app", org_id) as connection:
        await connection.execute("UPDATE baton.organizations SET legal_hold = true WHERE id = $1", org_id)


async def chain_with_entries(baton: Any, org_id: uuid.UUID, count: int) -> tuple[uuid.UUID, list[bytes]]:
    chain = uuid.uuid4()
    hashes: list[bytes] = []
    async with baton.transaction("baton_app", org_id) as connection:
        await connection.execute(
            "INSERT INTO baton.journal_chains (org_id, id, kind, project_id) VALUES ($1, $2, 'project', "
            "(SELECT id FROM baton.projects WHERE org_id = $1 ORDER BY key LIMIT 1))",
            org_id,
            chain,
        )
        previous = ZERO
        for seq in range(1, count + 1):
            entry_hash = digest(chain, seq)
            await connection.execute(
                "INSERT INTO baton.journal_entries (org_id, chain_id, seq, recorded_at, id, type, subject_type, "
                "subject_id, trust, payload, prev_hash, hash) VALUES ($1, $2, $3, now(), $4, 'test.appended', "
                "'organization', 'x', 'system', '{}', $5, $6)",
                org_id,
                chain,
                seq,
                uuid.uuid4(),
                previous,
                entry_hash,
            )
            hashes.append(entry_hash)
            previous = entry_hash
    return chain, hashes


async def retention_checkpoint(
    baton: Any, org_id: uuid.UUID, chain: uuid.UUID, last_seq: int, last_hash: bytes
) -> uuid.UUID:
    checkpoint = uuid.uuid4()
    async with baton.transaction("baton_app", org_id) as connection:
        await connection.execute(
            "INSERT INTO baton.journal_checkpoints (org_id, id, chain_id, reason, first_seq, last_seq, last_hash, "
            "first_prev_hash, body, digest) VALUES ($1, $2, $3, 'retention', 1, $4, $5, $6, '{}', $7)",
            org_id,
            checkpoint,
            chain,
            last_seq,
            last_hash,
            ZERO,
            digest("checkpoint", checkpoint),
        )
    return checkpoint


async def test_retention_refuses_an_organization_under_legal_hold(baton: Any, organization: Any) -> None:
    chain, hashes = await chain_with_entries(baton, organization.id, 1)
    checkpoint = await retention_checkpoint(baton, organization.id, chain, 1, hashes[0])
    await put_under_legal_hold(baton, organization.id)
    async with baton.transaction("baton_app", organization.id) as connection:
        with pytest.raises(asyncpg.ObjectInUseError, match="legal hold"):
            await connection.fetchval(
                "SELECT baton.baton_journal_apply_retention($1, $2, 1, $3)", organization.id, chain, checkpoint
            )


@pytest.fixture
async def temporary_tables_for_the_runtime_role(baton: Any) -> Any:
    """TEMPORARY granted on purpose, to prove the definer functions do not depend on it being revoked."""
    async with baton.connect() as connection:
        await connection.execute(f'GRANT TEMPORARY ON DATABASE "{baton.name}" TO baton_app')
    yield
    async with baton.connect() as connection:
        await connection.execute(f'REVOKE TEMPORARY ON DATABASE "{baton.name}" FROM baton_app')


async def test_a_temporary_table_cannot_shadow_what_retention_reads(
    baton: Any, organization: Any, temporary_tables_for_the_runtime_role: Any
) -> None:
    chain, hashes = await chain_with_entries(baton, organization.id, 1)
    checkpoint = await retention_checkpoint(baton, organization.id, chain, 1, hashes[0])
    await put_under_legal_hold(baton, organization.id)
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "CREATE TEMPORARY TABLE organizations (id uuid, legal_hold boolean, retention_months int) ON COMMIT DROP"
        )
        await connection.execute("INSERT INTO pg_temp.organizations VALUES ($1, false, 3)", organization.id)
        await connection.execute("GRANT SELECT ON pg_temp.organizations TO baton_owner")
        with pytest.raises(asyncpg.ObjectInUseError, match="legal hold"):
            await connection.fetchval(
                "SELECT baton.baton_journal_apply_retention($1, $2, 1, $3)", organization.id, chain, checkpoint
            )


async def test_retention_refuses_another_organization_than_the_one_set(
    baton: Any, organization: Any, other_organization: Any
) -> None:
    chain, hashes = await chain_with_entries(baton, organization.id, 1)
    checkpoint = await retention_checkpoint(baton, organization.id, chain, 1, hashes[0])
    async with baton.transaction("baton_app", other_organization.id) as connection:
        with pytest.raises(asyncpg.InsufficientPrivilegeError, match=r"baton\.org_id must be"):
            await connection.fetchval(
                "SELECT baton.baton_journal_apply_retention($1, $2, 1, $3)", organization.id, chain, checkpoint
            )


@pytest.mark.parametrize(
    ("through_seq", "checkpoint_seq", "error", "message"),
    [
        pytest.param(
            2, 2, asyncpg.ObjectNotInPrerequisiteStateError, "not all past the retention cutoff", id="too new"
        ),
        pytest.param(
            3,
            2,
            asyncpg.ObjectNotInPrerequisiteStateError,
            "no retention checkpoint",
            id="checkpoint short of the prefix",
        ),
        pytest.param(9, 9, asyncpg.InvalidParameterValueError, "does not end a prefix", id="past the head"),
    ],
)
async def test_retention_refuses_what_it_cannot_prove(
    baton: Any, organization: Any, through_seq: int, checkpoint_seq: int, error: type[Exception], message: str
) -> None:
    chain, hashes = await chain_with_entries(baton, organization.id, 3)
    last_hash = hashes[checkpoint_seq - 1] if checkpoint_seq <= len(hashes) else ZERO
    checkpoint = await retention_checkpoint(baton, organization.id, chain, checkpoint_seq, last_hash)
    async with baton.transaction("baton_app", organization.id) as connection:
        with pytest.raises(error, match=message):
            await connection.fetchval(
                "SELECT baton.baton_journal_apply_retention($1, $2, $3, $4)",
                organization.id,
                chain,
                through_seq,
                checkpoint,
            )


async def attach_past_partitions(baton: Any, month: dt.date) -> None:
    """Partitions for a past month, made the way baton_journal_ensure_partitions makes them (it only looks ahead)."""
    upper = (month.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
    async with baton.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL ROLE baton_owner")
        for parent in ("journal_entries", "journal_paths"):
            part = f"{parent}_y{month:%Y}m{month:%m}"
            await connection.execute(
                f"CREATE TABLE baton.{part} (LIKE baton.{parent} INCLUDING DEFAULTS INCLUDING CONSTRAINTS)"
            )
            await connection.execute(
                f"ALTER TABLE baton.{parent} ATTACH PARTITION baton.{part} FOR VALUES FROM ('{month}') TO ('{upper}')"
            )
            await connection.execute(f"REVOKE ALL ON baton.{part} FROM PUBLIC, baton_app, baton_readonly")
            await connection.execute(f"ALTER TABLE baton.{part} ENABLE ROW LEVEL SECURITY")
            await connection.execute(f"ALTER TABLE baton.{part} FORCE ROW LEVEL SECURITY")
            await connection.execute(
                f"CREATE TRIGGER {part}_no_truncate BEFORE TRUNCATE ON baton.{part} "
                "FOR EACH STATEMENT EXECUTE FUNCTION baton.baton_reject_truncate()"
            )
            await connection.execute(
                f"CREATE POLICY tenant_isolation ON baton.{part} "
                "USING (org_id = nullif(current_setting('baton.org_id', "
                "true), '')::uuid) WITH CHECK (org_id = nullif(current_setting('baton.org_id', true), '')::uuid)"
            )


async def old_chain(baton: Any, org_id: uuid.UUID, recorded_at: dt.datetime, old: int) -> tuple[uuid.UUID, list[bytes]]:
    """A chain whose first ``old`` entries were recorded at ``recorded_at``, then one entry now (a bulk load: the
    superuser turns the triggers off for its own session, as a restore does)."""
    chain = uuid.uuid4()
    hashes: list[bytes] = []
    async with baton.transaction("baton_app", org_id) as connection:
        await connection.execute(
            "INSERT INTO baton.journal_chains (org_id, id, kind, project_id) VALUES ($1, $2, 'project', "
            "(SELECT id FROM baton.projects WHERE org_id = $1 ORDER BY key LIMIT 1))",
            org_id,
            chain,
        )
    async with baton.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL session_replication_role = replica")
        previous = ZERO
        for seq in range(1, old + 2):
            entry_hash = digest(chain, seq)
            when = recorded_at if seq <= old else await connection.fetchval("SELECT now()")
            await connection.execute(
                "INSERT INTO baton.journal_entries (org_id, chain_id, seq, recorded_at, id, type, subject_type, "
                "subject_id, trust, payload, prev_hash, hash) VALUES ($1, $2, $3, $4, $5, 'test.appended', "
                "'organization', 'x', 'system', '{}', $6, $7)",
                org_id,
                chain,
                seq,
                when,
                uuid.uuid4(),
                previous,
                entry_hash,
            )
            await connection.execute(
                "INSERT INTO baton.journal_paths (org_id, recorded_at, chain_id, seq, source_id, path, path_key, role) "
                "VALUES ($1, $2, $3, $4, $5, 'a.txt', 'a.txt', 'edited')",
                org_id,
                when,
                chain,
                seq,
                uuid.uuid4(),
            )
            hashes.append(entry_hash)
            previous = entry_hash
        await connection.execute(
            "UPDATE baton.journal_heads SET seq = $3, hash = $4 WHERE org_id = $1 AND chain_id = $2",
            org_id,
            chain,
            old + 1,
            previous,
        )
    return chain, hashes


async def test_retention_removes_an_old_prefix_and_moves_the_retained_start(baton: Any, organization: Any) -> None:
    month = (dt.datetime.now(dt.UTC).date().replace(day=1) - dt.timedelta(days=15 * 31)).replace(day=1)
    await attach_past_partitions(baton, month)
    recorded = dt.datetime(month.year, month.month, 10, tzinfo=dt.UTC)
    chain, hashes = await old_chain(baton, organization.id, recorded, old=3)
    checkpoint = await retention_checkpoint(baton, organization.id, chain, 3, hashes[2])
    async with baton.transaction("baton_app", organization.id) as connection:
        removed = await connection.fetchval(
            "SELECT baton.baton_journal_apply_retention($1, $2, 3, $3)", organization.id, chain, checkpoint
        )
        head = await connection.fetchrow(
            "SELECT seq, first_retained_seq, retained_prev_hash, current_setting('baton.journal_maintenance', true) "
            "AS flag FROM baton.journal_heads WHERE org_id = $1 AND chain_id = $2",
            organization.id,
            chain,
        )
        left = await connection.fetch(
            "SELECT seq FROM baton.journal_entries WHERE org_id = $1 AND chain_id = $2 ORDER BY seq",
            organization.id,
            chain,
        )
        paths = await connection.fetchval(
            "SELECT count(*) FROM baton.journal_paths WHERE org_id = $1 AND chain_id = $2", organization.id, chain
        )
    assert removed == 3
    assert (head["seq"], head["first_retained_seq"], head["retained_prev_hash"], head["flag"]) == (
        4,
        4,
        hashes[2],
        "off",
    )
    assert [row["seq"] for row in left] == [4]
    assert paths == 1
    async with baton.connect("baton_app") as connection:
        dropped = await connection.fetchval("SELECT baton.baton_journal_drop_empty_partitions()")
    async with baton.connect() as connection:
        remaining = await connection.fetchval(
            "SELECT count(*) FROM pg_class WHERE relname IN ($1, $2)",
            f"journal_entries_y{month:%Y}m{month:%m}",
            f"journal_paths_y{month:%Y}m{month:%m}",
        )
    assert dropped >= 2
    assert remaining == 0


async def test_an_old_partition_that_still_holds_rows_is_kept_and_stays_forced(baton: Any, organization: Any) -> None:
    month = (dt.datetime.now(dt.UTC).date().replace(day=1) - dt.timedelta(days=17 * 31)).replace(day=1)
    await attach_past_partitions(baton, month)
    await old_chain(baton, organization.id, dt.datetime(month.year, month.month, 3, tzinfo=dt.UTC), old=1)
    async with baton.connect("baton_app") as connection:
        await connection.fetchval("SELECT baton.baton_journal_drop_empty_partitions()")
    async with baton.connect() as connection:
        kept = await connection.fetch(
            "SELECT relname, relforcerowsecurity FROM pg_class WHERE relname IN ($1, $2) ORDER BY relname",
            f"journal_entries_y{month:%Y}m{month:%m}",
            f"journal_paths_y{month:%Y}m{month:%m}",
        )
        rows = await connection.fetchval(
            f"SELECT count(*) FROM baton.journal_entries_y{month:%Y}m{month:%m} WHERE org_id = $1", organization.id
        )
    assert [(row["relname"], row["relforcerowsecurity"]) for row in kept] == [
        (f"journal_entries_y{month:%Y}m{month:%m}", True),
        (f"journal_paths_y{month:%Y}m{month:%m}", True),
    ]
    assert rows == 1


FURTHEST_MONTH_AHEAD = (
    "SELECT max(substring(c.relname FROM '_y([0-9]{4})m')::int * 12 + substring(c.relname FROM 'm([0-9]{2})$')::int) "
    "- (extract(year FROM now())::int * 12 + extract(month FROM now())::int) "
    "FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid WHERE i.inhparent = 'baton.journal_entries'::regclass"
)
"""How many months ahead of this one the journal's furthest partition is: 3 after the migrations, more once partition
maintenance ran with a longer reach (the shared database keeps what earlier tests made)."""


async def test_partitions_are_created_ahead_once(baton: Any) -> None:
    async with baton.connect("baton_app") as connection:
        furthest = await connection.fetchval(FURTHEST_MONTH_AHEAD)
        # the two months after the furthest one made so far, whatever ran before in this database
        ahead = furthest + 2
        first = await connection.fetchval("SELECT baton.baton_journal_ensure_partitions($1)", ahead)
        again = await connection.fetchval("SELECT baton.baton_journal_ensure_partitions($1)", ahead)
        parents = await connection.fetchval(
            "SELECT count(*) FROM pg_class c WHERE c.relnamespace = 'baton'::regnamespace AND c.relkind = 'p' "
            "AND NOT c.relispartition "
            "AND (c.relname IN ('journal_entries', 'journal_paths') OR c.relname LIKE '%\\_history')"
        )
        reach = await connection.fetchval(FURTHEST_MONTH_AHEAD)
    # those two months, for the journal's entries and paths and every history table
    assert furthest >= 3  # the migrations made months 0 to 3
    assert parents == 2 + len(TRACKED)
    assert (first, again, reach) == (2 * parents, 0, ahead)


async def search_documents(baton: Any, org: Any, *titles: str) -> None:
    async with baton.transaction("baton_app", org.id) as connection:
        for title in titles:
            await connection.execute(
                "INSERT INTO baton.search_documents (org_id, kind, record_id, project_id, title, body) "
                "VALUES ($1, 'item', $2, $3, $4, 'body of ' || $4)",
                org.id,
                uuid.uuid4(),
                org.project_id,
                title,
            )


async def test_search_finds_the_organizations_own_documents_only(
    baton: Any, organization: Any, other_organization: Any
) -> None:
    await search_documents(baton, organization, "Refund refactor", "Café menu")
    await search_documents(baton, other_organization, "Refund refactor elsewhere")
    query = "SELECT title FROM baton.baton_search_documents($1, $2, ARRAY['item'], 20) ORDER BY title"
    async with baton.transaction("baton_app", organization.id) as connection:
        found = [row["title"] for row in await connection.fetch(query, "refund", [organization.project_id])]
        accent = [row["title"] for row in await connection.fetch(query, "cafe", [organization.project_id])]
        invisible = await connection.fetch(query, "refund", [uuid.uuid4()])
        titles = await connection.fetch(
            "SELECT title FROM baton.baton_search_titles('fund', $1, ARRAY['item'], 20)", [organization.project_id]
        )
    assert found == ["Refund refactor"]
    assert accent == ["Café menu"]
    assert invisible == []
    assert [row["title"] for row in titles] == ["Refund refactor"]
    async with baton.connect("baton_app") as connection:
        assert await connection.fetch(query, "refund", [organization.project_id]) == []


async def test_search_uses_its_gin_index_only_through_the_search_role(baton: Any, organization: Any) -> None:
    await search_documents(baton, organization, "Indexed words")
    # The word alone: under the tenant policy @@ is not leakproof, so it is only ever a filter after the policy.
    plan_query = (
        "EXPLAIN (FORMAT TEXT) SELECT record_id FROM baton.search_documents d "
        "WHERE d.tsv @@ websearch_to_tsquery('simple', 'indexed')"
    )
    async with baton.connect() as connection:
        plans = {}
        for role in ("baton_search", "baton_app"):
            async with connection.transaction():
                await connection.execute(f"SET LOCAL ROLE {role}")
                await connection.execute("SET LOCAL enable_seqscan = off")
                await connection.execute("SELECT set_config('baton.org_id', $1, true)", str(organization.id))
                plans[role] = "\n".join(row[0] for row in await connection.fetch(plan_query))
    assert "search_documents_tsv_gin" in plans["baton_search"]
    assert "search_documents_tsv_gin" not in plans["baton_app"]


async def test_path_substring_search_runs_through_its_function(baton: Any, organization: Any) -> None:
    chain = uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO baton.journal_chains (org_id, id, kind, project_id) VALUES ($1, $2, 'project', "
            "(SELECT id FROM baton.projects WHERE org_id = $1 ORDER BY key LIMIT 1))",
            organization.id,
            chain,
        )
        entry_hash = digest(chain, 1)
        await connection.execute(
            "INSERT INTO baton.journal_entries (org_id, chain_id, seq, recorded_at, id, type, subject_type, "
            "subject_id, "
            "trust, payload, prev_hash, hash) VALUES ($1, $2, 1, now(), $3, 'edit.done', 'path', 'x', 'device_hook', "
            "'{}', $4, $5)",
            organization.id,
            chain,
            uuid.uuid4(),
            ZERO,
            entry_hash,
        )
        for path in ("src/api/users.py", "src/api/orders.py", "docs/100%_done.md"):
            await connection.execute(
                "INSERT INTO baton.journal_paths (org_id, recorded_at, chain_id, seq, source_id, path, path_key, role) "
                "VALUES ($1, now(), $2, 1, $3, $4, $4, 'edited')",
                organization.id,
                chain,
                organization.source_id,
                path,
            )
        query = (
            "SELECT path FROM baton.baton_journal_paths_containing($1, $2, now() - interval '1 day', 50) ORDER BY path"
        )
        users = [row["path"] for row in await connection.fetch(query, organization.source_id, "users")]
        percent = [row["path"] for row in await connection.fetch(query, organization.source_id, "0%_")]
        short = await connection.fetch(query, organization.source_id, "us")
    assert users == ["src/api/users.py"]
    assert percent == ["docs/100%_done.md"]  # % and _ are matched literally
    assert short == []
