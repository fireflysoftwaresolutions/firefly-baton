"""In-memory knowledge ports and doubles of the execution, handoffs and coordination reads."""

from __future__ import annotations

import copy
import datetime as dt
import uuid
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from baton_server.identity.application.api import TeamRoster
from baton_server.knowledge.application.ports import (
    Contribution,
    LessonQuery,
    Listing,
    OpenStep,
    PersonNow,
    SessionFacts,
    WaitingRequest,
)
from baton_server.knowledge.domain.lessons import Lesson, LessonStatus
from baton_server.shared.kernel.errors import NotFound, StaleVersion
from baton_server.shared.kernel.pagination import Cursor, Page, PageRequest, page_of
from baton_server.shared.kernel.principal import Principal
from packages.server.tests.unit.portfolio.fakes import FakeDirectory


class MemoryLessons:
    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, Lesson] = {}
        self.active_reads = 0

    async def get(self, org_id: uuid.UUID, lesson_id: uuid.UUID) -> Lesson | None:
        return copy.deepcopy(self.rows.get(lesson_id))

    async def human_ids(self, org_id: uuid.UUID, lesson_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]:
        return {lesson_id: self.rows[lesson_id].human_id for lesson_id in lesson_ids if lesson_id in self.rows}

    async def get_by_human_id(self, org_id: uuid.UUID, human_id: str) -> Lesson | None:
        return next((copy.deepcopy(x) for x in self.rows.values() if x.human_id == human_id), None)

    async def add(self, lesson: Lesson) -> None:
        self.rows[lesson.id] = copy.deepcopy(lesson)

    async def save(self, lesson: Lesson, *, based_on: int) -> None:
        if self.rows[lesson.id].version != based_on:
            raise StaleVersion(self.rows[lesson.id].version)
        self.rows[lesson.id] = copy.deepcopy(lesson)

    def _matches(self, org_id: uuid.UUID, query: LessonQuery) -> list[Lesson]:
        def keep(x: Lesson) -> bool:
            visible = (
                (x.project_id is None and x.initiative_id is None)
                or x.project_id in query.visible_projects
                or x.initiative_id in query.visible_initiatives
            )
            text = query.text.casefold() if query.text else None
            return (
                x.org_id == org_id
                and visible
                and (query.project_id is None or x.project_id == query.project_id)
                and (query.status is None or x.status is query.status)
                and (query.scope is None or x.scope_kind is query.scope)
                and (text is None or text in x.title.casefold() or text in x.human_id.casefold())
                and (query.shared is None or x.shared is query.shared)
                and (query.recorded_by_member_id is None or x.recorded_by_member_id == query.recorded_by_member_id)
                and (query.recorded_trust is None or x.recorded_trust is query.recorded_trust)
            )

        rows = [copy.deepcopy(x) for x in self.rows.values() if keep(x)]
        rows.sort(key=lambda x: (x.last_seen, x.id), reverse=True)
        return rows

    async def list(self, org_id: uuid.UUID, query: LessonQuery, page: PageRequest) -> Page[Lesson]:
        rows = self._matches(org_id, query)
        if page.after is not None:
            ids = [x.id for x in rows]
            rows = rows[ids.index(page.after.id) + 1 :] if page.after.id is not None and page.after.id in ids else rows
        return page_of(rows[: page.limit + 1], page, lambda x: Cursor((None,), x.id))

    async def count(self, org_id: uuid.UUID, query: LessonQuery) -> int:
        return len(self._matches(org_id, query))

    async def active(
        self, org_id: uuid.UUID, project_ids: Collection[uuid.UUID], initiative_ids: Collection[uuid.UUID]
    ) -> Sequence[Lesson]:
        self.active_reads += 1
        return [
            copy.deepcopy(x)
            for x in self.rows.values()
            if x.status is not LessonStatus.RETIRED
            and (
                (x.project_id is None and x.initiative_id is None)
                or x.project_id in project_ids
                or x.initiative_id in initiative_ids
            )
        ]


class MemoryMarks:
    def __init__(self) -> None:
        self.rows: dict[tuple[uuid.UUID, uuid.UUID], dt.datetime] = {}

    async def recent(
        self, org_id: uuid.UUID, session_id: uuid.UUID, lesson_ids: Collection[uuid.UUID], since: dt.datetime
    ) -> set[uuid.UUID]:
        return {lid for lid in lesson_ids if (session_id, lid) in self.rows and self.rows[(session_id, lid)] > since}

    async def mark(
        self, org_id: uuid.UUID, session_id: uuid.UUID, lesson_ids: Collection[uuid.UUID], at: dt.datetime
    ) -> None:
        for lid in lesson_ids:
            self.rows[(session_id, lid)] = at


class FakeSessions:
    def __init__(self) -> None:
        self.facts: dict[uuid.UUID, SessionFacts] = {}

    async def session_facts(self, principal: Principal, session_id: uuid.UUID) -> SessionFacts:
        facts = self.facts.get(session_id)
        if facts is None or facts.member_id != principal.member_id:
            raise NotFound("session")
        return facts


class FakeBriefingSources:
    """Answers every list with the same records, as the owning contexts would in their REST representation."""

    def __init__(self) -> None:
        self.handoffs: list[Mapping[str, Any]] = []
        self.sessions: list[Mapping[str, Any]] = []
        self.claims: list[Mapping[str, Any]] = []
        self.decisions: list[Mapping[str, Any]] = []

    async def pending_handoffs(self, principal: Principal, project_id: uuid.UUID | None, limit: int) -> Listing:
        return Listing(self.handoffs[:limit], len(self.handoffs))

    async def accepted_handoffs(self, principal: Principal, project_id: uuid.UUID | None, limit: int) -> Listing:
        return Listing([], 0)

    async def live_sessions(
        self, principal: Principal, project_id: uuid.UUID, exclude_session_id: uuid.UUID, limit: int
    ) -> Listing:
        return Listing(self.sessions[:limit], len(self.sessions))

    async def claims_by_others(self, principal: Principal, session_id: uuid.UUID, limit: int) -> Listing:
        return Listing(self.claims[:limit], len(self.claims))

    async def recent_decisions(
        self, principal: Principal, project_id: uuid.UUID, since: dt.datetime, limit: int
    ) -> Listing:
        return Listing(self.decisions[:limit], len(self.decisions))


class FakeTeamSources:
    def __init__(self) -> None:
        self.rows: list[Mapping[str, Any]] = []
        self.lines: list[Mapping[str, Any]] = []
        self.results: list[Contribution] = []
        self.handoffs: list[Contribution] = []
        self.statuses: dict[uuid.UUID, Mapping[str, Any]] = {}
        self.counts: tuple[int, int] = (0, 0)
        self.commits: list[str] = []
        self.places: list[Mapping[str, Any]] = []
        self.asked_projects: list[Collection[uuid.UUID]] = []

    async def who(
        self, principal: Principal, project_ids: Collection[uuid.UUID], member_ids: Collection[uuid.UUID] | None
    ) -> Sequence[Mapping[str, Any]]:
        self.asked_projects.append(list(project_ids))
        return self.rows

    async def session_lines(
        self, principal: Principal, since: dt.datetime, project_ids: Collection[uuid.UUID], member_id: uuid.UUID | None
    ) -> Sequence[Mapping[str, Any]]:
        return self.lines

    async def results_since(
        self, principal: Principal, since: dt.datetime, project_ids: Collection[uuid.UUID], member_id: uuid.UUID | None
    ) -> Sequence[Contribution]:
        return self.results

    async def handoffs_since(
        self, principal: Principal, since: dt.datetime, project_ids: Collection[uuid.UUID], member_id: uuid.UUID | None
    ) -> Sequence[Contribution]:
        return self.handoffs

    async def latest_status(
        self, principal: Principal, project_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, Mapping[str, Any]]:
        return {pid: s for pid, s in self.statuses.items() if pid in project_ids}

    async def last_session_line(
        self, principal: Principal, project_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, Mapping[str, Any]]:
        return {}

    async def live_counts(self, org_id: uuid.UUID, project_id: uuid.UUID) -> tuple[int, int]:
        return self.counts

    async def live_places(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Sequence[Mapping[str, Any]]:
        return self.places

    async def latest_commits(self, org_id: uuid.UUID, project_id: uuid.UUID, limit: int) -> Sequence[str]:
        return self.commits[:limit]


class FakeWorkNow:
    """What people and projects do now, as a test sets it: running steps and agents' live sessions per person,
    claims held, a project's open steps, active runs, live sessions and waiting requests."""

    def __init__(self) -> None:
        self.now: dict[uuid.UUID, PersonNow] = {}
        self.claims: dict[uuid.UUID, int] = {}
        self.steps: list[OpenStep] = []
        self.runs: list[uuid.UUID] = []
        self.sessions = 0
        self.takes: list[WaitingRequest] = []
        self.approvals: list[WaitingRequest] = []

    async def team_now(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, PersonNow]:
        return {member: self.now.get(member, PersonNow()) for member in member_ids}

    async def claims_held(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, int]:
        return {member: self.claims.get(member, 0) for member in member_ids}

    async def open_steps(self, principal: Principal, project_id: uuid.UUID) -> Sequence[OpenStep]:
        return [step for step in self.steps if step.project_id == project_id]

    async def runs_active(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Sequence[uuid.UUID]:
        return list(self.runs)

    async def live_sessions(self, org_id: uuid.UUID, project_id: uuid.UUID) -> int:
        return self.sessions

    async def take_requests_waiting(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Sequence[WaitingRequest]:
        return list(self.takes)

    async def step_approvals_waiting(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Sequence[WaitingRequest]:
        return list(self.approvals)


class RosterDirectory(FakeDirectory):
    """The portfolio's directory double with identity's team roster, as the team view reads it."""

    def __init__(self) -> None:
        super().__init__()
        self.rosters: dict[uuid.UUID, TeamRoster] = {}

    async def team_roster(self, principal: Principal, team_id: uuid.UUID) -> TeamRoster:
        if team_id not in self.rosters:
            raise NotFound("team")
        return self.rosters[team_id]
