"""The plans and teams backfill of revision 0035 while the previous version keeps writing: rows that version writes
after the backfill began (a watcher, a plan without an owner, a project's milestone text) are left for the contract
revision of the next release, which runs the backfill again, and never fail this one's final check; every row that
existed before it began is filled and checked.
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import sys
import uuid
from collections.abc import Callable
from typing import Any

import pytest

from packages.server.tests.integration.conftest import (
    SERVER_PACKAGE,
    BatonDatabase,
    Organization,
    create_organization,
)

_spec = importlib.util.spec_from_file_location("baton_ddl", SERVER_PACKAGE / "migrations" / "baton_ddl.py")
assert _spec is not None
assert _spec.loader is not None
baton_ddl = sys.modules.setdefault("baton_ddl", importlib.util.module_from_spec(_spec))
_spec.loader.exec_module(baton_ddl)  # the migrations' helpers, as env.py runs them

BEFORE = "0034"


def sha(text: str) -> bytes:
    return hashlib.sha256(text.encode()).digest()


async def seeded(database: BatonDatabase) -> tuple[Organization, dict[str, uuid.UUID]]:
    """An organization as the previous release left it: an item with a watcher, a plan without an owner, a project
    milestone text and an imported lesson (whose times the backfill's sixth step fills)."""
    org = await create_organization(database)
    ids = {"item": uuid.uuid4(), "plan": uuid.uuid4(), "lesson": uuid.uuid4(), "late_item": uuid.uuid4()}
    async with database.transaction("baton_app", org.id) as connection:
        for item in (ids["item"], ids["late_item"]):
            await connection.execute(
                "INSERT INTO baton.work_items (org_id, id, human_id, type, project_id, title, state) "
                "VALUES ($1, $2, $3, 'task', $4, 'Interview the operator', 'ready')",
                org.id,
                item,
                f"T-{item.hex[:12]}",
                org.project_id,
            )
        await connection.execute(
            "INSERT INTO baton.watchers (org_id, item_id, member_id) VALUES ($1, $2, $3)",
            org.id,
            ids["item"],
            org.member_id,
        )
        await connection.execute(
            "INSERT INTO baton.plans (org_id, id, human_id, kind, project_id, title, state, body_sha256) "
            "VALUES ($1, $2, $3, 'plan', $4, 'Field survey', 'draft', $5)",
            org.id,
            ids["plan"],
            f"P-{ids['plan'].hex[:12]}",
            org.project_id,
            sha("plan"),
        )
        await connection.execute(
            "UPDATE baton.projects SET milestone = 'Beta' WHERE org_id = $1 AND id = $2", org.id, org.project_id
        )
        await connection.execute(
            "INSERT INTO baton.lessons (org_id, id, human_id, scope_kind, title, kind, severity, first_seen, "
            "last_seen, recorded_trust, imported) VALUES ($1, $2, $3, 'global', 'A lesson', 'pitfall', 'low', "
            "DATE '2026-12-01', DATE '2026-12-02', 'imported', true)",
            org.id,
            ids["lesson"],
            f"L-{ids['lesson'].hex[:12]}",
        )
    return org, ids


@pytest.fixture
def before_backfill(database_factory: Callable[..., BatonDatabase]) -> tuple[BatonDatabase, Organization, Any]:
    database = database_factory("baton_backfill_writer", BEFORE)
    org, ids = database.run(seeded(database))
    return database, org, ids


async def waits_for_a_row_lock(database: BatonDatabase) -> None:
    async with database.connect() as observer:
        for _ in range(5000):
            if await observer.fetchval(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock' "
                "AND query LIKE 'CALL baton.baton_backfill_plans_and_teams%'"
            ):
                return
    raise AssertionError("the backfill never waited for the lesson's row")


async def test_rows_the_previous_version_writes_during_the_backfill_never_fail_its_final_check(
    before_backfill: Any,
) -> None:
    database, org, ids = before_backfill
    late_plan = uuid.uuid4()
    async with database.connect("baton_owner") as runner, database.connect() as holder:
        await runner.execute(baton_ddl.PLANS_AND_TEAMS_BACKFILL)
        lock = holder.transaction()
        await lock.start()
        # the lesson's row is held, so the backfill stops at its sixth step, after watchers, milestones and owners
        await holder.execute(
            "SELECT 1 FROM baton.lessons WHERE org_id = $1 AND id = $2 FOR UPDATE", org.id, ids["lesson"]
        )
        backfill = asyncio.ensure_future(runner.execute("CALL baton.baton_backfill_plans_and_teams(1)"))
        await waits_for_a_row_lock(database)
        async with database.transaction("baton_app", org.id) as writer:  # the previous version goes on writing
            await writer.execute(
                "INSERT INTO baton.watchers (org_id, item_id, member_id) VALUES ($1, $2, $3)",
                org.id,
                ids["late_item"],
                org.member_id,
            )
            await writer.execute(
                "INSERT INTO baton.plans (org_id, id, human_id, kind, project_id, title, state, body_sha256) "
                "VALUES ($1, $2, $3, 'plan', $4, 'Late plan', 'draft', $5)",
                org.id,
                late_plan,
                f"P-{late_plan.hex[:12]}",
                org.project_id,
                sha("late"),
            )
            await writer.execute(
                "UPDATE baton.projects SET milestone = 'Launch' WHERE org_id = $1 AND id = $2", org.id, org.project_id
            )
        await lock.rollback()  # the writer committed while the backfill waited: now it goes on
        await backfill
    async with database.connect() as connection:
        informed = await connection.fetchval(
            "SELECT count(*) FROM baton.work_item_roles WHERE org_id = $1 AND item_id = $2 AND role = 'informed'",
            org.id,
            ids["item"],
        )
        late_informed = await connection.fetchval(
            "SELECT count(*) FROM baton.work_item_roles WHERE org_id = $1 AND item_id = $2", org.id, ids["late_item"]
        )
        owners = {
            row["id"]: row["owner_member_id"]
            for row in await connection.fetch(
                "SELECT id, owner_member_id FROM baton.plans WHERE org_id = $1 AND id = ANY($2::uuid[])",
                org.id,
                [ids["plan"], late_plan],
            )
        }
    assert informed == 1  # the rows that existed before the backfill are filled
    assert owners[ids["plan"]] is not None
    assert (late_informed, owners[late_plan]) == (0, None)  # left for the contract revision's run
