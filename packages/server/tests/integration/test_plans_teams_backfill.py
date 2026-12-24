"""Revisions 0028 to 0035 on a database a past release filled: the rows that existed before them get their board rank,
their informed people, their milestones, their plan owners, their archive status and their recording times, keep
the versions they had (no history row, no journal entry), and the checks that needed the backfill are valid after
the upgrade. Then the running version writes as before.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Callable
from typing import Any

import pytest

from packages.server.tests.integration.conftest import BatonDatabase, Organization, create_organization, migrate

BEFORE = "0027"


def sha(text: str) -> bytes:
    return hashlib.sha256(text.encode()).digest()


async def text_in(connection: Any, org: Organization, body: str) -> uuid.UUID:
    text_id = uuid.uuid4()
    await connection.execute(
        "INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment) "
        "VALUES ($1, $2, 'note', $3, $4, $5, $6)",
        org.id,
        text_id,
        org.member_id,
        body,
        b"s" * 16,
        sha(body),
    )
    return text_id


async def seed(database: BatonDatabase, org: Organization) -> dict[str, Any]:
    """What a release before 0028 left: items with watchers, a project with a milestone text, an archived project,
    plans with and without revisions, lessons recorded here and imported, a dataset version."""
    ids: dict[str, Any] = {"items": [uuid.uuid4() for _ in range(3)], "archived": uuid.uuid4()}
    ids.update(plan=uuid.uuid4(), approved=uuid.uuid4(), adr=uuid.uuid4(), lesson=uuid.uuid4(), imported=uuid.uuid4())
    ids["dataset"] = uuid.uuid4()
    async with database.transaction("baton_app", org.id) as connection:
        # created in this order, but the list put the high priority one first: the ranks follow the list
        for number, (item_id, priority) in enumerate(zip(ids["items"], ("normal", "high", "normal"), strict=True)):
            await connection.execute(
                "INSERT INTO baton.work_items (org_id, id, human_id, type, project_id, title, state, priority, "
                "created_at) VALUES ($1, $2, $3, 'task', $4, $5, 'ready', $6, now() + make_interval(secs => $7))",
                org.id,
                item_id,
                f"T-{item_id.hex[:12]}",
                org.project_id,
                f"Item {number}",
                priority,
                number,
            )
        for watched in (ids["items"][0], ids["items"][2]):  # two watchers: two batches of the copy
            await connection.execute(
                "INSERT INTO baton.watchers (org_id, item_id, member_id) VALUES ($1, $2, $3)",
                org.id,
                watched,
                org.member_id,
            )
        await connection.execute(
            "UPDATE baton.projects SET milestone = '  Beta 1  ' WHERE org_id = $1 AND id = $2", org.id, org.project_id
        )
        await connection.execute(
            "INSERT INTO baton.projects (org_id, id, key, name, team_id, status, archived_at) "
            "VALUES ($1, $2, $3, 'Old', $4, 'archived', now())",
            org.id,
            ids["archived"],
            f"{org.slug}/old",
            org.team_id,
        )
        body = await text_in(connection, org, "the plan")
        for plan_id, kind, state in ((ids["plan"], "plan", "draft"), (ids["approved"], "spec", "approved")):
            await connection.execute(
                "INSERT INTO baton.plans (org_id, id, human_id, kind, project_id, title, state, body_sha256, "
                "approved_version, approved_by_member_id) VALUES ($1, $2, $3, $4, $5, 'A plan', $6, $7, $8, $9)",
                org.id,
                plan_id,
                f"P-{plan_id.hex[:12]}",
                kind,
                org.project_id,
                state,
                sha("the plan"),
                1 if state == "approved" else None,
                org.member_id if state == "approved" else None,
            )
        await connection.execute(
            "INSERT INTO baton.plans (org_id, id, human_id, kind, project_id, title, body_sha256) "
            "VALUES ($1, $2, $3, 'doc', $4, 'A record', $5)",
            org.id,
            ids["adr"],
            f"P-{ids['adr'].hex[:12]}",
            org.project_id,
            sha("doc"),
        )
        await connection.execute(
            "INSERT INTO baton.plan_revisions (org_id, plan_id, version, body_text_id, body_sha256, body_changed, "
            "reason_text_id, member_id) VALUES ($1, $2, 1, $3, $4, true, $3, $5)",
            org.id,
            ids["plan"],
            body,
            sha("the plan"),
            org.member_id,
        )
        for lesson_id, imported in ((ids["lesson"], False), (ids["imported"], True)):
            await connection.execute(
                "INSERT INTO baton.lessons (org_id, id, human_id, scope_kind, title, kind, severity, first_seen, "
                "last_seen, recorded_trust, imported, recorded_by_member_id) VALUES ($1, $2, $3, 'global', "
                "'A lesson', 'pitfall', 'low', DATE '2026-12-01', DATE '2026-12-02', $4, $5, $6)",
                org.id,
                lesson_id,
                f"L-{lesson_id.hex[:12]}",
                "imported" if imported else "console",
                imported,
                None if imported else org.member_id,
            )
        await connection.execute(
            "INSERT INTO baton.results (org_id, id, kind, natural_key, source, project_id, details) "
            "VALUES ($1, $2, 'dataset_version', $3, 'reported', $4, $5::jsonb)",
            org.id,
            ids["dataset"],
            f"dsv:s3://lake/sales.orders@lakefs:{ids['dataset'].hex}",
            org.project_id,
            '{"dataset": {"namespace": "s3://lake", "name": "sales.orders"}, "tool": "lakefs"}',
        )
    return ids


VERSIONED = ("work_items", "plans", "projects", "lessons", "results")
PREPARED_CHECKS = (  # added NOT VALID by revisions 0030 to 0033 and validated after the upgrade commits
    "work_items_board_rank_ck",
    "work_items_assignee_ck",
    "run_steps_assignee_ck",
    "requests_kind_check",
    "requests_take_ck",
    "inbox_items_kind_check",
    "trace_edges_relation_check",
)


async def versions(database: BatonDatabase, org: Organization) -> dict[str, dict[Any, Any]]:
    async with database.connect() as connection:
        found: dict[str, dict[Any, Any]] = {}
        for table in VERSIONED:
            rows = await connection.fetch(
                f"SELECT id, sys_from_txn, sys_from_at FROM baton.{table} WHERE org_id = $1",  # noqa: S608
                org.id,
            )
            found[table] = {row["id"]: (row["sys_from_txn"], row["sys_from_at"]) for row in rows}
        found["history"] = {
            table: await connection.fetchval(
                f"SELECT count(*) FROM baton.{table}_history WHERE org_id = $1",  # noqa: S608
                org.id,
            )
            for table in VERSIONED
        }
    return found


@pytest.fixture(scope="module")
def upgraded(database_factory: Callable[..., BatonDatabase]) -> tuple[BatonDatabase, list[Any]]:
    database = database_factory("baton_backfill", BEFORE)

    async def before() -> list[Any]:
        filled = []
        for _ in range(2):  # two organizations: a data revision runs once per organization
            org = await create_organization(database)
            filled.append((org, await seed(database, org), await versions(database, org)))
        return filled

    filled = database.run(before())
    migrate(database, arguments=("backfill_batch=1",))  # a row per transaction: every step crosses its batches
    return database, filled


async def test_existing_items_are_ranked_in_the_order_the_list_had_and_keep_their_versions(upgraded: Any) -> None:
    database, filled = upgraded
    for org, ids, before in filled:
        async with database.connect() as connection:
            ranked = await connection.fetch(
                "SELECT id, board_rank FROM baton.work_items WHERE org_id = $1 AND id = ANY($2::uuid[]) "
                'ORDER BY board_rank COLLATE "C", id',
                org.id,
                ids["items"],
            )
        assert [row["id"] for row in ranked] == [ids["items"][1], ids["items"][0], ids["items"][2]]
        assert all(row["board_rank"].startswith("a") and len(row["board_rank"]) == 11 for row in ranked)
        after = await versions(database, org)
        for table in VERSIONED:
            assert after[table] == before[table], table  # no row began a new version
        assert after["history"] == before["history"]  # and none went to history


async def test_watchers_become_informed_people_with_the_watchers_version(upgraded: Any) -> None:
    """AC-511 (in part: no responsible from assignee): Work from before version 11 keeps its assignee as responsible."""
    database, filled = upgraded
    for org, _, _ in filled:
        async with database.connect() as connection:
            watchers = await connection.fetch(
                "SELECT item_id, member_id, created_at, sys_from_txn FROM baton.watchers WHERE org_id = $1 "
                "ORDER BY item_id",
                org.id,
            )
            informed = await connection.fetch(
                "SELECT item_id, role, member_id, created_at, sys_from_txn FROM baton.work_item_roles "
                "WHERE org_id = $1 ORDER BY item_id",
                org.id,
            )
        assert len(watchers) == 2
        assert [tuple(row) for row in informed] == [
            (row["item_id"], "informed", row["member_id"], row["created_at"], row["sys_from_txn"]) for row in watchers
        ]


async def test_a_projects_milestone_text_becomes_an_open_milestone_and_archived_projects_return_to_active(
    upgraded: Any,
) -> None:
    database, filled = upgraded
    for org, ids, _ in filled:
        async with database.connect() as connection:
            milestones = await connection.fetch(
                "SELECT project_id, name, state FROM baton.milestones WHERE org_id = $1", org.id
            )
            archived = await connection.fetchval(
                "SELECT archived_from_status FROM baton.projects WHERE org_id = $1 AND id = $2", org.id, ids["archived"]
            )
        assert [tuple(row) for row in milestones] == [(org.project_id, "Beta 1", "open")]
        assert archived == "active"


async def test_plans_get_their_owner_and_records_none(upgraded: Any) -> None:
    database, filled = upgraded
    for org, ids, _ in filled:
        async with database.connect() as connection:
            owners = {
                row["id"]: row["owner_member_id"]
                for row in await connection.fetch(
                    "SELECT id, owner_member_id FROM baton.plans WHERE org_id = $1", org.id
                )
            }
        assert owners == {ids["plan"]: org.member_id, ids["approved"]: org.member_id, ids["adr"]: None}


async def test_lessons_get_their_recording_and_import_times_and_dataset_versions_their_key(upgraded: Any) -> None:
    database, filled = upgraded
    for org, ids, _ in filled:
        async with database.connect() as connection:
            lessons = {
                row["id"]: row
                for row in await connection.fetch(
                    "SELECT id, created_at, recorded_at, imported_at FROM baton.lessons WHERE org_id = $1", org.id
                )
            }
            key = await connection.fetchval(
                "SELECT dataset_key FROM baton.results WHERE org_id = $1 AND id = $2", org.id, ids["dataset"]
            )
            expected = await connection.fetchval(
                'SELECT \'{"name": "sales.orders", "namespace": "s3://lake"}\'::jsonb::text'
            )
        mine, imported = lessons[ids["lesson"]], lessons[ids["imported"]]
        assert (mine["recorded_at"], mine["imported_at"]) == (mine["created_at"], None)
        assert imported["imported_at"] == imported["created_at"]
        assert imported["recorded_at"].isoformat() == "2026-12-01T00:00:00+00:00"
        assert key == expected


async def test_the_checks_the_backfill_prepared_are_valid_and_new_items_are_ranked_last(upgraded: Any) -> None:
    database, filled = upgraded
    org, _, _ = filled[0]
    async with database.connect() as connection:
        invalid = await connection.fetch(
            "SELECT conname FROM pg_constraint WHERE connamespace = 'baton'::regnamespace AND NOT convalidated "
            "AND conname = ANY($1::text[])",
            list(PREPARED_CHECKS),
        )
    assert [row["conname"] for row in invalid] == []
    new_item = uuid.uuid4()
    async with database.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.work_items (org_id, id, human_id, type, project_id, title, state) "
            "VALUES ($1, $2, $3, 'task', $4, 'New', 'ready')",
            org.id,
            new_item,
            f"T-{new_item.hex[:12]}",
            org.project_id,
        )
        last = await connection.fetchval(
            'SELECT id FROM baton.work_items WHERE org_id = $1 ORDER BY board_rank COLLATE "C" DESC, id DESC LIMIT 1',
            org.id,
        )
    assert last == new_item


async def test_every_constraint_a_revision_added_not_valid_is_valid_after_the_upgrade(upgraded: Any) -> None:
    """The checks and foreign keys the revisions added to tables that held rows were added ``NOT VALID`` (no scan
    under the table's lock) and validated after the commit: none is left unvalidated."""
    database, _ = upgraded
    async with database.connect() as connection:
        invalid = await connection.fetch(
            "SELECT conrelid::regclass::text AS on_table, conname FROM pg_constraint "
            "WHERE connamespace = 'baton'::regnamespace AND NOT convalidated ORDER BY 1, 2"
        )
    assert [tuple(row) for row in invalid] == []
