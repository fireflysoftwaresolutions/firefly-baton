"""The Inbox's lessons ask (D493, console.md D69): while a project has lessons that wait for a person's confirmation,
each person who may confirm them, the project's active contributors and maintainers, has one Inbox item saying
**Confirm {N} agent lessons for {project}**, dated when the earliest of them began to wait. Viewers and auditors,
who may not confirm, are not asked; nobody is asked about an archived project.

The ask follows every change that can move it: a lesson that starts or stops waiting (recorded, confirmed one at a
time or in a batch, retired, superseded, merged, imported), and a change of who holds a role in the project (a team,
visibility or grant change, a person added to a team or given another role in it, a team member removed or made a
viewer, a member's organization role changed, a member deactivated). The changes identity journals with no fact of
their own (``team.member_added``, ``team.role_changed``, ``member.role_changed``) reach it through the journal, in
the unit that wrote them, as the placeholder ask reads its entries. Each such change marks its
project in the open unit of work, and the unit refreshes each marked project once, among its last statements, under
the project's lock (D506): the refresh reads the lessons and the roles as the unit leaves them and has the inbox keep
one item per member, so a replayed change leaves the same items.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from typing import Final

from pyfly.container import Provider, component, service
from pyfly.context.events import app_event_listener

from baton_protocol.ids import encode
from baton_server.identity.domain.events import (
    MemberDeactivated,
    MemberDeactivatedWithoutHandoff,
    TeamMemberLowered,
    TeamMemberRemoved,
)
from baton_server.journal.application.api import Entry, EntryObserver
from baton_server.knowledge.application.ports import (
    AskInbox,
    LessonRepository,
    OrganizationPeople,
    PendingAsks,
    UnitAsks,
)
from baton_server.knowledge.domain.lessons import Lesson
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.portfolio.domain.events import ProjectAccessChanged, ProjectArchived
from baton_server.shared.kernel.principal import OrgRole, ProjectRole
from baton_server.shared.kernel.text import sanitize_inline

LESSONS: Final = "lessons"
"""The inbox ref type of the ask; its ref is ``lessons:<prj_ id>``."""
TEAM_ROLES: Final = frozenset({"team.member_added", "team.role_changed"})
"""A team's entries that give a person a role in the team's projects, or another one."""
ORGANIZATION_ROLE: Final = "member.role_changed"
"""A member's organization role changed: an auditor may confirm no lesson (D98)."""


def ask_ref(project_id: uuid.UUID) -> str:
    return f"{LESSONS}:{encode('prj', project_id)}"


def ask_summary(count: int, project_name: str) -> str:
    """baton's words for the ask: the count with a thousands separator, ``lesson`` for one."""
    noun = "lesson" if count == 1 else "lessons"
    return f"Confirm {count:,} agent {noun} for {sanitize_inline(project_name)}"


@component
@dataclass(slots=True)
class LessonAskDeps:
    lessons: LessonRepository
    portfolio: PortfolioApi
    people: OrganizationPeople
    inbox: AskInbox
    unit: UnitAsks


@service
class LessonAsks:
    def __init__(self, deps: LessonAskDeps) -> None:
        self._d = deps

    def lesson_changed(self, lesson: Lesson, *, waited: bool) -> None:
        """A lesson was written: its project's ask is refreshed when the lesson started or stopped waiting."""
        if lesson.project_id is not None and waited != lesson.awaits_confirmation:
            self.changed(lesson.org_id, [lesson.project_id])

    def changed(self, org_id: uuid.UUID, project_ids: Iterable[uuid.UUID]) -> None:
        """Refresh the asks of these projects once, among the open unit's last statements."""
        marked = {(org_id, project_id) for project_id in project_ids}
        if marked:
            self._d.unit.begin(self._flush).projects.update(marked)

    async def _flush(self, pending: PendingAsks) -> None:
        by_org: defaultdict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
        for org_id, project_id in pending.projects:
            by_org[org_id].add(project_id)
        for org_id in sorted(by_org):
            await self.refresh(org_id, by_org[org_id])

    async def refresh(self, org_id: uuid.UUID, project_ids: Iterable[uuid.UUID]) -> None:
        """Each project's ask as its lessons and roles stand now: kept for who may confirm while lessons wait, ended
        otherwise. The projects' locks come first, all at once, so the counts and the items are read after any
        other unit that changed them has committed."""
        wanted = sorted(set(project_ids))
        if not wanted:
            return
        await self._d.lessons.lock_waiting(org_id, wanted)
        waiting = await self._d.lessons.waiting(org_id, wanted)
        projects = await self._d.portfolio.projects(org_id, list(waiting))
        holders: dict[uuid.UUID, frozenset[uuid.UUID]] = {}
        for project_id in wanted:
            found, project = waiting.get(project_id), projects.get(project_id)
            if found is not None and project is not None and not project.archived:
                holders[project_id] = await self._d.portfolio.members_with_role(
                    org_id, project_id, ProjectRole.CONTRIBUTOR
                )
        named = frozenset(member for found in holders.values() for member in found)
        roles = await self._d.people.roles_of(org_id, named) if named else {}
        for project_id in wanted:
            members = frozenset(
                m for m in holders.get(project_id, ()) if m in roles and roles[m] is not OrgRole.AUDITOR
            )
            found, project = waiting.get(project_id), projects.get(project_id)
            if found is None or project is None or not members:
                await self._d.inbox.end_ask(org_id, ref_type=LESSONS, ref_id=ask_ref(project_id))
                continue
            await self._d.inbox.keep_ask(
                org_id,
                ref_type=LESSONS,
                ref_id=ask_ref(project_id),
                project_id=project_id,
                member_ids=members,
                summary=ask_summary(found.count, project.name),
                since=found.since,
            )

    # -- who holds a role in a project changed -----------------------------------------------------------------------

    @app_event_listener
    async def on_project_access_changed(self, fact: ProjectAccessChanged) -> None:
        """A team, visibility or grant change, a project moved to another team or a grant lowered included."""
        self.changed(fact.org_id, [fact.project_id])

    @app_event_listener
    async def on_project_archived(self, fact: ProjectArchived) -> None:
        self.changed(fact.org_id, [fact.project_id])

    @app_event_listener
    async def on_team_member_removed(self, fact: TeamMemberRemoved) -> None:
        self.changed(fact.org_id, fact.project_ids)

    @app_event_listener
    async def on_team_member_lowered(self, fact: TeamMemberLowered) -> None:
        self.changed(fact.org_id, fact.project_ids)

    @app_event_listener
    async def on_member_deactivated(self, fact: MemberDeactivated) -> None:
        """The projects the member held a role in: a former member is asked nothing."""
        await self._left(fact.org_id, fact.member_id)

    @app_event_listener
    async def on_member_deactivated_without_handoff(self, fact: MemberDeactivatedWithoutHandoff) -> None:
        """Deactivated again after a restore with no successor: asked nothing either."""
        await self._left(fact.org_id, fact.member_id)

    async def _left(self, org_id: uuid.UUID, member_id: uuid.UUID) -> None:
        held = await self._d.portfolio.projects_of_members(org_id, [member_id])
        self.changed(org_id, held.get(member_id, frozenset()))

    async def roles_changed(
        self, org_id: uuid.UUID, *, teams: Collection[uuid.UUID], members: Collection[uuid.UUID]
    ) -> None:
        """People joined ``teams`` or took another role in them, and ``members``' organization roles changed: the
        teams' projects, and the projects where those members hold a role, refresh their asks."""
        projects: set[uuid.UUID] = set()
        for team_id in sorted(set(teams), key=str):
            projects.update(project.id for project in await self._d.portfolio.team_projects(org_id, team_id))
        if members:
            held = await self._d.portfolio.projects_of_members(org_id, sorted(set(members), key=str))
            for found in held.values():
                projects.update(found)
        self.changed(org_id, projects)


@component
class LessonAskEntries(EntryObserver):
    """Identity's entries that change who may confirm a project's lessons without a fact of their own, seen in the
    unit that writes them: a person added to a team or given another role in it, and a member's organization role.
    ``LessonAsks`` is looked up when an entry needs it (it reads the portfolio, which journals)."""

    def __init__(self, asks: Provider[LessonAsks]) -> None:
        self._asks = asks

    async def observe(self, entries: Sequence[Entry]) -> None:
        teams: defaultdict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
        members: defaultdict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
        for entry in entries:
            if entry.subject_type == "team" and entry.type in TEAM_ROLES:
                teams[entry.org_id].add(uuid.UUID(entry.subject_id))
            elif entry.subject_type == "member" and entry.type == ORGANIZATION_ROLE:
                members[entry.org_id].add(uuid.UUID(entry.subject_id))
        for org_id in sorted(teams.keys() | members.keys(), key=str):
            await self._asks.get().roles_changed(org_id, teams=teams[org_id], members=members[org_id])
