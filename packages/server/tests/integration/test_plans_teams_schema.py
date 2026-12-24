"""Rules revisions 0028 to 0035 give the schema, whatever code writes the rows: each organization's retention of its
history rows and journal positions, the backfill mode only the migration job can use, the memberships a pending
sign-in may choose from, the short life of pending sign-ins, and the trace relations of findings.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import uuid
from collections.abc import AsyncIterator
from typing import Any

import asyncpg
import pytest
from sqlalchemy import text

from baton_server.shared.persistence import maintenance
from baton_server.shared.persistence.maintenance import HistoryRetentionError, MaintenanceJobs
from packages.server.tests.integration.units import slice_of


def sha(value: str) -> bytes:
    return hashlib.sha256(value.encode()).digest()


@pytest.fixture
async def jobs(baton: Any, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MaintenanceJobs]:
    monkeypatch.setattr(MaintenanceJobs, "BATCH_SIZE", 2)  # batches of two rows, so the job loops
    async with slice_of(baton, MaintenanceJobs, pool_size=3) as context:
        yield context.get_bean(MaintenanceJobs)


@pytest.fixture
async def old_month(baton: Any) -> dt.date:
    """A partition of member_capabilities_history five months back, as the daily job had created it then."""
    async with baton.connect() as connection:
        month = await connection.fetchval("SELECT (date_trunc('month', now()) - interval '5 months')::date")
        name = f"member_capabilities_history_y{month:%Y}m{month:%m}"
        await connection.execute("SET ROLE baton_owner")  # the owner creates partitions (the definer function)
        await connection.execute(
            f"CREATE TABLE IF NOT EXISTS baton.{name} PARTITION OF baton.member_capabilities_history "
            f"FOR VALUES FROM ('{month}') TO ('{(month + dt.timedelta(days=32)).replace(day=1)}')"
        )
    return month


async def ended_versions(baton: Any, org: Any, *, ago: dt.timedelta, count: int) -> None:
    """Ended versions of an organization's capabilities, written as the history trigger writes them, and their
    transactions' positions, ``ago`` before now."""
    async with baton.connect() as connection:
        await connection.execute(
            "INSERT INTO baton.member_capabilities_history (org_id, member_id, capability, sys_from_txn, sys_from_at, "
            "sys_to_txn, sys_to_at) SELECT $1, $2, 'cap_' || g, gen_random_uuid(), now() - interval '1 year', "
            "gen_random_uuid(), now() - $4::interval FROM generate_series(1, $3) g",
            org.id,
            org.member_id,
            count,
            ago,
        )
        await connection.execute(
            "INSERT INTO baton.journal_transactions (org_id, position, txn_id, committed_at) "
            "SELECT $1, nextval('baton.journal_position_seq'), gen_random_uuid(), now() - $3::interval "
            "FROM generate_series(1, $2) g",
            org.id,
            count,
            ago,
        )


async def kept(baton: Any, org: Any) -> tuple[int, int]:
    async with baton.connect() as connection:
        history = await connection.fetchval(
            "SELECT count(*) FROM baton.member_capabilities_history WHERE org_id = $1", org.id
        )
        positions = await connection.fetchval(
            "SELECT count(*) FROM baton.journal_transactions "
            "WHERE org_id = $1 AND committed_at < now() - interval '3 months'",
            org.id,
        )
    return int(history), int(positions)


async def set_organization(baton: Any, org: Any, **values: Any) -> None:
    async with baton.transaction("baton_app", org.id) as connection:
        for column, value in values.items():
            await connection.execute(
                f"UPDATE baton.organizations SET {column} = $2 WHERE id = $1",  # noqa: S608
                org.id,
                value,
            )


async def test_each_organization_keeps_its_history_for_its_own_retention_and_all_of_it_under_a_legal_hold(
    baton: Any, jobs: MaintenanceJobs, old_month: dt.date, make_organization: Any
) -> None:
    short, long, held = [await make_organization(baton) for _ in range(3)]
    await set_organization(baton, short, retention_months=3)
    await set_organization(baton, long, retention_months=13)
    await set_organization(baton, held, retention_months=3, legal_hold=True)
    async with baton.connect() as connection:  # a moment inside the old partition's month
        five_months = await connection.fetchval(
            "SELECT now() - (date_trunc('month', now()) - interval '5 months' + interval '1 day')"
        )
    for org in (short, long, held):
        await ended_versions(baton, org, ago=five_months, count=3)
    await ended_versions(baton, short, ago=dt.timedelta(hours=1), count=1)  # inside the retention
    before = {org.id: await kept(baton, org) for org in (short, long, held)}

    removed = await jobs.remove_expired_history()

    assert removed >= 6  # the short retention's three versions and three positions, in batches of two
    assert await kept(baton, short) == (1, 0)
    assert await kept(baton, long) == before[long.id]
    assert await kept(baton, held) == before[held.id]


async def test_one_organizations_refused_retention_leaves_the_others_to_run(
    baton: Any, jobs: MaintenanceJobs, old_month: dt.date, make_organization: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A legal hold set between the job's read of it and the batch makes the definer function refuse that
    organization; the organizations after it in the night's order still lose their expired history, and the run
    then ends failed, naming the organizations it could not prune, so a night where they all fail is no success."""
    first, second = sorted([await make_organization(baton) for _ in range(2)], key=lambda org: org.id)
    await set_organization(baton, first, retention_months=3, legal_hold=True)
    await set_organization(baton, second, retention_months=3)
    async with baton.connect() as connection:  # a moment inside the old partition's month
        five_months = await connection.fetchval(
            "SELECT now() - (date_trunc('month', now()) - interval '5 months' + interval '1 day')"
        )
    for org in (first, second):
        await ended_versions(baton, org, ago=five_months, count=3)
    held = await kept(baton, first)
    # the hold lands after the job read it: every organization reads as free
    monkeypatch.setattr(maintenance, "_LEGAL_HOLD", text("SELECT false WHERE CAST(:org_id AS uuid) IS NOT NULL"))

    with pytest.raises(HistoryRetentionError, match=r"history retention failed for \d+ of \d+ organizations") as ended:
        await jobs.remove_expired_history()

    assert await kept(baton, second) == (0, 0)
    assert await kept(baton, first) == held
    assert first.id in ended.value.failed
    assert second.id not in ended.value.failed
    assert ended.value.removed >= 6  # the second's three versions and three positions


async def test_history_retention_runs_only_for_the_organization_the_transaction_set_and_never_under_a_hold(
    baton: Any, organization: Any, other_organization: Any
) -> None:
    async with baton.transaction("baton_app", organization.id, journaled=False) as connection:
        with pytest.raises(asyncpg.InsufficientPrivilegeError, match="must be the organization"):
            await connection.fetchval("SELECT baton.baton_history_apply_retention($1, 10)", other_organization.id)
    await set_organization(baton, organization, legal_hold=True)
    async with baton.transaction("baton_app", organization.id, journaled=False) as connection:
        with pytest.raises(asyncpg.ObjectInUseError, match="legal hold"):
            await connection.fetchval("SELECT baton.baton_history_apply_retention($1, 10)", organization.id)


async def test_the_runtime_role_cannot_use_the_backfill_mode_to_change_state_without_a_version(
    baton: Any, organization: Any
) -> None:
    item = uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO baton.work_items (org_id, id, human_id, type, project_id, title, state) "
            "VALUES ($1, $2, $3, 'task', $4, 'Item', 'ready')",
            organization.id,
            item,
            f"T-{item.hex[:12]}",
            organization.project_id,
        )
    # BT004 is raised at commit, when the transaction's block ends
    with pytest.raises(asyncpg.PostgresError, match="changed without a journal position"):  # noqa: PT012
        async with baton.transaction("baton_app", organization.id, journaled=False) as connection:
            await connection.execute("SELECT set_config('baton.history_backfill', 'on', true)")
            await connection.execute(
                "UPDATE baton.work_items SET title = 'Renamed' WHERE org_id = $1 AND id = $2", organization.id, item
            )
    async with baton.connect() as connection:
        title = await connection.fetchval(
            "SELECT title FROM baton.work_items WHERE org_id = $1 AND id = $2", organization.id, item
        )
    assert title == "Item"


async def test_a_pending_sign_in_lists_the_organizations_where_its_identity_is_an_active_person(
    baton: Any, organization: Any, other_organization: Any, make_organization: Any
) -> None:
    third = await make_organization(baton)
    issuer, subject = "https://id.example.test/realms/baton", f"subject-{uuid.uuid4().hex}"
    for org, status in ((organization, "active"), (other_organization, "active"), (third, "deactivated")):
        async with baton.transaction("baton_app", org.id) as connection:
            await connection.execute(
                "UPDATE baton.members SET oidc_issuer = $3, oidc_subject = $4, status = $5, "
                "deactivated_at = CASE WHEN $5 = 'deactivated' THEN now() END WHERE org_id = $1 AND id = $2",
                org.id,
                org.member_id,
                issuer,
                subject,
                status,
            )
    async with baton.connect("baton_app") as connection:  # no organization is set: the person has not chosen one
        rows = await connection.fetch("SELECT * FROM baton.baton_sign_in_memberships($1, $2)", issuer, subject)
        none = await connection.fetch("SELECT * FROM baton.baton_sign_in_memberships($1, 'nobody')", issuer)
    expected = sorted(
        [
            (organization.slug, organization.id, organization.member_id),
            (other_organization.slug, other_organization.id, other_organization.member_id),
        ]
    )
    assert [(row["slug"], row["org_id"], row["member_id"]) for row in rows] == expected
    assert none == []


async def test_a_pending_sign_in_lives_five_minutes_and_the_hourly_cleanup_removes_it(
    baton: Any, jobs: MaintenanceJobs
) -> None:
    marker = uuid.uuid4().hex
    async with baton.connect("baton_app") as connection:
        with pytest.raises(asyncpg.CheckViolationError, match="console_pending_sign_ins_expiry_ck"):
            await connection.execute(
                "INSERT INTO baton.console_pending_sign_ins (id_hash, oidc_issuer, oidc_subject, auth_time, "
                "expires_at) "
                "VALUES ($1, 'https://id.example.test', $2, now(), now() + interval '6 minutes')",
                sha(marker + "long"),
                marker,
            )
        await connection.execute(
            "INSERT INTO baton.console_pending_sign_ins (id_hash, oidc_issuer, oidc_subject, auth_time, return_to, "
            "expires_at) VALUES ($1, 'https://id.example.test', $2, now(), '/board', now() + interval '5 minutes')",
            sha(marker),
            marker,
        )
    async with baton.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL session_replication_role = replica")
        await connection.execute(
            "UPDATE baton.console_pending_sign_ins SET created_at = now() - interval '6 minutes', "
            "expires_at = now() - interval '1 minute' WHERE id_hash = $1",
            sha(marker),
        )
    await jobs.remove_expired_rows()
    async with baton.connect() as connection:
        left = await connection.fetchval(
            "SELECT count(*) FROM baton.console_pending_sign_ins WHERE id_hash = $1", sha(marker)
        )
    assert left == 0


@pytest.mark.parametrize("relation", ["wasQuotedFrom", "hadPrimarySource", "baton:cites"])
async def test_a_finding_trace_takes_its_relations_and_nothing_else(
    baton: Any, organization: Any, relation: str
) -> None:
    async def edge(name: str) -> None:
        async with baton.transaction("baton_app", organization.id) as connection:
            await connection.execute(
                "INSERT INTO baton.trace_edges (org_id, id, from_type, from_id, relation, to_type, to_id, entry_id) "
                "VALUES ($1, $2, 'finding', $3, $4, 'citation', $5, $6)",
                organization.id,
                uuid.uuid4(),
                uuid.uuid4().hex,
                name,
                uuid.uuid4().hex,
                uuid.uuid4(),
            )

    await edge(relation)
    with pytest.raises(asyncpg.CheckViolationError, match="trace_edges_relation_check"):
        await edge(relation + "X")
