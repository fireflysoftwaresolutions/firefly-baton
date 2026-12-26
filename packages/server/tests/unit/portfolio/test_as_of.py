"""Projects and milestones as of a past moment (ADR 0036, R51): the settings and the milestones as they were then,
read by whoever may see the project now; a record that did not exist then answers 404 ``did_not_exist_as_of``."""

import datetime as dt
import uuid

import pytest

from baton_server.journal.application.api import AsOf
from baton_server.portfolio.application.milestones import MilestoneService
from baton_server.portfolio.domain.milestones import MilestoneChanges
from baton_server.portfolio.domain.projects import ProjectChanges
from baton_server.shared.kernel.errors import NotFound, ValidationFailed
from packages.server.tests.unit.portfolio.fakes import MemoryMilestoneHistory, MemoryMilestones, MemoryProjectHistory
from packages.server.tests.unit.portfolio.test_portfolio_services import ANA, BEN, CARL, Harness, principal

THEN = AsOf(3, dt.datetime(2026, 12, 1, 9, 3, tzinfo=dt.UTC), 9)


@pytest.fixture
async def world() -> tuple[Harness, MilestoneService, MemoryProjectHistory, MemoryMilestoneHistory, uuid.UUID]:
    harness = Harness()
    projects = MemoryProjectHistory(harness.projects)
    harness.service.deps.project_history = projects
    milestones = MemoryMilestones()
    past = MemoryMilestoneHistory(milestones)
    service = MilestoneService(
        harness.projects, harness.service.access, harness.journal, harness.clock, milestones=milestones, history=past
    )
    project = await harness.register(visibility="team")
    return harness, service, projects, past, project


async def test_a_project_as_of_a_moment_shows_its_settings_then_to_whoever_sees_it_now(
    world: tuple[Harness, MilestoneService, MemoryProjectHistory, MemoryMilestoneHistory, uuid.UUID],
) -> None:
    harness, _, history, _, project = world
    history.take(3)
    await harness.service.update_project(
        principal(ANA), project, ProjectChanges(time_zone="Europe/Madrid", open_to_take_default=True), based_on=1
    )
    then = await harness.service.project(principal(BEN), project, moment=THEN)
    now = await harness.service.project(principal(BEN), project)
    assert (then.project.time_zone, then.project.open_to_take_default, then.project.version) == (None, False, 1)
    assert (now.project.time_zone, now.project.version) == ("Europe/Madrid", 2)
    with pytest.raises(NotFound) as outsider:
        await harness.service.project(principal(CARL), project, moment=THEN)
    assert "did_not_exist_as_of" not in outsider.value.extensions
    later = await harness.register("acme/refunds")
    with pytest.raises(NotFound) as unknown:
        await harness.service.project(principal(ANA), later, moment=THEN)
    assert unknown.value.extensions["did_not_exist_as_of"] == "2026-12-01T09:03:00.000000Z"


async def test_milestones_as_of_a_moment_are_listed_and_read_as_they_were(
    world: tuple[Harness, MilestoneService, MemoryProjectHistory, MemoryMilestoneHistory, uuid.UUID],
) -> None:
    _, service, _, history, project = world
    created = await service.create(principal(ANA), project, name="Q1 close", due_date=None, description=None)
    history.take(3)
    await service.update(principal(ANA), created.milestone.id, MilestoneChanges(name="Q1 books"), based_on=1)
    added = await service.create(principal(ANA), project, name="Q2 close", due_date=None, description=None)
    listed = await service.list(principal(BEN), project, state=None, limit=None, cursor=None, moment=THEN)
    assert [view.milestone.name for view in listed.items] == ["Q1 close"]
    assert (await service.get(principal(BEN), created.milestone.id, moment=THEN)).milestone.name == "Q1 close"
    with pytest.raises(NotFound) as unknown:
        await service.get(principal(BEN), added.milestone.id, moment=THEN)
    assert "did_not_exist_as_of" in unknown.value.extensions


async def test_without_a_history_read_a_past_moment_is_refused_not_answered_with_the_present() -> None:
    harness = Harness()
    project = await harness.register()
    with pytest.raises(ValidationFailed) as refused:
        await harness.service.project(principal(ANA), project, moment=THEN)
    assert refused.value.extensions["errors"] == [{"pointer": "/query/as_of", "message": "not kept"}]
