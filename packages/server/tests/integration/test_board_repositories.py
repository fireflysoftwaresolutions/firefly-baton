"""The work board's reads on the real schema (ADR 0045): counts per column and cells in the shared rank for each board
scope, only within the projects the reader may see; a plan's work; people's load over items and steps, their
agents' included; the lock's renewal cause; and watchers kept as informed people.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.work.adapters.persistence.board import Board, BoardScope, Load, SqlBoard
from baton_server.work.adapters.persistence.work import SqlWatchers
from baton_server.work.application.ports import Seen
from packages.server.tests.integration.units import in_unit, slice_of

board = SqlBoard()
watchers = SqlWatchers()
LONG_AGO = dt.datetime(2000, 1, 1, tzinfo=dt.UTC)


@pytest.fixture
async def context(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, SqlBoard, SqlWatchers, pool_size=3) as made:
        yield made


def settings(org: Any) -> TransactionSettings:
    return TransactionSettings(org.id, org.member_id, "board")


async def project_in(connection: Any, org: Any, name: str) -> uuid.UUID:
    project = uuid.uuid4()
    await connection.execute(
        "INSERT INTO baton.projects (org_id, id, key, name, team_id) VALUES ($1, $2, $3, $4, $5)",
        org.id,
        project,
        f"{org.slug}/{name}",
        name,
        org.team_id,
    )
    return project


async def item_in(connection: Any, org: Any, project: uuid.UUID, state: str, **columns: Any) -> uuid.UUID:
    """A work item; each new one is ranked after every other (the column's default)."""
    item = uuid.uuid4()
    names = ["org_id", "id", "human_id", "type", "project_id", "title", "state", *columns]
    values = [org.id, item, f"T-{item.hex[:12]}", "task", project, "Item", state, *columns.values()]
    if state in ("done", "canceled") and "closed_at" not in columns:
        names.append("closed_at")
        values.append(dt.datetime.now(dt.UTC))
    placeholders = ", ".join(f"${n}" for n in range(1, len(values) + 1))
    await connection.execute(
        f"INSERT INTO baton.work_items ({', '.join(names)}) VALUES ({placeholders})",  # noqa: S608
        *values,
    )
    return item


async def test_a_project_board_counts_and_pages_its_columns_in_the_shared_rank_within_visible_projects(
    baton: Any, context: Any, organization: Any
) -> None:
    async with baton.transaction("baton_app", organization.id) as connection:
        hidden = await project_in(connection, organization, "hidden")
        ready = [await item_in(connection, organization, organization.project_id, "ready") for _ in range(3)]
        await item_in(connection, organization, organization.project_id, "in_progress")
        await item_in(connection, organization, organization.project_id, "done")
        await item_in(  # done before the board's window
            connection,
            organization,
            organization.project_id,
            "done",
            closed_at=dt.datetime.now(dt.UTC) - dt.timedelta(days=30),
        )
        await item_in(connection, organization, organization.project_id, "canceled")  # never on a board
        await item_in(connection, organization, hidden, "ready")
        # a move put the last ready item first: its key sorts before every key the counter gives
        await connection.execute(
            "UPDATE baton.work_items SET board_rank = 'V' WHERE org_id = $1 AND id = $2", organization.id, ready[2]
        )
    project = Board(BoardScope.PROJECT, organization.project_id)
    visible = {organization.project_id}
    since = dt.datetime.now(dt.UTC) - dt.timedelta(days=14)
    counts = await in_unit(
        settings(organization),
        lambda: board.column_counts(organization.id, project, visible_projects=visible, done_since=since),
    )
    assert counts == {"ready": 3, "in_progress": 1, "done": 1}

    async def page(after: Any) -> list[Any]:
        return list(
            await in_unit(
                settings(organization),
                lambda: board.cell(
                    organization.id, project, "ready", visible_projects=visible, done_since=since, after=after, limit=2
                ),
            )
        )

    first = await page(None)
    second = await page((first[-1].rank, first[-1].item_id))
    assert [card.item_id for card in first + second] == [ready[2], ready[0], ready[1]]
    assert await page((second[-1].rank, second[-1].item_id)) == []
    hidden_board = Board(BoardScope.PROJECT, hidden)
    assert (
        await in_unit(
            settings(organization),
            lambda: board.column_counts(organization.id, hidden_board, visible_projects=visible, done_since=since),
        )
        == {}
    )
    nothing = await in_unit(
        settings(organization),
        lambda: board.column_counts(organization.id, project, visible_projects=set(), done_since=since),
    )
    assert nothing == {}


async def test_plan_team_and_my_boards_and_a_plans_work_read_their_own_scope(
    baton: Any, context: Any, organization: Any
) -> None:
    plan = uuid.uuid4()
    ana = organization.member_id
    async with baton.transaction("baton_app", organization.id) as connection:
        other = await project_in(connection, organization, "other")
        await connection.execute(
            "INSERT INTO baton.plans (org_id, id, human_id, kind, project_id, title, state, body_sha256, "
            "owner_member_id) "
            "VALUES ($1, $2, $3, 'plan', $4, 'Plan', 'draft', sha256('p'::bytea), $5)",
            organization.id,
            plan,
            f"P-{plan.hex[:12]}",
            organization.project_id,
            ana,
        )
        in_plan = [
            await item_in(connection, organization, organization.project_id, "ready", plan_id=plan),
            await item_in(connection, organization, other, "in_progress", plan_id=plan),  # a plan spans projects
        ]
        teams = await item_in(
            connection, organization, organization.project_id, "ready", assignee_team_id=organization.team_id
        )
        mine = await item_in(connection, organization, other, "blocked", assignee_member_id=ana)
    since = dt.datetime.now(dt.UTC) - dt.timedelta(days=14)
    both = {organization.project_id, other}

    async def ids(scope: BoardScope, scope_id: uuid.UUID, state: str, visible: set[uuid.UUID]) -> list[uuid.UUID]:
        cards = await in_unit(
            settings(organization),
            lambda: board.cell(
                organization.id,
                Board(scope, scope_id),
                state,
                visible_projects=visible,
                done_since=since,
                after=None,
                limit=50,
            ),
        )
        return [card.item_id for card in cards]

    assert await ids(BoardScope.PLAN, plan, "ready", both) == [in_plan[0]]
    assert await ids(BoardScope.PLAN, plan, "in_progress", both) == [in_plan[1]]
    assert await ids(BoardScope.PLAN, plan, "in_progress", {organization.project_id}) == []  # the other is hidden
    assert await ids(BoardScope.TEAM, organization.team_id, "ready", both) == [teams]
    assert await ids(BoardScope.MINE, ana, "blocked", both) == [mine]
    units = await in_unit(
        settings(organization), lambda: board.plan_units(organization.id, plan, visible_projects=both, limit=500)
    )
    assert [(card.item_id, card.state) for card in units] == [(in_plan[0], "ready"), (in_plan[1], "in_progress")]


async def test_load_counts_a_persons_open_items_and_steps_and_their_agents_steps_in_visible_projects(
    baton: Any, context: Any, organization: Any
) -> None:
    ana, agent = organization.member_id, organization.agent_id
    bea = uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        hidden = await project_in(connection, organization, "hidden")
        await connection.execute(
            "INSERT INTO baton.members (org_id, id, kind, status, org_role, display_name) "
            "VALUES ($1, $2, 'person', 'active', 'member', 'Bea')",
            organization.id,
            bea,
        )
        for state in ("ready", "in_progress", "done"):
            await item_in(connection, organization, organization.project_id, state, assignee_member_id=ana)
        await item_in(connection, organization, hidden, "ready", assignee_member_id=ana)  # not visible
        # an agent's item names its person (R54.1)
        await item_in(
            connection, organization, organization.project_id, "ready", assignee_member_id=ana, assignee_agent_id=agent
        )
        session, goal, run = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        await connection.execute(
            "INSERT INTO baton.sessions (org_id, id, agent_id, host_kind, liveness, trust, lease_end, member_id) "
            "VALUES ($1, $2, $3, 'claude-code', 'heartbeat', 'device_hook', now() + interval '10 minutes', $4)",
            organization.id,
            session,
            agent,
            ana,
        )
        await connection.execute(
            "INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment) "
            "VALUES ($1, $2, 'goal', $3, 'goal', $4, $5)",
            organization.id,
            goal,
            ana,
            b"s" * 16,
            b"c" * 32,
        )
        await connection.execute(
            "INSERT INTO baton.progress_runs (org_id, id, session_id, owner_member_id, project_id, goal_text_id) "
            "VALUES ($1, $2, $3, $4, $5, $6)",
            organization.id,
            run,
            session,
            ana,
            organization.project_id,
            goal,
        )
        for number, (state, member, by_agent) in enumerate(
            (("running", ana, None), ("pending", None, agent), ("done", ana, None), ("blocked", bea, None)), start=1
        ):
            await connection.execute(
                "INSERT INTO baton.run_steps (org_id, id, run_id, number, name, state, assignee_member_id, "
                "assignee_agent_id, evidence) VALUES ($1, $2, $3, $4, 'step', $5, $6, $7, $8::jsonb)",
                organization.id,
                uuid.uuid4(),
                run,
                number,
                state,
                member,
                by_agent,
                '{"glyph": "✓"}' if state == "done" else None,
            )
    seen = Seen(frozenset({organization.project_id}))
    found = await in_unit(
        settings(organization), lambda: board.load(organization.id, [ana, bea, uuid.uuid4()], seen=seen)
    )
    assert found == {ana: Load(items=3, steps=2), bea: Load(items=0, steps=1)}
    assert await in_unit(settings(organization), lambda: board.load(organization.id, [], seen=seen)) == {}


async def test_a_lock_renewal_cause_is_recorded_and_an_unknown_one_refused(
    baton: Any, context: Any, organization: Any
) -> None:
    async with baton.transaction("baton_app", organization.id) as connection:
        item = await item_in(connection, organization, organization.project_id, "in_progress")
        version = await connection.fetchval(
            "SELECT version FROM baton.work_items WHERE org_id = $1 AND id = $2", organization.id, item
        )
    await in_unit(settings(organization), lambda: board.record_lock_renewal(organization.id, item, "watch"))
    async with baton.connect() as connection:
        row = await connection.fetchrow(
            "SELECT lock_renewed_by, version FROM baton.work_items WHERE org_id = $1 AND id = $2", organization.id, item
        )
    assert (row["lock_renewed_by"], row["version"]) == ("watch", version)
    with pytest.raises(ValueError, match="not a lock renewal cause"):
        await in_unit(settings(organization), lambda: board.record_lock_renewal(organization.id, item, "heartbeat"))


async def test_a_watcher_is_an_informed_person_of_the_item_until_they_stop_watching(
    baton: Any, context: Any, organization: Any
) -> None:
    async with baton.transaction("baton_app", organization.id) as connection:
        item = await item_in(connection, organization, organization.project_id, "ready")

    async def informed() -> list[tuple[str, uuid.UUID]]:
        async with baton.connect() as connection:
            rows = await connection.fetch(
                "SELECT role, member_id FROM baton.work_item_roles WHERE org_id = $1 AND item_id = $2",
                organization.id,
                item,
            )
        return [(row["role"], row["member_id"]) for row in rows]

    ana = organization.member_id
    assert await in_unit(settings(organization), lambda: watchers.add(organization.id, item, ana)) is True
    assert await in_unit(settings(organization), lambda: watchers.add(organization.id, item, ana)) is False
    assert await informed() == [("informed", ana)]
    assert await in_unit(settings(organization), lambda: watchers.remove(organization.id, item, ana)) is True
    assert await informed() == []
