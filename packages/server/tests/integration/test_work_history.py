"""``WorkHistory`` on the real schema (ADR 0036, R51): work items with their labels and roles, the board's rows,
plans, board limits and a milestone's counts read as of a journal position, through the history tables, in the orders
and with the filters of the current reads; a record that did not exist then is absent.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_server.journal.adapters.persistence import TextRepository
from baton_server.journal.domain.entries import StoredText
from baton_server.shared.kernel.assignment import Holder
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence import positions
from baton_server.shared.persistence.positions import Moment
from baton_server.shared.persistence.statements import unit_session
from baton_server.work.adapters.persistence.board import SqlBoardLimits
from baton_server.work.adapters.persistence.work import (
    SqlDependencies,
    SqlLabels,
    SqlPlans,
    SqlWorkHistory,
    SqlWorkItems,
)
from baton_server.work.application.ports import BoardScopeKind, ItemQuery, ItemSort, WipLimit, WorkHistory
from baton_server.work.domain.items import ItemState, ItemType, Priority, WorkItem
from baton_server.work.domain.labels import Label
from baton_server.work.domain.plans import Plan, PlanKind, Revision
from packages.server.tests.integration.units import in_unit, slice_of

T0 = dt.datetime(2026, 12, 21, 9, 0, tzinfo=dt.UTC)
items, plans, labels, limits = SqlWorkItems(), SqlPlans(), SqlLabels(), SqlBoardLimits()
dependencies, history = SqlDependencies(), SqlWorkHistory()


@pytest.fixture
async def work(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(
        baton,
        SqlWorkItems,
        SqlPlans,
        SqlLabels,
        SqlBoardLimits,
        SqlDependencies,
        SqlWorkHistory,
        TextRepository,
        pool_size=4,
    ) as made:
        yield made


def settings(org: Any) -> TransactionSettings:
    return TransactionSettings(org.id, org.member_id, "work")


async def run(org: Any, work: Any) -> Any:
    return await in_unit(settings(org), work)


async def position_now(baton: Any, org: Any) -> int:
    async with baton.connect() as connection:
        return int(
            await connection.fetchval("SELECT max(position) FROM baton.journal_transactions WHERE org_id = $1", org.id)
        )


async def as_of[T](org: Any, position: int, read: Callable[[Moment], Awaitable[T]]) -> T:
    """``read`` in one ``REPEATABLE READ READ ONLY`` unit at ``position``, as an ``as_of`` request runs it."""

    async def snapshot() -> T:
        async with unit_session() as session:
            moment = await positions.resolve(session, org.id, position)
        return await read(moment)

    return await in_unit(settings(org), snapshot, snapshot=True)


def item_of(org: Any, number: int, **changes: Any) -> WorkItem:
    values: dict[str, Any] = {
        "id": uuid.UUID(int=number, version=4),
        "org_id": org.id,
        "human_id": f"T-{number:012d}",
        "type": ItemType.TASK,
        "project_id": org.project_id,
        "initiative_id": None,
        "title": f"Interview {number}",
        "state": ItemState.READY,
        "created_at": T0,
        "updated_at": T0 + dt.timedelta(minutes=number),
    }
    values.update(changes)
    return WorkItem(**values)


async def stored(org: Any, field: str, body: str) -> TextField:
    text = StoredText.commit(uuid.uuid4(), TextField(field, body, org.member_id))
    await TextRepository().add(org.id, text)
    return TextField(field, body, org.member_id, text_id=text.id, commitment=text.commitment)


def test_the_context_binds_work_history_to_its_adapter(work: ApplicationContext) -> None:
    assert isinstance(work.get_bean(WorkHistory), SqlWorkHistory)


async def test_items_read_as_they_stood_with_their_labels_and_roles_then(
    baton: Any, work: Any, organization: Any
) -> None:
    survey = Label(uuid.uuid4(), organization.id, "survey", None, T0)
    first = item_of(
        organization, 1, labels=frozenset({survey.id}), consulted=frozenset({Holder.team(organization.team_id)})
    )

    async def add() -> None:
        await labels.add(survey)
        await items.add(first)

    await run(organization, add)
    then = await position_now(baton, organization)
    first.title, first.state, first.closed_at, first.labels, first.consulted, first.version = (
        "Interview the grid operator",
        ItemState.DONE,
        T0,
        frozenset(),
        frozenset({Holder.person(organization.member_id)}),
        2,
    )
    await run(organization, lambda: items.save(first, based_on=1))
    later = item_of(organization, 2)
    await run(organization, lambda: items.add(later))

    found = await as_of(
        organization, then, lambda moment: history.many(organization.id, [first.id, later.id], moment=moment)
    )
    assert list(found) == [first.id]  # the second did not exist then
    past = found[first.id]
    assert (past.title, past.state, past.version) == ("Interview 1", ItemState.READY, 1)
    assert past.labels == frozenset({survey.id})
    assert past.consulted == frozenset({Holder.team(organization.team_id)})
    now = await as_of(
        organization,
        await position_now(baton, organization),
        lambda m: history.many(organization.id, [first.id], moment=m),
    )
    assert (now[first.id].state, now[first.id].labels) == (ItemState.DONE, frozenset())


async def test_the_item_list_filters_and_sorts_at_the_moment_and_pages_with_its_cursor(
    baton: Any, work: Any, organization: Any
) -> None:
    survey = Label(uuid.uuid4(), organization.id, "survey", None, T0)
    made = [
        item_of(organization, 1, priority=Priority.LOW, labels=frozenset({survey.id})),
        item_of(organization, 2, priority=Priority.HIGH, labels=frozenset({survey.id})),
        item_of(organization, 3, priority=Priority.NORMAL),
    ]

    async def add() -> None:
        await labels.add(survey)
        for item in made:
            await items.add(item)
        await dependencies.add(organization.id, made[2].id, made[0].id, organization.member_id)  # 3 blocks 1

    await run(organization, add)
    then = await position_now(baton, organization)
    for item in made:  # afterwards: every item is done, without labels and of high priority
        item.state, item.closed_at, item.labels, item.priority, item.version = (
            ItemState.DONE,
            T0,
            frozenset(),
            Priority.HIGH,
            2,
        )
        await run(organization, lambda item=item: items.save(item, based_on=1))
    visible = frozenset({organization.project_id})

    async def listed(query: ItemQuery, page: PageRequest | None = None) -> tuple[list[int], str | None]:
        page = page or PageRequest(limit=10)
        found = await as_of(
            organization, then, lambda moment: history.items(organization.id, query, page, moment=moment)
        )
        return [item.id.int & 0xFF for item in found.items], found.next_cursor

    assert (await listed(ItemQuery(visible)))[0] == [2, 3, 1]  # priority high first, as they were
    assert (await listed(ItemQuery(visible, state=ItemState.READY)))[0] == [2, 3, 1]
    assert (await listed(ItemQuery(visible, label_id=survey.id)))[0] == [2, 1]
    assert (await listed(ItemQuery(visible, blocked=True)))[0] == [1]  # its blocker was open then
    assert (await listed(ItemQuery(visible, sort=ItemSort.UPDATED)))[0] == [3, 2, 1]
    assert (await listed(ItemQuery(visible, open=False)))[0] == []
    assert (await listed(ItemQuery(frozenset())))[0] == []
    first_page, cursor = await listed(ItemQuery(visible), PageRequest(limit=2))
    assert cursor is not None
    rest, last = await listed(ItemQuery(visible), PageRequest.of(2, cursor))
    assert (first_page, rest, last) == ([2, 3], [1], None)
    now = await as_of(
        organization,
        await position_now(baton, organization),
        lambda moment: history.items(organization.id, ItemQuery(visible, blocked=True), PageRequest(), moment=moment),
    )
    assert now.items == []  # its blocker is done now


async def test_board_rows_and_milestone_counts_read_the_items_of_the_moment(
    baton: Any, work: Any, organization: Any
) -> None:
    milestone = uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO baton.milestones (org_id, id, project_id, name) VALUES ($1, $2, $3, 'Field survey')",
            organization.id,
            milestone,
            organization.project_id,
        )
    made = [
        item_of(organization, 1, milestone_id=milestone, due_date=dt.date(2026, 12, 1)),
        item_of(organization, 2, milestone_id=milestone),
    ]

    async def add() -> None:
        for item in made:
            await items.add(item)

    await run(organization, add)
    then = await position_now(baton, organization)
    ranks = [item.board_rank for item in made]
    await run(organization, lambda: items.set_rank(organization.id, made[0].id, "zz"))  # 1 moves after 2
    made[1].state, made[1].closed_at, made[1].version = ItemState.DONE, T0, 2
    await run(organization, lambda: items.save(made[1], based_on=1))
    visible = frozenset({organization.project_id})

    async def read(moment: Moment) -> tuple[Any, Any]:
        rows = await history.board_rows(organization.id, ItemQuery(visible), limit=10, moment=moment)
        counts = await history.milestone_counts(
            organization.id, [milestone], today=dt.date(2026, 12, 22), visible_projects=visible, moment=moment
        )
        return rows, counts

    rows, counts = await as_of(organization, then, read)
    assert [(row.id, row.rank, row.state) for row in rows] == [
        (made[0].id, ranks[0], ItemState.READY),
        (made[1].id, ranks[1], ItemState.READY),
    ]
    assert (counts[milestone].total, counts[milestone].done, counts[milestone].overdue) == (2, 0, 1)
    assert dict(counts[milestone].open_by_state) == {"ready": 2}
    rows_now, counts_now = await as_of(organization, await position_now(baton, organization), read)
    assert [row.id for row in rows_now] == [made[1].id, made[0].id]
    assert (counts_now[milestone].total, counts_now[milestone].done) == (2, 1)


async def test_the_open_branches_as_of_a_moment_are_those_of_the_items_open_then(
    baton: Any, work: Any, organization: Any
) -> None:
    """An item done before the moment and one open at it, each on its branch: as of the moment only the open one's
    branch is listed, though that item is done now and a later item opened another branch."""
    me = organization.member_id
    coded = item_of(
        organization, 1, linked_branch="survey/coding", state=ItemState.DONE, closed_at=T0, closed_by_member_id=me
    )
    codebook = item_of(organization, 2, linked_branch="survey/codebook", state=ItemState.IN_PROGRESS)

    async def add() -> None:
        await items.add(coded)
        await items.add(codebook)

    await run(organization, add)
    then = await position_now(baton, organization)
    codebook.state, codebook.closed_at, codebook.closed_by_member_id, codebook.version = ItemState.DONE, T0, me, 2
    await run(organization, lambda: items.save(codebook, based_on=1))
    await run(organization, lambda: items.add(item_of(organization, 3, linked_branch="survey/maps")))

    def branches(moment: Moment) -> Awaitable[Sequence[str]]:
        return items.open_branches(organization.id, organization.project_id, moment=moment)

    assert await as_of(organization, then, branches) == ["survey/codebook"]
    assert await as_of(organization, await position_now(baton, organization), branches) == ["survey/maps"]


async def test_a_plan_reads_as_it_stood_with_the_body_of_its_version_then(
    baton: Any, work: Any, organization: Any
) -> None:
    async def make() -> Plan:
        body = await stored(organization, "body", "# Grid study")
        digest = hashlib.sha256(b"# Grid study").hexdigest()
        plan = Plan(
            uuid.uuid4(),
            organization.id,
            "P-000000000077",
            PlanKind.PLAN,
            organization.project_id,
            None,
            "Grid study",
            body,
            digest,
            T0,
            T0,
            owner_member_id=organization.member_id,
        )
        await plans.add(plan, Revision(plan.id, 1, body, digest, True, body, T0, organization.member_id))
        return plan

    plan = await run(organization, make)
    then = await position_now(baton, organization)

    async def revise() -> None:
        body = await stored(organization, "body", "# Grid study, second round")
        digest = hashlib.sha256(b"# Grid study, second round").hexdigest()
        plan.title, plan.body, plan.sha256, plan.version = "Grid study, second round", body, digest, 2
        await plans.save(plan, based_on=1, revision=Revision(plan.id, 2, body, digest, True, body, T0, None))

    await run(organization, revise)

    async def read(moment: Moment) -> tuple[Plan | None, Plan | None]:
        return (
            await history.plan(organization.id, plan.id, moment=moment),
            await history.plan_by_human_id(organization.id, "P-000000000077", moment=moment),
        )

    by_id, by_human_id = await as_of(organization, then, read)
    assert by_id is not None
    assert (by_id.title, by_id.version, by_id.body.text) == ("Grid study", 1, "# Grid study")
    assert by_id.last_revised_by_member_id == organization.member_id  # the second revision had no member
    assert by_human_id == by_id
    before = await as_of(organization, then - 1, read)
    assert before == (None, None)  # the plan did not exist one position earlier
    now, _ = await as_of(organization, await position_now(baton, organization), read)
    assert now is not None
    assert (now.version, now.body.text) == (2, "# Grid study, second round")


async def test_a_boards_limits_read_as_they_stood_with_the_version_of_then(
    baton: Any, work: Any, organization: Any
) -> None:
    project = (BoardScopeKind.PROJECT, organization.project_id)
    await run(
        organization,
        lambda: limits.replace(
            organization.id, *project, [WipLimit(ItemState.IN_REVIEW, 2), WipLimit(ItemState.IN_PROGRESS, 3)]
        ),
    )
    then = await position_now(baton, organization)
    await run(organization, lambda: limits.replace(organization.id, *project, [WipLimit(ItemState.READY, 9)]))
    found = await as_of(organization, then, lambda m: history.board_limits(organization.id, *project, moment=m))
    now = await as_of(
        organization,
        await position_now(baton, organization),
        lambda m: history.board_limits(organization.id, *project, moment=m),
    )
    assert found == [WipLimit(ItemState.IN_PROGRESS, 3, None, 1), WipLimit(ItemState.IN_REVIEW, 2, None, 1)]
    assert now == [WipLimit(ItemState.READY, 9, None, 2)]
