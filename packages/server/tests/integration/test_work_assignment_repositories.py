"""The work adapters for who does what and the board (ADR 0044, ADR 0045) on the real schema: an item's plan,
milestone, accountable, capability, rank, consulted and informed (watchers in step); position-only rank changes;
the rows a board groups under the board filters; a milestone's counts; the work to hand over; a plan's settings
versioned apart from its body; and a board's WIP limits replaced as a whole.
"""

from __future__ import annotations

import asyncio
import dataclasses
import datetime as dt
import hashlib
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_server.journal.adapters.persistence import TextRepository
from baton_server.journal.domain.entries import StoredText
from baton_server.shared.kernel.assignment import Holder
from baton_server.shared.kernel.errors import StaleVersion
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.work.adapters.persistence.board import SqlBoardLimits
from baton_server.work.adapters.persistence.work import SqlPlans, SqlWatchers, SqlWorkItems
from baton_server.work.application.ports import (
    BoardLimitRepository,
    BoardLocks,
    BoardScopeKind,
    ItemQuery,
    ItemSort,
    MilestoneCounts,
    WipLimit,
)
from baton_server.work.domain.items import ItemState, ItemType, Priority, WorkItem
from baton_server.work.domain.plans import Plan, PlanKind, Revision
from packages.server.tests.integration.units import in_unit, slice_of

T0 = dt.datetime(2026, 12, 21, 9, 0, tzinfo=dt.UTC)
items, plans, watchers, limits = SqlWorkItems(), SqlPlans(), SqlWatchers(), SqlBoardLimits()


@pytest.fixture
async def work(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(
        baton, SqlWorkItems, SqlPlans, SqlWatchers, SqlBoardLimits, TextRepository, pool_size=4
    ) as made:
        yield made


def settings(org: Any) -> TransactionSettings:
    return TransactionSettings(org.id, org.member_id, "work")


async def run(org: Any, work: Any) -> Any:
    return await in_unit(settings(org), work)


def item_of(org: Any, number: int, **changes: Any) -> WorkItem:
    values: dict[str, Any] = {
        "id": uuid.UUID(int=number, version=4),
        "org_id": org.id,
        "human_id": f"T-{number:012d}",
        "type": ItemType.TASK,
        "project_id": org.project_id,
        "initiative_id": None,
        "title": f"Item {number}",
        "state": ItemState.READY,
        "created_at": T0,
        "updated_at": T0,
    }
    values.update(changes)
    return WorkItem(**values)


async def plan_in(org: Any, number: int) -> Plan:
    async def make() -> Plan:
        body_text = "# Grid study"
        stored = StoredText.commit(uuid.uuid4(), TextField("body", body_text, org.member_id))
        await TextRepository().add(org.id, stored)
        body = TextField("body", body_text, org.member_id, text_id=stored.id, commitment=stored.commitment)
        digest = hashlib.sha256(body_text.encode()).hexdigest()
        plan = Plan(
            uuid.UUID(int=number, version=4),
            org.id,
            f"P-{number:012d}",
            PlanKind.PLAN,
            org.project_id,
            None,
            "Grid study",
            body,
            digest,
            T0,
            T0,
            owner_member_id=org.member_id,
        )
        await plans.add(plan, Revision(plan.id, 1, body, digest, True, body, T0, org.member_id))
        return plan

    return await run(org, make)


async def test_an_items_roles_and_board_fields_read_back_and_save_as_their_difference_with_watchers_in_step(
    baton: Any, work: Any, organization: Any
) -> None:
    ana, team, agent = organization.member_id, organization.team_id, organization.agent_id
    plan = await plan_in(organization, 1)
    item = item_of(
        organization,
        1,
        plan_id=plan.id,
        accountable_member_id=ana,
        capability="research",
        consulted=frozenset({Holder.team(team), Holder.agent(agent, person=ana)}),
        informed=frozenset({Holder.person(ana)}),
    )
    await run(organization, lambda: items.add(item))
    assert item.board_rank is not None  # the default ranked it, after every other
    assert item.board_rank.startswith("a")
    found = await run(organization, lambda: items.get(organization.id, item.id))
    assert found == item
    assert await run(organization, lambda: watchers.watchers(organization.id, item.id)) == [ana]

    item.consulted, item.informed, item.version = frozenset({Holder.team(team)}), frozenset(), 2
    await run(organization, lambda: items.save(item, based_on=1))
    again = await run(organization, lambda: items.get(organization.id, item.id))
    assert (again.consulted, again.informed) == (frozenset({Holder.team(team)}), frozenset())
    assert await run(organization, lambda: watchers.watchers(organization.id, item.id)) == []


async def test_a_rank_change_moves_the_card_without_a_new_version(baton: Any, work: Any, organization: Any) -> None:
    first, second = item_of(organization, 1), item_of(organization, 2)

    async def add() -> None:
        await items.add(first)
        await items.add(second)

    await run(organization, add)
    query = ItemQuery(visible_projects=frozenset({organization.project_id}), sort=ItemSort.RANK)
    before = await run(organization, lambda: items.board_rows(organization.id, query, limit=10))
    await run(organization, lambda: items.set_rank(organization.id, second.id, "V"))  # before every counter key
    after = await run(organization, lambda: items.board_rows(organization.id, query, limit=10))
    moved = await run(organization, lambda: items.get(organization.id, second.id))
    assert [row.id for row in before] == [first.id, second.id]
    assert [row.id for row in after] == [second.id, first.id]
    assert (moved.board_rank, moved.version) == ("V", 1)
    with pytest.raises(LookupError):
        await run(organization, lambda: items.set_rank(organization.id, uuid.uuid4(), "W"))


async def test_board_rows_follow_the_board_filters_in_rank_order(baton: Any, work: Any, organization: Any) -> None:
    ana, team = organization.member_id, organization.team_id
    plan = await plan_in(organization, 1)
    now = dt.datetime.now(dt.UTC)
    made = [
        item_of(organization, 1, plan_id=plan.id, assignee_member_id=ana, priority=Priority.HIGH),
        item_of(organization, 2, assignee_team_id=team, due_date=dt.date(2026, 1, 1)),
        item_of(organization, 3),  # nobody responsible
        item_of(organization, 4, state=ItemState.DONE, closed_at=now - dt.timedelta(days=2)),
        item_of(organization, 5, state=ItemState.DONE, closed_at=now - dt.timedelta(days=30)),
        item_of(organization, 6, state=ItemState.CANCELED, closed_at=now),
    ]

    async def add() -> None:
        for item in made:
            await items.add(item)

    await run(organization, add)
    visible = frozenset({organization.project_id})

    async def rows(**filters: Any) -> list[int]:
        query = dataclasses.replace(ItemQuery(visible_projects=visible, sort=ItemSort.RANK), **filters)
        found = await run(organization, lambda: items.board_rows(organization.id, query, limit=50))
        return [row.id.int & 0xFF for row in found]

    window = now - dt.timedelta(days=14)
    assert await rows(done_since=window) == [1, 2, 3, 4]  # open, and done within the window; canceled never
    assert await rows(plan_id=plan.id) == [1]
    assert await rows(assignee_team_id=team) == [2]
    assert await rows(unassigned=True, done_since=window) == [3, 4]
    assert await rows(priority=Priority.HIGH) == [1]
    assert await rows(due_before=dt.date(2026, 6, 1)) == [2]
    assert await rows(states=frozenset({ItemState.DONE})) == [4, 5]


async def test_a_milestones_counts_and_the_work_to_hand_over(baton: Any, work: Any, organization: Any) -> None:
    milestone, hidden = uuid.uuid4(), uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO baton.milestones (org_id, id, project_id, name) VALUES ($1, $2, $3, 'Beta')",
            organization.id,
            milestone,
            organization.project_id,
        )
        await connection.execute(
            "INSERT INTO baton.projects (org_id, id, key, name, team_id) VALUES ($1, $2, $3, 'Hidden', $4)",
            organization.id,
            hidden,
            f"{organization.slug}/hidden",
            organization.team_id,
        )
    ana = organization.member_id
    made = [
        item_of(organization, 1, milestone_id=milestone, state=ItemState.DONE, closed_at=T0),
        item_of(organization, 2, milestone_id=milestone, due_date=dt.date(2026, 12, 1), assignee_member_id=ana),
        item_of(organization, 3, milestone_id=milestone, state=ItemState.IN_PROGRESS, assignee_member_id=ana),
        item_of(organization, 4, milestone_id=milestone, state=ItemState.CANCELED, closed_at=T0),
        item_of(organization, 5, milestone_id=milestone, project_id=hidden),  # a project the reader cannot see
    ]

    async def add() -> None:
        for item in made:
            await items.add(item)

    await run(organization, add)
    counts = await run(
        organization,
        lambda: items.milestone_counts(
            organization.id,
            [milestone, uuid.uuid4()],
            today=dt.date(2026, 12, 21),
            visible_projects={organization.project_id},
        ),
    )
    assert counts == {
        milestone: MilestoneCounts(total=3, done=1, open_by_state={"ready": 1, "in_progress": 1}, overdue=1)
    }
    unseen = await run(
        organization,
        lambda: items.milestone_counts(
            organization.id, [milestone], today=dt.date(2026, 12, 21), visible_projects=set()
        ),
    )
    assert unseen == {}
    to_hand_over = await run(organization, lambda: items.open_of(organization.id, [ana], [organization.project_id]))
    assert [item.human_id for item in to_hand_over] == ["T-000000000002", "T-000000000003"]
    elsewhere = item_of(organization, 6, project_id=hidden, assignee_member_id=ana)
    await run(organization, lambda: items.add(elsewhere))
    everywhere = await run(organization, lambda: items.open_of(organization.id, [ana], None))
    assert [item.human_id for item in everywhere] == ["T-000000000002", "T-000000000003", "T-000000000006"]
    assert await run(organization, lambda: items.open_of(organization.id, [ana], [])) == []


async def test_a_plans_settings_change_apart_from_its_body(baton: Any, work: Any, organization: Any) -> None:
    plan = await plan_in(organization, 1)
    plan.open_to_take, plan.default_accountable_member_id, plan.settings_version = True, organization.member_id, 2
    await run(organization, lambda: plans.save_settings(plan, based_on_settings=1))
    found = await run(organization, lambda: plans.get(organization.id, plan.id))
    assert (found.open_to_take, found.default_accountable_member_id, found.settings_version, found.version) == (
        True,
        organization.member_id,
        2,
        1,  # the body's version did not move
    )
    with pytest.raises(StaleVersion):
        await run(organization, lambda: plans.save_settings(plan, based_on_settings=1))


async def test_a_boards_limits_are_replaced_as_a_whole_and_read_in_column_order(
    baton: Any, work: Any, organization: Any
) -> None:
    project = (BoardScopeKind.PROJECT, organization.project_id)
    first = await run(
        organization,
        lambda: limits.replace(
            organization.id,
            *project,
            [WipLimit(ItemState.IN_REVIEW, 2), WipLimit(ItemState.IN_PROGRESS, 3, lane_limit=1)],
        ),
    )
    second = await run(
        organization, lambda: limits.replace(organization.id, *project, [WipLimit(ItemState.IN_PROGRESS, 4)])
    )
    found = await run(organization, lambda: limits.limits(organization.id, *project))
    team = await run(organization, lambda: limits.limits(organization.id, BoardScopeKind.TEAM, organization.team_id))
    assert (first, second) == (1, 2)
    assert found == [WipLimit(ItemState.IN_PROGRESS, 4, None, 2)]  # the review column's limit was dropped
    assert team == []
    assert isinstance(work.get_bean(BoardLimitRepository), SqlBoardLimits)
    cleared = await run(organization, lambda: limits.replace(organization.id, *project, []))
    again = await run(organization, lambda: limits.replace(organization.id, *project, [WipLimit(ItemState.READY, 9)]))
    assert cleared > second
    assert again > second  # after a clear the versions go on from the rows' last one, never from 1 again


async def test_two_first_writes_of_a_boards_limits_take_turns_and_answer_two_versions(
    baton: Any, work: Any, organization: Any
) -> None:
    team = (BoardScopeKind.TEAM, organization.team_id)
    versions = await asyncio.gather(
        *(
            run(organization, lambda column=column: limits.replace(organization.id, *team, [WipLimit(column, 5)]))
            for column in (ItemState.READY, ItemState.IN_PROGRESS)
        )
    )
    found = await run(organization, lambda: limits.limits(organization.id, *team))
    assert sorted(versions) == [1, 2]
    assert [limit.version for limit in found] == [2]  # the second replaced the first as a whole


async def _waits_for_an_advisory_lock(baton: Any) -> None:
    """Return once some transaction of this database waits for an advisory lock, each poll one round trip."""
    async with baton.connect() as observer:
        for _ in range(5000):
            if await observer.fetchval(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                "AND wait_event_type = 'Lock' AND wait_event = 'advisory'"
            ):
                return
    raise AssertionError("no transaction ever waited for the board's lock")


async def test_a_boards_lock_makes_a_second_write_read_the_limits_after_the_first_commits(
    baton: Any, work: Any, organization: Any
) -> None:
    """Two writes from the same read of a board: the second waits on the board's lock, then reads the version the
    first wrote, so its check against the version it was based on can refuse it."""
    project = (BoardScopeKind.PROJECT, organization.project_id)
    locked = asyncio.Event()
    release = asyncio.Event()
    order: list[str] = []

    async def first() -> int:
        await limits.lock(organization.id, *project)
        before = await limits.limits(organization.id, *project)
        order.append(f"first read {len(before)} limits")
        locked.set()
        await release.wait()
        return await limits.replace(organization.id, *project, [WipLimit(ItemState.IN_PROGRESS, 3)])

    async def second_unit() -> int | None:
        await limits.lock(organization.id, *project)
        found = await limits.limits(organization.id, *project)
        order.append("second read")
        return max((limit.version for limit in found), default=None)

    async def second() -> int | None:
        await locked.wait()
        waiter = asyncio.ensure_future(run(organization, second_unit))
        await _waits_for_an_advisory_lock(baton)
        order.append("second waits")
        release.set()
        return await waiter

    written, seen = await asyncio.gather(run(organization, first), second())
    assert isinstance(work.get_bean(BoardLocks), SqlBoardLimits)
    assert order == ["first read 0 limits", "second waits", "second read"]
    assert seen == written == 1
