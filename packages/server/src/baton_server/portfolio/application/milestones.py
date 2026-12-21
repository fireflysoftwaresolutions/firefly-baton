"""Milestones of projects (R58.5, D142): maintainers and admins create, change, close, cancel and reopen them,
never through a token an agent holds (403 ``person-required``); every reader of the project lists and reads them,
with the counts of their items over the projects the reader may see.

A project's ``next_milestone`` is its next open milestone by due date, then name; the deprecated
``ProjectUpdate.milestone`` finds the open milestone of a name or creates it, as the devkit import does.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from typing import Final

from pyfly.container import service

from baton_server.journal.application.api import Journal
from baton_server.portfolio.application.access import ProjectAccess, require_person
from baton_server.portfolio.application.ports import (
    MilestoneCounts,
    MilestoneProgress,
    MilestoneRepository,
    ProjectRepository,
)
from baton_server.portfolio.domain.milestones import (
    DESCRIPTION_LIMIT,
    PER_PROJECT,
    Milestone,
    MilestoneChanges,
    MilestoneState,
    milestone_name,
)
from baton_server.portfolio.domain.projects import Project
from baton_server.portfolio.domain.values import parse_enum
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import NotFound, ValidationFailed
from baton_server.shared.kernel.events import ChainRef, DomainEvent, TextField
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import Principal, ProjectRole, Scope

MILESTONE_LIMIT: Final = PER_PROJECT


class MilestoneNameTaken(ValidationFailed):
    """Another milestone of the project has this name (compared in NFC, EC-120)."""

    def __init__(self) -> None:
        super().__init__("The project already has a milestone of this name.", errors=[("/name", "already in use")])


@dataclass(frozen=True, slots=True)
class MilestoneView:
    milestone: Milestone
    project_key: str
    counts: MilestoneCounts | None = None


@dataclass(frozen=True, slots=True)
class NoCounts:
    total: int = 0
    done: int = 0
    open_by_state: Mapping[str, int] = field(default_factory=dict[str, int])
    overdue: int = 0


@service
class MilestoneService:
    def __init__(
        self,
        projects: ProjectRepository,
        access: ProjectAccess,
        journal: Journal,
        clock: DatabaseClock,
        milestones: MilestoneRepository | None = None,
        progress: MilestoneProgress | None = None,
    ) -> None:
        self._repository = milestones
        self._projects = projects
        self._access = access
        self._journal = journal
        self._clock = clock
        self._progress = progress

    @property
    def _milestones(self) -> MilestoneRepository:
        """The ``milestones`` repository; optional while the persistence binding lands, so the app starts."""
        if self._repository is None:
            raise LookupError("no MilestoneRepository bean is bound")
        return self._repository

    async def _record(self, principal: Principal, project_id: uuid.UUID, events: list[DomainEvent]) -> None:
        if events:
            await self._journal.record(
                principal.org_id, ChainRef.project(project_id), events, principal.attribution(), project_id=project_id
            )

    async def _description(self, principal: Principal, text: str | None) -> TextField | None:
        if text is None:
            return None
        return await self._journal.store_text(
            principal.org_id, "description", text, author_member_id=principal.member_id, limit=DESCRIPTION_LIMIT
        )

    async def _views(self, principal: Principal, milestones: list[Milestone]) -> list[MilestoneView]:
        projects = {
            p.id: p for p in (await self._projects.many(principal.org_id, {m.project_id for m in milestones})).values()
        }
        counts: Mapping[uuid.UUID, MilestoneCounts] = {}
        if self._progress is not None and milestones:
            counts = await self._progress.milestone_counts(principal, [m.id for m in milestones])
        return [
            MilestoneView(
                m, projects[m.project_id].key if m.project_id in projects else "", counts.get(m.id, NoCounts())
            )
            for m in milestones
        ]

    async def _writable(self, principal: Principal, project_id: uuid.UUID) -> Project:
        project, _ = await self._access.require(principal, project_id, ProjectRole.MAINTAINER, scope=Scope.WORK)
        require_person(principal, console_path=f"/projects/{project.key}/milestones", command="baton milestone")
        project.ensure_writable()
        return project

    async def _milestone(self, principal: Principal, milestone_id: uuid.UUID, role: ProjectRole) -> Milestone:
        milestone = await self._milestones.get(principal.org_id, milestone_id)
        if milestone is None:
            raise NotFound("milestone")
        scope = Scope.READ if role is ProjectRole.VIEWER else Scope.WORK
        await self._access.require(principal, milestone.project_id, role, scope=scope)
        return milestone

    # -- reads ---------------------------------------------------------------------------------------------------

    async def list(
        self,
        principal: Principal,
        project_id: uuid.UUID,
        *,
        state: str | None,
        limit: int | None,
        cursor: str | None,
    ) -> Page[MilestoneView]:
        await self._access.require(principal, project_id, ProjectRole.VIEWER, scope=Scope.READ)
        chosen = parse_enum(MilestoneState, state, "/state") if state is not None else None
        page = await self._milestones.list(principal.org_id, project_id, chosen, PageRequest.of(limit, cursor))
        return Page(await self._views(principal, list(page.items)), page.next_cursor)

    async def get(self, principal: Principal, milestone_id: uuid.UUID) -> MilestoneView:
        milestone = await self._milestone(principal, milestone_id, ProjectRole.VIEWER)
        return (await self._views(principal, [milestone]))[0]

    async def require_milestone(
        self, principal: Principal, milestone_id: uuid.UUID, *, project_id: uuid.UUID
    ) -> Milestone:
        """A milestone an item or a plan names: one of the item's project (422 otherwise)."""
        milestone = await self._milestones.get(principal.org_id, milestone_id)
        if milestone is None or milestone.project_id != project_id:
            raise ValidationFailed("No such milestone in this project.", errors=[("/milestone", "unknown milestone")])
        return milestone

    async def many(self, org_id: uuid.UUID, milestone_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Milestone]:
        return await self._milestones.many(org_id, milestone_ids) if milestone_ids else {}

    async def next_open(self, org_id: uuid.UUID, project_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Milestone]:
        return await self._milestones.next_open(org_id, project_ids) if project_ids else {}

    # -- writes --------------------------------------------------------------------------------------------------

    async def create(
        self,
        principal: Principal,
        project_id: uuid.UUID,
        *,
        name: str,
        due_date: dt.date | None,
        description: str | None,
    ) -> MilestoneView:
        await self._writable(principal, project_id)
        await self._projects.lock(principal.org_id, project_id)
        if await self._milestones.count(principal.org_id, project_id) >= MILESTONE_LIMIT:
            raise ValidationFailed(
                f"A project has at most {MILESTONE_LIMIT} milestones.", errors=[("/name", "too many milestones")]
            )
        if await self._milestones.by_name(principal.org_id, project_id, milestone_name(name)) is not None:
            raise MilestoneNameTaken
        milestone, events = Milestone.create(
            id=uuid7(),
            org_id=principal.org_id,
            project_id=project_id,
            name=name,
            now=await self._clock.now(),
            due_date=due_date,
            description=await self._description(principal, description),
        )
        await self._milestones.add(milestone)
        await self._record(principal, project_id, events)
        return (await self._views(principal, [milestone]))[0]

    async def find_or_create(self, principal: Principal, project_id: uuid.UUID, name: str) -> Milestone:
        """The deprecated ``ProjectUpdate.milestone`` and the devkit import: the open milestone of this name, or a
        new one (ADR 0045 decision 4)."""
        found = await self._milestones.by_name(principal.org_id, project_id, milestone_name(name))
        if found is not None:
            return found
        milestone, events = Milestone.create(
            id=uuid7(), org_id=principal.org_id, project_id=project_id, name=name, now=await self._clock.now()
        )
        await self._milestones.add(milestone)
        await self._record(principal, project_id, events)
        return milestone

    async def update(
        self, principal: Principal, milestone_id: uuid.UUID, changes: MilestoneChanges, *, based_on: int | None
    ) -> MilestoneView:
        milestone = await self._milestone(principal, milestone_id, ProjectRole.MAINTAINER)
        await self._writable(principal, milestone.project_id)
        if changes.name is not None and milestone_name(changes.name) != milestone.name:
            taken = await self._milestones.by_name(principal.org_id, milestone.project_id, milestone_name(changes.name))
            if taken is not None and taken.id != milestone.id:
                raise MilestoneNameTaken
        stored = milestone.version
        events = milestone.change(changes, based_on=based_on)
        if events:
            await self._milestones.save(milestone, based_on=stored)
            await self._record(principal, milestone.project_id, events)
        return (await self._views(principal, [milestone]))[0]

    async def description(self, principal: Principal, text: str | None) -> TextField | None:
        return await self._description(principal, text)

    async def transition(
        self,
        principal: Principal,
        milestone_id: uuid.UUID,
        *,
        event: str,
        reason: str | None,
        based_on: int | None,
    ) -> MilestoneView:
        """Close, cancel or reopen; closing with open items needs a reason that names them (R58.5)."""
        milestone = await self._milestone(principal, milestone_id, ProjectRole.MAINTAINER)
        await self._writable(principal, milestone.project_id)
        open_items: list[str] = []
        if self._progress is not None:
            open_items = list(
                await self._progress.open_milestone_items(principal.org_id, milestone.project_id, milestone.id)
            )
        why = (
            await self._journal.store_text(
                principal.org_id, "reason", reason, author_member_id=principal.member_id, limit=500
            )
            if reason
            else None
        )
        stored = milestone.version
        events = milestone.transition(
            event, reason=why, open_items=open_items, based_on=based_on, now=await self._clock.now()
        )
        await self._milestones.save(milestone, based_on=stored)
        await self._record(principal, milestone.project_id, events)
        return (await self._views(principal, [milestone]))[0]
