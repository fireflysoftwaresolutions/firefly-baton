"""Milestones of projects on the real schema (ADR 0045 decision 4): unique names in a project, versioned saves, a
project's list in pages and its next open milestone by due date, and their items' progress within the visible
projects.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_server.portfolio.adapters.persistence.milestones import SqlMilestones
from baton_server.portfolio.application.milestones import MilestoneNameTaken
from baton_server.portfolio.application.ports import MilestoneRepository
from baton_server.portfolio.domain.milestones import Milestone, MilestoneState
from baton_server.shared.kernel.errors import StaleVersion
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.transactions import TransactionSettings
from packages.server.tests.integration.units import in_unit, slice_of

T0 = dt.datetime(2026, 12, 21, 9, 0, tzinfo=dt.UTC)
milestones = SqlMilestones()


@pytest.fixture
async def context(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, SqlMilestones, pool_size=3) as made:
        yield made


def settings(org: Any) -> TransactionSettings:
    return TransactionSettings(org.id, org.member_id, "milestones")


def milestone(org: Any, number: int, name: str, due: dt.date | None, **changes: Any) -> Milestone:
    return Milestone(
        id=uuid.UUID(int=number, version=4),
        org_id=org.id,
        project_id=org.project_id,
        name=name,
        created_at=T0,
        due_date=due,
        **changes,
    )


async def test_a_projects_milestones_page_by_due_date_with_the_next_open_one_and_unique_names(
    context: Any, organization: Any
) -> None:
    made = [
        milestone(organization, 1, "Someday", None),
        milestone(organization, 2, "Launch", dt.date(2027, 3, 1)),
        milestone(organization, 3, "Beta", dt.date(2027, 2, 1)),
        milestone(organization, 4, "Alpha", dt.date(2027, 1, 1), state=MilestoneState.DONE, closed_at=T0),
    ]

    async def add() -> None:
        for record in made:
            await milestones.add(record)

    await in_unit(settings(organization), add)
    with pytest.raises(MilestoneNameTaken):
        await in_unit(settings(organization), lambda: milestones.add(milestone(organization, 5, "Beta", None)))
    project = organization.project_id
    pages, cursor = [], None
    while True:  # pages of two
        page = await in_unit(
            settings(organization),
            lambda cursor=cursor: milestones.list(organization.id, project, None, PageRequest.of(2, cursor)),
        )
        pages.append([record.name for record in page.items])
        if page.next_cursor is None:
            break
        cursor = page.next_cursor
    opened = await in_unit(
        settings(organization),
        lambda: milestones.list(organization.id, project, MilestoneState.OPEN, PageRequest.of(10, None)),
    )
    beta = await in_unit(settings(organization), lambda: milestones.by_name(organization.id, project, "Beta"))
    following = await in_unit(
        settings(organization), lambda: milestones.next_open(organization.id, [project, uuid.uuid4()])
    )
    count = await in_unit(settings(organization), lambda: milestones.count(organization.id, project))
    assert pages == [["Alpha", "Beta"], ["Launch", "Someday"]]  # by due date, none last
    assert [record.name for record in opened.items] == ["Beta", "Launch", "Someday"]
    assert beta == made[2]
    assert {key: record.name for key, record in following.items()} == {project: "Beta"}
    assert count == 4


async def test_a_milestone_save_checks_its_version_and_its_name(context: Any, organization: Any) -> None:
    first, second = milestone(organization, 1, "Beta", None), milestone(organization, 2, "Launch", None)

    async def add() -> None:
        await milestones.add(first)
        await milestones.add(second)

    await in_unit(settings(organization), add)
    first.due_date, first.version = dt.date(2027, 2, 1), 2
    await in_unit(settings(organization), lambda: milestones.save(first, based_on=1))
    stored = await in_unit(settings(organization), lambda: milestones.get(organization.id, first.id))
    assert stored is not None
    assert (stored.due_date, stored.version) == (dt.date(2027, 2, 1), 2)
    with pytest.raises(StaleVersion):
        await in_unit(settings(organization), lambda: milestones.save(first, based_on=1))
    second.name, second.version = "Beta", 2
    with pytest.raises(MilestoneNameTaken):
        await in_unit(settings(organization), lambda: milestones.save(second, based_on=1))


async def test_a_milestones_progress_counts_its_items_by_state_in_visible_projects(
    baton: Any, context: Any, organization: Any
) -> None:
    beta = milestone(organization, 1, "Beta", None)
    await in_unit(settings(organization), lambda: milestones.add(beta))
    hidden = uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO baton.projects (org_id, id, key, name, team_id) VALUES ($1, $2, $3, 'Hidden', $4)",
            organization.id,
            hidden,
            f"{organization.slug}/hidden",
            organization.team_id,
        )
        for project, state in (
            (organization.project_id, "done"),
            (organization.project_id, "done"),
            (organization.project_id, "in_progress"),
            (hidden, "ready"),
        ):
            item = uuid.uuid4()
            await connection.execute(
                "INSERT INTO baton.work_items (org_id, id, human_id, type, project_id, title, state, milestone_id, "
                "closed_at) VALUES ($1, $2, $3, 'task', $4, 'Item', $5, $6, CASE WHEN $5 = 'done' THEN now() END)",
                organization.id,
                item,
                f"T-{item.hex[:12]}",
                project,
                state,
                beta.id,
            )
    progress = await in_unit(
        settings(organization),
        lambda: milestones.progress(organization.id, [beta.id], visible_projects={organization.project_id}),
    )
    assert progress == {beta.id: {"done": 2, "in_progress": 1}}


async def test_the_port_binds_to_the_repository_and_many_reads_several_milestones_at_once(
    context: ApplicationContext, organization: Any
) -> None:
    assert type(context.get_bean(MilestoneRepository)) is SqlMilestones
    made = [milestone(organization, 41, "Pilot", None), milestone(organization, 42, "Launch", dt.date(2027, 3, 1))]

    async def add() -> None:
        for each in made:
            await milestones.add(each)

    await in_unit(settings(organization), add)
    found = await in_unit(
        settings(organization), lambda: milestones.many(organization.id, [made[0].id, made[1].id, uuid.uuid4()])
    )
    assert {key: value.name for key, value in found.items()} == {made[0].id: "Pilot", made[1].id: "Launch"}
    assert await in_unit(settings(organization), lambda: milestones.many(organization.id, [])) == {}
