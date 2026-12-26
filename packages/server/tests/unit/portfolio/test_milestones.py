"""Milestones and project management (ADR 0045 decisions 4 to 6, R58): names unique after NFC, closing with open
items needs a reason naming them, the next open milestone, person-only writes, a project's time zone for due dates,
and archiving refused while work is in flight."""

import dataclasses
import datetime as dt
import uuid
from collections.abc import Collection, Mapping, Sequence

import pytest

from baton_protocol.problems import ProblemType
from baton_server.journal.application.api import AsOf
from baton_server.portfolio.application.milestones import MilestoneNameTaken, MilestoneService
from baton_server.portfolio.application.ports import Blocking
from baton_server.portfolio.domain.milestones import MilestoneChanges, MilestoneState
from baton_server.portfolio.domain.projects import ProjectChanges, due_cutoff, is_overdue
from baton_server.shared.kernel.errors import (
    Conflict,
    Forbidden,
    PersonRequired,
    TransitionNotAllowed,
    ValidationFailed,
)
from baton_server.shared.kernel.principal import Principal
from packages.server.tests.unit.portfolio.fakes import MemoryMilestones
from packages.server.tests.unit.portfolio.test_portfolio_services import ANA, BEN, ORG, Harness, principal

WHY = "the study is published and nothing is left open"


@dataclasses.dataclass(frozen=True)
class Counts:
    total: int = 0
    done: int = 0
    open_by_state: Mapping[str, int] = dataclasses.field(default_factory=dict)
    overdue: int = 0


class Progress:
    """The work context's items of milestones, as a test sets them."""

    def __init__(self) -> None:
        self.open: dict[uuid.UUID, list[str]] = {}
        self.counts: dict[uuid.UUID, Counts] = {}
        self.past: dict[int, dict[uuid.UUID, Counts]] = {}

    async def milestone_counts(
        self, principal: Principal, milestone_ids: Collection[uuid.UUID], *, moment: AsOf | None = None
    ) -> Mapping[uuid.UUID, Counts]:
        counts = self.counts if moment is None else self.past.get(moment.position, {})
        return {m: counts[m] for m in milestone_ids if m in counts}

    async def open_milestone_items(
        self, org_id: uuid.UUID, project_id: uuid.UUID, milestone_id: uuid.UUID
    ) -> Sequence[str]:
        return self.open.get(milestone_id, [])


def agent(member: uuid.UUID) -> Principal:
    """A token an agent holds (a session token): never a project or milestone write (ADR 0045)."""
    return dataclasses.replace(principal(member), console_session_id=None, token_kind=SESSION, agent_id=uuid.uuid4())


SESSION = "session"  # the kind of an agent session's token


@pytest.fixture
async def setup() -> tuple[Harness, MilestoneService, Progress, uuid.UUID]:
    harness = Harness()
    progress = Progress()
    service = MilestoneService(
        harness.projects,
        harness.service.access,
        harness.journal,
        harness.clock,
        milestones=MemoryMilestones(),
        progress=progress,
    )
    project = await harness.register()
    return harness, service, progress, project


async def test_a_milestone_name_is_unique_in_its_project_after_nfc(
    setup: tuple[Harness, MilestoneService, Progress, uuid.UUID],
) -> None:
    harness, service, _, project = setup
    created = await service.create(principal(ANA), project, name="Café launch", due_date=None, description=None)
    assert created.milestone.name == "Café launch"
    with pytest.raises(MilestoneNameTaken):
        await service.create(principal(ANA), project, name="Café  launch", due_date=None, description=None)
    assert [e.payload["name"] for e in harness.entries("milestone.created")] == ["Café launch"]


async def test_closing_with_open_items_needs_a_reason_naming_them(
    setup: tuple[Harness, MilestoneService, Progress, uuid.UUID],
) -> None:
    _, service, progress, project = setup
    view = await service.create(
        principal(ANA), project, name="Q1 close", due_date=dt.date(2027, 3, 31), description=None
    )
    progress.open[view.milestone.id] = ["T-ihu5cyodam75"]
    with pytest.raises(ValidationFailed) as unnamed:
        await service.transition(
            principal(ANA), view.milestone.id, event="close", reason="closing it now anyway", based_on=1
        )
    assert unnamed.value.slug is ProblemType.REASON_REQUIRED
    closed = await service.transition(
        principal(ANA), view.milestone.id, event="close", reason="T-ihu5cyodam75 moves to Q2", based_on=1
    )
    assert (closed.milestone.state, closed.milestone.closed_at is not None) == (MilestoneState.DONE, True)
    with pytest.raises(TransitionNotAllowed):
        await service.transition(principal(ANA), view.milestone.id, event="close", reason=None, based_on=2)
    with pytest.raises(ValidationFailed):
        await service.transition(principal(ANA), view.milestone.id, event="reopen", reason=None, based_on=2)


async def test_the_next_milestone_is_the_next_open_one_by_due_date_then_name(
    setup: tuple[Harness, MilestoneService, Progress, uuid.UUID],
) -> None:
    _, service, _, project = setup
    later = await service.create(principal(ANA), project, name="Beta", due_date=dt.date(2027, 6, 1), description=None)
    sooner = await service.create(principal(ANA), project, name="Alpha", due_date=dt.date(2027, 2, 1), description=None)
    assert (await service.next_open(ORG, [project]))[project].id == sooner.milestone.id
    await service.transition(
        principal(ANA), sooner.milestone.id, event="cancel", reason="merged into the beta", based_on=1
    )
    assert (await service.next_open(ORG, [project]))[project].id == later.milestone.id


async def test_only_maintainers_as_people_write_milestones(
    setup: tuple[Harness, MilestoneService, Progress, uuid.UUID],
) -> None:
    _, service, _, project = setup
    with pytest.raises(PersonRequired) as refused:
        await service.create(agent(ANA), project, name="Q1 close", due_date=None, description=None)
    # the console's milestones page of the project (console/projects/console/src/app/app.routes.ts)
    assert refused.value.extensions["how"] == {
        "console_path": "/projects/acme/payments/work/milestones",
        "command": "baton milestone",
    }
    with pytest.raises(Forbidden):
        await service.create(principal(BEN), project, name="Q1 close", due_date=None, description=None)
    view = await service.create(principal(ANA), project, name="Q1 close", due_date=None, description=None)
    renamed = await service.update(principal(ANA), view.milestone.id, MilestoneChanges(name="Q1 books"), based_on=1)
    assert (renamed.milestone.name, renamed.milestone.version) == ("Q1 books", 2)


async def test_project_settings_keep_the_previous_values_and_need_a_person(
    setup: tuple[Harness, MilestoneService, Progress, uuid.UUID],
) -> None:
    harness, _, _, project = setup
    view = await harness.service.update_project(
        principal(ANA), project, ProjectChanges(time_zone="Europe/Madrid", open_to_take_default=True), based_on=1
    )
    assert (view.project.time_zone, view.project.open_to_take_default) == ("Europe/Madrid", True)
    [changed] = harness.entries("project.changed")
    assert changed.payload["previous"] == {"time_zone": None, "open_to_take_default": False}
    with pytest.raises(ValidationFailed):
        await harness.service.update_project(
            principal(ANA), project, ProjectChanges(time_zone="Mars/Olympus"), based_on=2
        )
    with pytest.raises(PersonRequired):
        await harness.service.update_project(agent(ANA), project, ProjectChanges(priority="high"), based_on=2)


def test_a_due_date_falls_due_at_midnight_of_the_next_day_in_the_projects_time_zone() -> None:
    """AC-322 (in part: not overdue at 23:30 Madrid): A due date falls due in the project's time zone."""
    due = dt.date(2027, 1, 15)
    assert due_cutoff(due, "Europe/Madrid") == dt.datetime(2027, 1, 15, 23, 0, tzinfo=dt.UTC)
    late_utc = dt.datetime(2027, 1, 15, 23, 30, tzinfo=dt.UTC)
    assert is_overdue(due, open=True, now=late_utc, time_zone="Europe/Madrid") is True
    assert is_overdue(due, open=True, now=late_utc, time_zone=None) is False
    assert is_overdue(due, open=False, now=late_utc, time_zone="Europe/Madrid") is False


async def test_archiving_with_work_in_flight_answers_409_naming_it_and_changes_nothing(
    setup: tuple[Harness, MilestoneService, Progress, uuid.UUID],
) -> None:
    """AC-320 (in part: take request withdrawn, read-only board): A project with work in flight is not archived."""
    harness, _, _, project = setup
    claim, run = uuid.uuid4(), uuid.uuid4()

    class Busy:
        async def blocking(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Blocking:
            return Blocking(claims=(claim,), locks=("T-ihu5cyodam75",), runs=(run,))

    harness.service.deps.in_flight = Busy()
    with pytest.raises(Conflict) as busy:
        await harness.service.archive_project(principal(ANA), project, WHY)
    assert busy.value.slug is ProblemType.WORK_IN_FLIGHT
    assert busy.value.extensions["blocking"]["locks"] == ["T-ihu5cyodam75"]
    assert (await harness.service.project(principal(ANA), project)).project.archived is False
    harness.service.deps.in_flight = None
    with pytest.raises(PersonRequired):
        await harness.service.archive_project(agent(ANA), project, WHY)
    archived = await harness.service.archive_project(principal(ANA), project, WHY)
    assert archived.project.archived_from_status is not None
    assert harness.entries("project.archived")[-1].payload == {"from_status": "active"}
