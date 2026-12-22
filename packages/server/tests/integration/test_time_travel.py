# The SQL names tables from the catalog or the test itself, never from input.
"""Time travel on PostgreSQL 17 (ADR 0036; data-model.md, "Journal positions and history tables"): journal positions
in commit order under the live lock, history tables kept by triggers, the refusals of a change without its position,
``as_of`` reads that two replicas answer alike, and erasure that reaches every version.

The examples are a research team's labels and members; the rules are the same for every tracked table.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import uuid
from collections.abc import AsyncIterator
from typing import Any

import asyncpg
import pytest
from pyfly.context import ApplicationContext
from sqlalchemy import text

from baton_protocol.problems import ProblemType
from baton_server.identity.adapters.persistence.models import MemberModel
from baton_server.journal.adapters.persistence import SqlPositions
from baton_server.journal.application.ports import PositionPort
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.positions import INSERT_ONLY, TRACKED, AsOfReader, AsOfRefused
from baton_server.shared.persistence.statements import unit_session
from baton_server.work.adapters.persistence.models import LabelModel
from packages.server.tests.integration.conftest import journal_unit
from packages.server.tests.integration.units import in_unit, slice_of


def settings(org: Any) -> TransactionSettings:
    return TransactionSettings(org.id, org.member_id, "time-travel")


async def write(baton: Any, org: Any, sql: str, *values: Any) -> int:
    """One command: ``sql`` and its journal entry, committed; the position it got."""
    async with baton.connect("baton_app") as connection, connection.transaction():
        await connection.execute("SELECT set_config('baton.org_id', $1, true)", str(org.id))
        await connection.execute(sql, *values)
        position = await journal_unit(connection, org.id)
    assert position is not None
    return position


async def label_versions(baton: Any, org: Any) -> tuple[uuid.UUID, list[int]]:
    """A label created, renamed twice and deleted, one command each: its id and the four positions."""
    label = uuid.uuid4()
    positions = [
        await write(
            baton, org, "INSERT INTO baton.labels (org_id, id, name) VALUES ($1, $2, 'sources')", org.id, label
        ),
        await write(baton, org, "UPDATE baton.labels SET name = 'primary sources' WHERE id = $1", label),
        await write(baton, org, "UPDATE baton.labels SET name = 'interviews' WHERE id = $1", label),
        await write(baton, org, "DELETE FROM baton.labels WHERE id = $1", label),
    ]
    return label, positions


async def project_chain(baton: Any, org: Any) -> uuid.UUID:
    """The project's journal chain (the organization's own chain holds the fixtures' entries)."""
    chain = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.journal_chains (org_id, id, kind, project_id) VALUES ($1, $2, 'project', $3)",
            org.id,
            chain,
            org.project_id,
        )
    return chain


async def append_entry(connection: asyncpg.Connection, org: Any, chain: uuid.UUID) -> None:
    """One entry at the head of ``chain``, in the connection's transaction."""
    head = await connection.fetchrow("SELECT seq, hash FROM baton.baton_journal_lock_head($1)", chain)
    assert head is not None
    seq = int(head["seq"]) + 1
    await connection.execute(
        "INSERT INTO baton.journal_entries (org_id, chain_id, seq, recorded_at, id, type, subject_type, subject_id, "
        "trust, payload, prev_hash, hash) VALUES ($1, $2, $3, now(), $4, 'label.created', 'label', $5, 'console', "
        "'{}', $6, sha256(convert_to($5, 'UTF8')))",
        org.id,
        chain,
        seq,
        uuid.uuid4(),
        f"{chain}:{seq}",
        head["hash"],
    )


@pytest.fixture
async def replica(baton: Any) -> AsyncIterator[ApplicationContext]:
    """A server replica: a started context with its own connection pool."""
    async with slice_of(baton, SqlPositions, pool_size=2) as context:
        yield context


async def on_replica(baton: Any, org: Any, label: uuid.UUID, moments: list[int | dt.datetime]) -> list[Any]:
    """The label as of each moment, read by a replica started for these reads and stopped after them."""
    async with slice_of(baton, SqlPositions, pool_size=2) as context:
        return [await read_label(context, org, label, moment) for moment in moments]


async def read_label(context: ApplicationContext, org: Any, label: uuid.UUID, as_of: int | dt.datetime) -> Any:
    positions = context.get_bean(PositionPort)

    async def read() -> tuple[int, str | None]:
        moment = await positions.resolve(org.id, as_of)
        async with unit_session() as session:
            row = await AsOfReader(session).one(
                LabelModel, moment, lambda t: (t.c.org_id == org.id) & (t.c.id == label)
            )
        return moment.position, (row.name if row is not None else None)

    return await in_unit(settings(org), read, snapshot=True)


# -- positions ------------------------------------------------------------------------------------------------------
async def test_positions_follow_commit_order_and_a_later_writer_waits_for_the_live_lock(
    baton: Any, organization: Any
) -> None:
    """The writer that started first but positions second waits for the first to commit, so a reader that sees a
    position sees every position below it. The two journal into different chains: only the live lock orders them."""
    chain = await project_chain(baton, organization)
    first = await asyncpg.connect(baton.url("baton_app"))
    second = await asyncpg.connect(baton.url("baton_app"))
    try:
        early = first.transaction()
        await early.start()
        await first.execute("SELECT set_config('baton.org_id', $1, true)", str(organization.id))
        await first.execute(
            "INSERT INTO baton.labels (org_id, id, name) VALUES ($1, $2, 'started first')",
            organization.id,
            uuid.uuid4(),
        )
        late = second.transaction()
        await late.start()
        await second.execute("SELECT set_config('baton.org_id', $1, true)", str(organization.id))
        await second.execute(
            "INSERT INTO baton.labels (org_id, id, name) VALUES ($1, $2, 'positioned first')",
            organization.id,
            uuid.uuid4(),
        )
        lower = await journal_unit(second, organization.id)  # holds the live lock until it commits
        await append_entry(first, organization, chain)
        waiting = asyncio.create_task(first.fetchval("SELECT baton.baton_commit_position()"))
        first_pid = first.get_server_pid()
        blocked = False
        async with baton.connect() as observer:
            for _ in range(200):
                blocked = await observer.fetchval(
                    "SELECT wait_event_type = 'Lock' AND wait_event = 'advisory' FROM pg_stat_activity WHERE pid = $1",
                    first_pid,
                )
                if blocked:
                    break
                await asyncio.sleep(0.01)
        assert blocked, "the second position was allocated while the first was not committed"
        assert not waiting.done()
        await late.commit()
        higher = await waiting
        await early.commit()
    finally:
        await first.close()
        await second.close()
    assert lower is not None
    assert higher is not None
    assert higher > lower
    async with baton.transaction("baton_app", organization.id) as connection:
        times = await connection.fetch(
            "SELECT position, committed_at FROM baton.journal_transactions WHERE position = ANY($1) ORDER BY position",
            [lower, higher],
        )
    assert [row["position"] for row in times] == [lower, higher]
    assert times[0]["committed_at"] <= times[1]["committed_at"]


async def test_a_position_is_allocated_once_per_transaction(baton: Any, organization: Any) -> None:
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO baton.labels (org_id, id, name) VALUES ($1, $2, 'field notes')", organization.id, uuid.uuid4()
        )
        position = await journal_unit(connection, organization.id)
        again = await connection.fetchval("SELECT baton.baton_commit_position()")
        rows = await connection.fetchval(
            "SELECT count(*) FROM baton.journal_transactions WHERE txn_id = baton.baton_txn()"
        )
    assert (again, rows) == (position, 1)


async def test_a_tracked_change_without_its_position_does_not_commit(baton: Any, organization: Any) -> None:
    with pytest.raises(asyncpg.PostgresError) as refused:
        async with baton.transaction("baton_app", organization.id, journaled=False) as connection:
            await connection.execute(
                "INSERT INTO baton.labels (org_id, id, name) VALUES ($1, $2, 'unjournaled')",
                organization.id,
                uuid.uuid4(),
            )
    assert getattr(refused.value, "sqlstate", None) == "BT004"
    async with baton.transaction("baton_app", organization.id) as connection:
        assert await connection.fetchval("SELECT count(*) FROM baton.labels WHERE name = 'unjournaled'") == 0


async def test_a_position_needs_the_transactions_journal_entry(baton: Any, organization: Any) -> None:
    async with baton.transaction("baton_app", organization.id, journaled=False) as connection:
        await connection.execute(
            "INSERT INTO baton.labels (org_id, id, name) VALUES ($1, $2, 'no entry')", organization.id, uuid.uuid4()
        )
        with pytest.raises(asyncpg.PostgresError) as refused:
            await connection.fetchval("SELECT baton.baton_commit_position()")
    assert getattr(refused.value, "sqlstate", None) == "BT003"


async def test_a_change_of_excluded_columns_only_needs_no_position_and_keeps_its_version(
    baton: Any, organization: Any
) -> None:
    """A heartbeat moves only a session's volatile columns: no journal entry, no position, no history row."""
    session = uuid.uuid4()
    await write(
        baton,
        organization,
        "INSERT INTO baton.sessions (org_id, id, member_id, agent_id, device_id, host_kind, liveness, trust, "
        "lease_end) VALUES ($1, $2, $3, $4, $5, 'mcp:claude-desktop', 'heartbeat', 'mcp_connector', "
        "now() + interval '5 minutes')",
        organization.id,
        session,
        organization.member_id,
        organization.agent_id,
        organization.device_id,
    )
    async with baton.transaction("baton_app", organization.id, journaled=False) as connection:
        before = await connection.fetchrow(
            "SELECT sys_from_txn, sys_from_at FROM baton.sessions WHERE id = $1", session
        )
        await connection.execute(
            "UPDATE baton.sessions SET last_heartbeat_at = now(), lease_end = now() + interval '10 minutes' "
            "WHERE id = $1",
            session,
        )
    async with baton.transaction("baton_app", organization.id) as connection:
        after = await connection.fetchrow("SELECT sys_from_txn, sys_from_at FROM baton.sessions WHERE id = $1", session)
        history = await connection.fetchval("SELECT count(*) FROM baton.sessions_history WHERE id = $1", session)
    assert (after["sys_from_txn"], after["sys_from_at"]) == (before["sys_from_txn"], before["sys_from_at"])
    assert history == 0


# -- history ----------------------------------------------------------------------------------------------------------
async def test_each_change_keeps_the_version_it_ended_and_one_transaction_makes_one_version(
    baton: Any, organization: Any
) -> None:
    label = uuid.uuid4()
    created = await write(
        baton,
        organization,
        "INSERT INTO baton.labels (org_id, id, name) VALUES ($1, $2, 'draft')",
        organization.id,
        label,
    )
    async with baton.transaction("baton_app", organization.id) as connection:  # two updates, one version ended
        await connection.execute("UPDATE baton.labels SET name = 'review' WHERE id = $1", label)
        await connection.execute("UPDATE baton.labels SET color = '#1a7f37' WHERE id = $1", label)
    async with baton.transaction("baton_app", organization.id) as connection:
        versions = await connection.fetch(
            "SELECT h.name, h.color, j.position AS began FROM baton.labels_history h "
            "JOIN baton.journal_transactions j ON j.org_id = h.org_id AND j.txn_id = h.sys_from_txn "
            "WHERE h.id = $1",
            label,
        )
        current = await connection.fetchrow("SELECT name, color FROM baton.labels WHERE id = $1", label)
    assert [(row["name"], row["color"], row["began"]) for row in versions] == [("draft", None, created)]
    assert (current["name"], current["color"]) == ("review", "#1a7f37")


async def test_a_row_changed_and_deleted_in_one_transaction_ends_only_the_version_others_saw(
    baton: Any, organization: Any
) -> None:
    label = uuid.uuid4()
    await write(
        baton,
        organization,
        "INSERT INTO baton.labels (org_id, id, name) VALUES ($1, $2, 'pilot')",
        organization.id,
        label,
    )
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute("UPDATE baton.labels SET name = 'pilot study' WHERE id = $1", label)
        await connection.execute("DELETE FROM baton.labels WHERE id = $1", label)
    async with baton.transaction("baton_app", organization.id) as connection:
        names = await connection.fetch("SELECT name FROM baton.labels_history WHERE id = $1", label)
    assert [row["name"] for row in names] == ["pilot"]  # 'pilot study' never committed for anyone to read


async def test_the_caller_cannot_write_the_version_stamps(baton: Any, organization: Any) -> None:
    label = uuid.uuid4()
    forged = uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO baton.labels (org_id, id, name, sys_from_txn, sys_from_at) "
            "VALUES ($1, $2, 'methods', $3, '2020-01-01')",
            organization.id,
            label,
            forged,
        )
        stamped = await connection.fetchrow(
            "SELECT sys_from_txn = baton.baton_txn() AS own, sys_from_at = now() AS now "
            "FROM baton.labels WHERE id = $1",
            label,
        )
    assert (stamped["own"], stamped["now"]) == (True, True)


async def test_the_runtime_role_only_reads_history(baton: Any, organization: Any) -> None:
    label, _ = await label_versions(baton, organization)
    for statement in (
        "UPDATE baton.labels_history SET name = 'rewritten' WHERE id = $1",
        "DELETE FROM baton.labels_history WHERE id = $1",
        "INSERT INTO baton.labels_history (org_id, id, name, created_at, sys_from_txn, sys_from_at, sys_to_txn, "
        "sys_to_at) SELECT org_id, id, 'forged', created_at, sys_from_txn, sys_from_at, sys_to_txn, sys_to_at "
        "FROM baton.labels_history WHERE id = $1",
    ):
        async with baton.transaction("baton_app", organization.id) as connection:
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await connection.execute(statement, label)


async def test_history_rows_are_isolated_per_organization(
    baton: Any, organization: Any, other_organization: Any
) -> None:
    label, _ = await label_versions(baton, organization)
    async with baton.transaction("baton_app", other_organization.id) as connection:
        assert await connection.fetchval("SELECT count(*) FROM baton.labels_history WHERE id = $1", label) == 0
    async with baton.transaction("baton_app", organization.id) as connection:
        assert await connection.fetchval("SELECT count(*) FROM baton.labels_history WHERE id = $1", label) == 3


async def test_every_tracked_table_keeps_a_history_with_its_columns(baton: Any) -> None:
    async with baton.connect() as connection:
        rows = await connection.fetch(
            "SELECT c.relname, a.attname, format_type(a.atttypid, a.atttypmod) AS type, a.attnum "
            "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped "
            "WHERE n.nspname = 'baton' AND c.relkind IN ('r', 'p') AND NOT c.relispartition "
            "ORDER BY c.relname, a.attnum"
        )
        triggers = await connection.fetch(
            "SELECT c.relname, t.tgname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
            "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'baton' AND NOT t.tgisinternal "
            "AND t.tgname LIKE '%\\_history\\_%'"
        )
    columns: dict[str, list[tuple[str, str]]] = {}
    for row in rows:
        columns.setdefault(row["relname"], []).append((row["attname"], row["type"]))
    histories = {name.removesuffix("_history") for name in columns if name.endswith("_history")}
    assert histories == TRACKED
    ended = [("sys_to_txn", "uuid"), ("sys_to_at", "timestamp with time zone")]
    for table in TRACKED:  # columns added later follow sys_to_at in the history table, in the table's order
        history = columns[f"{table}_history"]
        assert [column for column in history if column not in ended] == columns[table], table
        assert [column for column in history if column in ended] == ended, table
    found = {(row["relname"], row["tgname"]) for row in triggers}
    for table in TRACKED:
        for suffix in ("stamp", "copy", "copy_delete", "require_position", "require_position_update"):
            assert (table, f"{table}_history_{suffix}") in found, (table, suffix)
    for table in INSERT_ONLY:
        assert ("sys_from_txn", "uuid") in columns[table], table
        assert (table, f"{table}_history_stamp") in found
        assert (table, f"{table}_history_require_position") in found


# -- as_of reads ------------------------------------------------------------------------------------------------------
async def test_as_of_reads_answer_each_version_and_two_replicas_answer_alike(baton: Any, organization: Any) -> None:
    label, (created, renamed, again, deleted) = await label_versions(baton, organization)
    async with baton.transaction("baton_app", organization.id) as connection:
        times = [
            await connection.fetchval("SELECT committed_at FROM baton.journal_transactions WHERE position = $1", p)
            for p in (created, renamed, again, deleted)
        ]
    moments: list[int | dt.datetime] = [created, renamed, again, deleted, *times]
    first = await on_replica(baton, organization, label, moments)
    second = await on_replica(baton, organization, label, moments)
    expected = [
        (created, "sources"),
        (renamed, "primary sources"),
        (again, "interviews"),
        (deleted, None),
    ]
    assert first == [*expected, *expected]  # a position, and its commit time, answer the same version
    assert second == first


async def test_a_time_resolves_to_the_last_position_committed_at_or_before_it(
    baton: Any, organization: Any, replica: ApplicationContext
) -> None:
    label, (created, renamed, _, _) = await label_versions(baton, organization)
    async with baton.transaction("baton_app", organization.id) as connection:
        at = await connection.fetchval(
            "SELECT committed_at FROM baton.journal_transactions WHERE position = $1", renamed
        )
    assert await read_label(replica, organization, label, at) == (renamed, "primary sources")
    assert await read_label(replica, organization, label, at - dt.timedelta(microseconds=1)) == (created, "sources")


async def test_a_moment_past_the_head_or_before_the_first_position_is_refused(
    baton: Any, organization: Any, replica: ApplicationContext
) -> None:
    label, positions = await label_versions(baton, organization)
    async with baton.transaction("baton_app", organization.id) as connection:
        oldest = await connection.fetchval("SELECT min(position) FROM baton.journal_transactions")
    with pytest.raises(AsOfRefused) as future:
        await read_label(replica, organization, label, positions[-1] + 1_000_000)
    assert future.value.slug is ProblemType.AS_OF_IN_FUTURE
    with pytest.raises(AsOfRefused) as tomorrow:
        await read_label(replica, organization, label, dt.datetime.now(dt.UTC) + dt.timedelta(days=1))
    assert tomorrow.value.slug is ProblemType.AS_OF_IN_FUTURE
    with pytest.raises(AsOfRefused) as before:
        await read_label(replica, organization, label, oldest - 1)
    assert before.value.slug is ProblemType.AS_OF_BEFORE_RETENTION
    assert before.value.extensions["oldest_position"] == oldest


async def test_an_as_of_read_runs_in_a_read_only_snapshot(organization: Any, replica: ApplicationContext) -> None:
    positions = replica.get_bean(PositionPort)

    async def read() -> Any:
        return await positions.resolve(organization.id, 1)

    with pytest.raises(RuntimeError, match="REPEATABLE READ READ ONLY"):
        await in_unit(settings(organization), read, journal=False)


async def test_an_as_of_read_plans_the_rest_of_its_unit_without_jit(
    organization: Any, replica: ApplicationContext
) -> None:
    """The unit turns JIT off itself, whatever the role says: here a unit that turned it on, as a deployment whose
    role lacks ``jit = off`` would plan."""
    positions = replica.get_bean(PositionPort)

    async def setting() -> str:
        async with unit_session() as session:
            return (await session.execute(text("SELECT current_setting('jit')"))).scalar_one()

    async def read() -> tuple[str, str]:
        async with unit_session() as session:
            await session.execute(text("SET LOCAL jit = on"))
            head = (
                await session.execute(
                    text("SELECT max(position) FROM baton.journal_transactions WHERE org_id = :org"),
                    {"org": organization.id},
                )
            ).scalar_one()
        before = await setting()
        await positions.resolve(organization.id, int(head))
        return before, await setting()

    assert await in_unit(settings(organization), read, snapshot=True) == ("on", "off")


# -- erasure ----------------------------------------------------------------------------------------------------------
async def test_erasure_rewrites_every_version_of_the_member(
    baton: Any, organization: Any, replica: ApplicationContext
) -> None:
    member = uuid.uuid4()
    device = uuid.uuid4()
    named = await write(
        baton,
        organization,
        "INSERT INTO baton.members (org_id, id, kind, status, display_name, email) "
        "VALUES ($1, $2, 'person', 'active', 'Dana Researcher', 'dana@lab.test')",
        organization.id,
        member,
    )
    await write(
        baton,
        organization,
        "INSERT INTO baton.devices (org_id, id, member_id, kind, name, platform) "
        "VALUES ($1, $2, $3, 'local', 'dana-laptop', 'windows')",
        organization.id,
        device,
        member,
    )
    await write(baton, organization, "UPDATE baton.members SET display_name = 'Dana R.' WHERE id = $1", member)
    await write(baton, organization, "UPDATE baton.devices SET name = 'dana-workstation' WHERE id = $1", device)
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE baton.members SET display_name = 'former member 1', email = NULL, status = 'erased', "
            "erased_at = now(), pseudonym_no = 1 WHERE id = $1",
            member,
        )
        await connection.execute("UPDATE baton.devices SET name = 'former device 1' WHERE id = $1", device)
        rewritten = await connection.fetchval("SELECT baton.baton_erase_member_history($1)", member)
    async with baton.transaction("baton_app", organization.id) as connection:
        names = await connection.fetch(
            "SELECT DISTINCT display_name, email FROM baton.members_history WHERE id = $1", member
        )
        devices = await connection.fetch("SELECT DISTINCT name FROM baton.devices_history WHERE id = $1", device)
    assert rewritten == 4  # two older versions of the member, two of the device
    assert [(row["display_name"], row["email"]) for row in names] == [("former member 1", None)]
    assert [row["name"] for row in devices] == ["former device 1"]

    async def read() -> Any:
        moment = await replica.get_bean(PositionPort).resolve(organization.id, named)
        async with unit_session() as session:
            return await AsOfReader(session).one(
                MemberModel, moment, lambda t: (t.c.org_id == organization.id) & (t.c.id == member)
            )

    past = await in_unit(settings(organization), read, snapshot=True)
    assert past is not None
    assert (past.display_name, past.email) == ("former member 1", None)


async def test_erasure_of_history_needs_an_erased_member(baton: Any, organization: Any) -> None:
    async with baton.transaction("baton_app", organization.id) as connection:
        with pytest.raises(asyncpg.ObjectNotInPrerequisiteStateError):
            await connection.fetchval("SELECT baton.baton_erase_member_history($1)", organization.member_id)
