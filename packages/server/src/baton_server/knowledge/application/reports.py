"""Team views and reports (R31): who works on what now, the standup since a time, the report over N days, the
overview, each as data and as Markdown for a handoff note (R31.5).

Every view reads only what the reader may see (C-SN-03): projects come from the portfolio's visible set, sessions
and lines from the execution context filtered by it, items and their transitions from the work context and the
journal.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pyfly.container import service

from baton_protocol.ids import decode, encode, is_typeid
from baton_server.identity.application.api import RosterRow
from baton_server.journal.application.api import AsOf, EntryQuery, Journal
from baton_server.knowledge.application.lessons import require_scope
from baton_server.knowledge.application.ports import (
    Contribution,
    Directory,
    JournalCoverage,
    OpenStep,
    PersonNow,
    TeamViewSources,
    WorkNowSources,
)
from baton_server.portfolio.application.api import PortfolioApi, ProjectInfo
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import NotFound, ValidationFailed
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import Principal, ProjectRole, Scope
from baton_server.shared.kernel.text import sanitize_inline, sanitize_slot
from baton_server.shared.kernel.work_units import RunItem
from baton_server.work.application.api import WorkApi

TRANSITION_PAGE: Final = 500
MAX_DAYS: Final = 90
TITLE_LIMIT: Final = 200


def _named(title: str | None) -> str | None:
    """A title people wrote, as a standup names it: through ``sanitize_slot``, ``sanitize_inline``'s removals and
    escape, cut to 200 characters."""
    return sanitize_slot(title, TITLE_LIMIT) if title is not None else None


@dataclass(frozen=True, slots=True)
class Person:
    id: uuid.UUID
    display_name: str
    former: bool = False


@dataclass(frozen=True, slots=True)
class WhoReport:
    generated_at: dt.datetime
    rows: Sequence[Mapping[str, Any]]


@dataclass(slots=True)
class StandupEntry:
    member: Person | None
    project_id: uuid.UUID | None
    closed: list[str] = field(default_factory=list[str])
    started: list[str] = field(default_factory=list[str])
    blocked: list[str] = field(default_factory=list[str])
    results: list[uuid.UUID] = field(default_factory=list[uuid.UUID])
    handoffs: list[uuid.UUID] = field(default_factory=list[uuid.UUID])
    session_lines: list[Mapping[str, Any]] = field(default_factory=list[Mapping[str, Any]])


@dataclass(frozen=True, slots=True)
class TeamName:
    id: uuid.UUID
    name: str


@dataclass(frozen=True, slots=True)
class StandupTitle:
    """One id of a standup as its reader sees it (``StandupTitle``): its kind, its title, and the facts a standup
    line shows beside it; the fields of the other kinds stay None."""

    kind: str
    title: str | None
    item_type: str | None = None
    item_state: str | None = None
    result_kind: str | None = None
    handoff_state: str | None = None
    sender: Person | None = None
    receiver: Person | None = None
    receiver_team: TeamName | None = None


@dataclass(frozen=True, slots=True)
class StandupReport:
    since: dt.datetime
    time_zone: str
    entries: list[StandupEntry]
    titles: dict[str, StandupTitle] = field(default_factory=dict[str, StandupTitle])


@dataclass(frozen=True, slots=True)
class ProjectReport:
    project_id: uuid.UUID | None
    initiative_id: uuid.UUID | None
    days: int
    health: str
    health_reason: str
    progress: dict[str, int]
    done: list[str]
    in_progress: list[str]
    next: list[str]
    blockers: list[str]
    risks: list[Any]
    team: list[Person]
    coverage: JournalCoverage
    """The journal coverage of the window's commits (R13.7, R34.5, ADR 0057)."""
    handoffs: int
    """The window's handoffs the reader may see, as the standup lists them (R31.2, ADR 0029)."""


@dataclass(frozen=True, slots=True)
class OverviewRow:
    project: ProjectInfo
    now_count: int
    latest_status: Mapping[str, Any] | None
    last_session: Mapping[str, Any] | None


@dataclass(frozen=True, slots=True)
class OverviewInitiative:
    id: uuid.UUID
    slug: str
    name: str
    status: str


@dataclass(frozen=True, slots=True)
class OverviewReport:
    projects: list[OverviewRow]
    initiatives: list[OverviewInitiative]


@dataclass(frozen=True, slots=True)
class TeamRow:
    """One person of the team view: identity's row, and what the work contexts count for this reader."""

    roster: RosterRow
    load: int
    items_in_progress: list[str]
    now: PersonNow
    claims_held: int


@dataclass(frozen=True, slots=True)
class TeamReport:
    team_id: uuid.UUID
    name: str
    rows: list[TeamRow]


@dataclass(frozen=True, slots=True)
class PersonItems:
    member_id: uuid.UUID
    items: int
    agents: dict[uuid.UUID, int]


@dataclass(frozen=True, slots=True)
class ProjectOverview:
    project: ProjectInfo
    health: str
    health_reason: str
    time_zone: str
    milestones: Sequence[Mapping[str, Any]]
    open_by_state: dict[str, int]
    open_by_person: list[PersonItems]
    unassigned_items: int
    unassigned_steps: int
    overdue_items: int
    blocked_items: int
    over_limit_columns: Sequence[Mapping[str, Any]]
    take_requests_waiting: list[tuple[uuid.UUID, int]]
    step_approvals_waiting: list[tuple[uuid.UUID, int]]
    runs_active: list[uuid.UUID]
    needs_new_responsible: Sequence[Mapping[str, Any]]
    """``WorkUnit`` bodies of items; the steps are in ``steps_needing``."""
    steps_needing: list[OpenStep]
    step_items: Mapping[uuid.UUID, RunItem]
    """The items the runs of ``steps_needing`` serve, by id, for those the reader may see (D580)."""
    live_sessions: int
    latest_status: Mapping[str, Any] | None
    names: dict[uuid.UUID, str]


OVERVIEW_DAYS: Final = 7
"""The health of the overview counts what was done in the last week."""


def reader_zone(name: str | None) -> ZoneInfo:
    """The reader's IANA time zone, in which a standup shows its times with the zone named (EC-33); UTC when the
    reader names none."""
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError, OSError) as error:  # OSError: a name too long for a file name
        raise ValidationFailed(
            f"{sanitize_inline(name or '', 80)} is not an IANA time zone.", errors=[("/tz", "unknown time zone")]
        ) from error


def _hours(since: dt.datetime, now: dt.datetime) -> int:
    return max(0, int((now - since).total_seconds() // 3600))


def health_of(*, overdue: int, blocked: int, in_progress: int, done: int, open_risks: int) -> tuple[str, str]:
    """off track: overdue open items, or more blocked than moving; at risk: anything blocked, an open high risk, or
    work in progress with nothing finished in the window; on track otherwise."""
    if overdue or (blocked and blocked > in_progress):
        return "off_track", f"{overdue} overdue open items and {blocked} blocked against {in_progress} in progress."
    if blocked or open_risks or (in_progress and not done):
        return "at_risk", f"{blocked} blocked, {open_risks} open high risks, {done} done in the period."
    return "on_track", f"{done} done in the period, {in_progress} in progress, nothing blocked."


@service
class ReportService:
    def __init__(
        self,
        *,
        portfolio: PortfolioApi,
        work: WorkApi,
        sources: TeamViewSources,
        journal: Journal,
        directory: Directory,
        clock: DatabaseClock,
        now: WorkNowSources,
    ) -> None:
        self._portfolio = portfolio
        self._work = work
        self._sources = sources
        self._journal = journal
        self._directory = directory
        self._clock = clock
        self._now = now

    async def _people(self, org_id: uuid.UUID, ids: set[uuid.UUID]) -> dict[uuid.UUID, Person]:
        found = await self._directory.members(org_id, ids)
        return {m.id: Person(m.id, m.display_name, m.former) for m in found.values()}

    async def _scope(
        self, principal: Principal, project_id: uuid.UUID | None, *, moment: AsOf | None
    ) -> list[uuid.UUID]:
        """The projects a report reads: every project the reader may see, or the one it names (404 when hidden). As
        of ``moment``, a named project created after it answers 404 ``did_not_exist_as_of``, as the note and the
        initiative report do; who may see it is decided now, so a hidden project answers the plain 404 first."""
        visible = await self._portfolio.visible_projects(principal)
        if project_id is None:
            return sorted(visible)
        if project_id not in visible:
            raise NotFound("project")
        if moment is not None and project_id not in await self._portfolio.projects(
            principal.org_id, [project_id], moment=moment
        ):
            raise NotFound.did_not_exist("project", moment.committed_at)
        return [project_id]

    async def who(
        self,
        principal: Principal,
        *,
        project_id: uuid.UUID | None,
        team_id: uuid.UUID | None,
        claims_per_session: int | None = None,
        listed_bytes: int | None = None,
        measure: Callable[[Any], int] | None = None,
        moment: AsOf | None = None,
    ) -> WhoReport:
        """Every live session the reader may see, with its step and claims (R31.1): every claim, or each session's
        newest ``claims_per_session``, read only as far as an answer of ``listed_bytes`` can list them, each session's
        entry counted by ``measure``. As of ``moment`` (ADR 0036), the sessions live then with the claims they held
        then, generated at its commit time; who may see them, and the team's members, are read as they are now."""
        require_scope(principal, Scope.READ)
        projects = await self._scope(principal, project_id, moment=moment)
        members = list(await self._directory.team_members(principal.org_id, team_id)) if team_id else None
        if claims_per_session is None:
            rows = await self._sources.who(principal, projects, members, moment=moment)
        else:
            rows = await self._sources.who(
                principal,
                projects,
                members,
                claims_per_session=claims_per_session,
                listed_bytes=listed_bytes,
                measure=measure,
                moment=moment,
            )
        return WhoReport(moment.committed_at if moment is not None else await self._clock.now(), rows)

    async def _transitions(
        self,
        principal: Principal,
        project_ids: Sequence[uuid.UUID],
        since: dt.datetime,
        member_id: uuid.UUID | None,
        moment: AsOf | None = None,
        *,
        team: frozenset[uuid.UUID] | None = None,
    ) -> list[Any]:
        """The items' transitions since ``since``, ``member_id``'s or the ``team``'s alone when one is given, left out
        of each project's page by the query, never after it; as of ``moment``, those committed by then."""
        found: list[Any] = []
        for project_id in project_ids:
            page = await self._journal.entries(
                principal.org_id,
                EntryQuery(
                    project_id=project_id,
                    member_id=member_id,
                    member_ids=team,
                    type_prefixes=("item.transitioned",),
                    since=since,
                ),
                PageRequest(limit=TRANSITION_PAGE),
                position=moment.position if moment is not None else None,
            )
            found.extend(e for e in page.items if e.type == "item.transitioned" and e.recorded_at >= since)
        return found

    async def standup(
        self,
        principal: Principal,
        *,
        since: dt.datetime,
        project_id: uuid.UUID | None,
        member_id: uuid.UUID | None,
        time_zone: str | None,
        team_id: uuid.UUID | None = None,
        moment: AsOf | None = None,
    ) -> StandupReport:
        """What happened since a time, per member and project (R31.2); as of ``moment`` (ADR 0036), what happened
        from that time up to the moment. With ``team_id``, only what the team's members did, as the team is now:
        work with no person named is left out. The transitions and results are read for the team alone, so other
        people's work cannot fill their caps and leave the team's out."""
        require_scope(principal, Scope.READ)
        if since.tzinfo is None:
            raise ValidationFailed("since carries a time zone.", errors=[("/since", "no time zone")])
        zone = reader_zone(time_zone)
        projects = await self._scope(principal, project_id, moment=moment)
        team = frozenset(await self._directory.team_members(principal.org_id, team_id)) if team_id else None
        entries: dict[tuple[uuid.UUID | None, uuid.UUID | None], StandupEntry] = {}

        def kept(member: uuid.UUID | None) -> bool:
            return team is None or member in team

        def entry(member: uuid.UUID | None, project: uuid.UUID | None) -> StandupEntry:
            return entries.setdefault((member, project), StandupEntry(None, project))

        transitions = await self._transitions(principal, projects, since, member_id, moment, team=team)
        items = await self._work.summaries(principal.org_id, {uuid.UUID(t.subject_id) for t in transitions})
        for transition in transitions:
            item = items.get(uuid.UUID(transition.subject_id))
            if item is None:
                continue
            row = entry(transition.attribution.member_id, transition.project_id)
            to = transition.payload.get("to")
            target = (
                row.closed
                if to == "done"
                else row.started
                if transition.payload.get("event") == "start"
                else (row.blocked if to == "blocked" else None)
            )
            if target is not None and item.human_id not in target:
                target.append(item.human_id)
        results = await self._sources.results_since(
            principal, since, projects, member_id, member_ids=team, moment=moment
        )
        for result in results:
            entry(result.member_id, result.project_id).results.append(result.id)
        handoffs = await self._sources.handoffs_since(principal, since, projects, member_id, moment=moment)
        handoffs = [handoff for handoff in handoffs if kept(handoff.member_id)]
        for handoff in handoffs:
            entry(handoff.member_id, handoff.project_id).handoffs.append(handoff.id)
        for line in await self._sources.session_lines(principal, since, projects, member_id, moment=moment):
            member_ref = cast("Mapping[str, Any]", line.get("attribution", {})).get("member")
            member = _member_uuid(member_ref)
            if not kept(member):
                continue
            project = _project_uuid(line.get("project"))
            entry(member, project).session_lines.append(line)
        people = await self._people(principal.org_id, {m for m, _ in entries if m is not None})
        for (member, _), row in entries.items():
            row.member = people.get(member) if member else None
        ordered = sorted(entries.values(), key=lambda r: (r.member.display_name if r.member else "", str(r.project_id)))
        titles = await self._standup_titles(principal, ordered, results, handoffs, moment)
        return StandupReport(since.astimezone(zone), zone.key, ordered, titles)

    async def _standup_titles(
        self,
        principal: Principal,
        entries: Sequence[StandupEntry],
        results: Sequence[Contribution],
        handoffs: Sequence[Contribution],
        moment: AsOf | None,
    ) -> dict[str, StandupTitle]:
        """Each item, result and handoff id the entries name, to what the reader sees for it (``titles``): an item
        the reader may read now, by ``getItem``'s rule, as it stood at ``moment``; a result or a handoff because the
        report lists it, a handoff named by the first item it carries that the reader may read. One read per kind."""
        listed = [ref for row in entries for ref in (*row.closed, *row.started, *row.blocked)]
        carried_ids = {item for handoff in handoffs for item in handoff.item_ids}
        human = await self._work.summaries(principal.org_id, carried_ids) if carried_ids else {}
        carried = {h.id: [human[i].human_id for i in h.item_ids if i in human] for h in handoffs}
        refs = [*listed, *(ref for refs in carried.values() for ref in refs)]
        names = await self._work.item_names(principal, list(dict.fromkeys(refs)), moment=moment)
        parties = {m for h in handoffs for m in (h.sender_id, h.receiver_id) if m is not None}
        people = await self._people(principal.org_id, parties) if parties else {}
        team_ids = {h.receiver_team_id for h in handoffs if h.receiver_team_id is not None}
        teams = await self._directory.team_names(principal.org_id, team_ids) if team_ids else {}
        titles: dict[str, StandupTitle] = {}
        for ref in listed:
            if ref in names:
                name = names[ref]
                titles[ref] = StandupTitle("item", _named(name.title), item_type=name.type, item_state=name.state.value)
        for result in results:
            titles[encode("res", result.id)] = StandupTitle("result", _named(result.title), result_kind=result.kind)
        for handoff in handoffs:
            first = next((names[ref].title for ref in carried[handoff.id] if ref in names), None)
            team = handoff.receiver_team_id
            titles[encode("hof", handoff.id)] = StandupTitle(
                "handoff",
                _named(first),
                handoff_state=handoff.state,
                sender=people.get(handoff.sender_id) if handoff.sender_id is not None else None,
                receiver=people.get(handoff.receiver_id) if handoff.receiver_id is not None else None,
                receiver_team=TeamName(team, teams[team]) if team is not None and team in teams else None,
            )
        return titles

    async def project_report(
        self,
        principal: Principal,
        *,
        project_id: uuid.UUID | None,
        initiative_id: uuid.UUID | None,
        days: int,
        moment: AsOf | None = None,
    ) -> ProjectReport:
        """Health with its reason, progress, done, in progress, next, blockers, risks, team and the count of handoffs
        over N days (R31.3, AC-114): the handoffs proposed or decided in the window that the standup lists the reader,
        so the count names no handoff the reader may not see (ADR 0029). As of ``moment`` (ADR 0036), the N days up
        to the moment's commit time, with the items, the initiative's projects, its risks and the handoffs as they
        stood then; who may see them is read as it is now."""
        require_scope(principal, Scope.READ)
        if not 1 <= days <= MAX_DAYS:
            raise ValidationFailed("days is 1 to 90.", errors=[("/days", "range")])
        if (project_id is None) == (initiative_id is None):
            raise ValidationFailed("Report on one project or one initiative.", errors=[("/project", "one scope")])
        risks: list[Any] = []
        if initiative_id is not None:
            members, found = await self._portfolio.initiative_scope(principal, initiative_id, moment=moment)
            visible = await self._portfolio.visible_projects(principal)
            projects = sorted(p for p in members if p in visible)
            risks = list(found)
        else:
            projects = await self._scope(principal, project_id, moment=moment)
        now = moment.committed_at if moment is not None else await self._clock.now()
        since = now - dt.timedelta(days=days)
        transitions = await self._transitions(principal, projects, since, None, moment)
        done_ids = {uuid.UUID(t.subject_id) for t in transitions if t.payload.get("to") == "done"}
        listing = await self._work.open_items(principal, projects, initiative_id=initiative_id, moment=moment)
        done = sorted(s.human_id for s in (await self._work.summaries(principal.org_id, done_ids)).values())
        in_progress = sorted(i.human_id for i in listing if i.state.value in ("in_progress", "in_review"))
        blockers = sorted(i.human_id for i in listing if i.state.value == "blocked")
        upcoming = [i for i in listing if i.state.value == "ready"]
        upcoming.sort(
            key=lambda i: (
                {"now": 0, "next": 1, "later": 2}[i.bucket.value],
                {"high": 0, "normal": 1, "low": 2}[i.priority.value],
            )
        )
        overdue = len([i for i in listing if i.due_date is not None and i.due_date < now.date()])
        open_risks = len([r for r in risks if r.status.value == "open" and r.impact.value == "high"])
        health, reason = health_of(
            overdue=overdue, blocked=len(blockers), in_progress=len(in_progress), done=len(done), open_risks=open_risks
        )
        team_ids = {t.attribution.member_id for t in transitions if t.attribution.member_id is not None}
        people = await self._people(principal.org_id, team_ids)
        coverage = await self._sources.journal_coverage(principal, since, projects, moment=moment)
        handoffs = await self._sources.handoffs_since(principal, since, projects, None, moment=moment)
        return ProjectReport(
            project_id,
            initiative_id,
            days,
            health,
            reason,
            {"done": len(done), "open": len(listing), "in_progress": len(in_progress), "blocked": len(blockers)},
            done,
            in_progress,
            [i.human_id for i in upcoming[:10]],
            blockers,
            [r for r in risks if r.status.value == "open"],
            sorted(people.values(), key=lambda p: p.display_name),
            coverage,
            len(handoffs),
        )

    async def team(self, principal: Principal, team_id: uuid.UUID) -> TeamReport:
        """The team view (R31.6): each person in name order, never by load (R36.2), with their agents at work in
        the team's projects and their live sessions, the availability this reader may see (D152), their load and
        items in progress over the projects the reader may see, their running steps and how many claims they hold.
        No measured time."""
        require_scope(principal, Scope.READ)
        roster = await self._directory.team_roster(principal, team_id)
        people = [row.member.id for row in roster.rows]
        at_work = await self._agents_at_work(
            principal, roster.team_id, people, [a.id for r in roster.rows for a in r.agents]
        )
        loads = await self._work.load(principal, people)
        progress = await self._work.in_progress_of(principal, people)
        now = await self._now.team_now(principal.org_id, people) if people else {}
        claims = await self._now.claims_held(principal.org_id, people) if people else {}
        rows = [
            TeamRow(
                dataclasses.replace(row, agents=tuple(agent for agent in row.agents if agent.id in at_work)),
                (loads[m].items + loads[m].steps) if (m := row.member.id) in loads else 0,
                progress.get(m, []),
                now.get(m, PersonNow()),
                claims.get(m, 0),
            )
            for row in roster.rows
        ]
        return TeamReport(roster.team_id, roster.name, rows)

    async def _agents_at_work(
        self,
        principal: Principal,
        team_id: uuid.UUID,
        member_ids: Sequence[uuid.UUID],
        agent_ids: Sequence[uuid.UUID],
    ) -> frozenset[uuid.UUID]:
        """The team's agents a team's page lists and counts (R46.9, D530): those that ran a session in, or are
        responsible for an open item or step of, one of the team's projects, over the projects this reader may see
        (M3228)."""
        if not agent_ids:
            return frozenset()
        visible = await self._portfolio.visible_projects(principal)
        projects = [p.id for p in await self._portfolio.team_projects(principal.org_id, team_id) if p.id in visible]
        if not projects:
            return frozenset()
        working = await self._now.agents_at_work(principal.org_id, agent_ids, projects)
        holding = await self._work.agents_responsible(principal.org_id, member_ids, projects)
        return working | (holding & frozenset(agent_ids))

    async def project_overview(self, principal: Principal, project_id: uuid.UUID) -> ProjectOverview:
        """The overview a lead reads (R31.7, R58.9): health over the last week, the open milestones, open work by
        state and by person, what nobody holds, what is overdue or blocked, the board's columns over their limit,
        the take requests and step approvals waiting with their age, the active runs, the work whose responsible
        is deactivated or away (EC-112), the live sessions and the latest status. Counts cover what the reader
        may see."""
        require_scope(principal, Scope.READ)
        info = await self._portfolio.require_project(principal, project_id, ProjectRole.VIEWER)
        org_id = principal.org_id
        now = await self._clock.now()
        week = await self.project_report(principal, project_id=project_id, initiative_id=None, days=OVERVIEW_DAYS)
        listing = await self._work.open_items(principal, [project_id])
        by_state: dict[str, int] = {}
        people: dict[uuid.UUID, PersonItems] = {}
        for item in listing:
            by_state[item.state.value] = by_state.get(item.state.value, 0) + 1
            person = item.assignee_member_id
            if person is None or item.assignee_team_id is not None:
                continue
            row = people.setdefault(person, PersonItems(person, 0, {}))
            people[person] = PersonItems(person, row.items + 1, row.agents)
            if item.assignee_agent_id is not None:
                row.agents[item.assignee_agent_id] = row.agents.get(item.assignee_agent_id, 0) + 1
        steps = await self._now.open_steps(principal, project_id)
        holders = set(people) | {s.responsible.member_id for s in steps if s.responsible and s.responsible.member_id}
        facts = await self._directory.work_facts(org_id, holders)
        known = await self._directory.members(org_id, holders)
        unable = {m for m in holders if m not in facts or (m in known and known[m].former)}
        unable |= {m for m, f in facts.items() if f.availability.away}
        stranded = [i for i in listing if i.assignee_member_id in unable and i.assignee_team_id is None]
        names = {m: summary.display_name for m, summary in known.items()}
        needing = [s for s in steps if s.responsible is not None and s.responsible.member_id in unable]
        zones = await self._portfolio.project_time_zones(org_id, [project_id])
        statuses = await self._sources.latest_status(principal, [project_id])
        return ProjectOverview(
            project=info,
            health=week.health,
            health_reason=week.health_reason,
            time_zone=zones.get(project_id) or (await self._directory.organization(org_id)).time_zone or "UTC",
            milestones=list(await self._portfolio.open_milestones(principal, project_id)),
            open_by_state=by_state,
            open_by_person=sorted(
                people.values(), key=lambda p: (names.get(p.member_id, "").casefold(), str(p.member_id))
            ),
            unassigned_items=sum(1 for i in listing if i.responsible is None),
            unassigned_steps=sum(1 for s in steps if s.responsible is None),
            overdue_items=len(await self._work.service.overdue(org_id, listing)),
            blocked_items=by_state.get("blocked", 0),
            over_limit_columns=await self._work.over_limit_columns(principal, project_id),
            take_requests_waiting=[
                (r.id, _hours(r.created_at, now)) for r in await self._now.take_requests_waiting(org_id, project_id)
            ],
            step_approvals_waiting=[
                (r.id, _hours(r.created_at, now)) for r in await self._now.step_approvals_waiting(org_id, project_id)
            ],
            runs_active=sorted(await self._now.runs_active(org_id, project_id), key=str),
            needs_new_responsible=await self._work.unit_bodies(principal, stranded),
            steps_needing=needing,
            step_items=await self._work.run_items(principal, {s.item_id for s in needing if s.item_id is not None}),
            live_sessions=await self._now.live_sessions(org_id, project_id),
            latest_status=statuses.get(project_id),
            names=names,
        )

    async def overview(self, principal: Principal, *, moment: AsOf | None = None) -> OverviewReport:
        """Every project the reader can see with status, priority, Now count, latest status and last session. As of
        ``moment`` (ADR 0036), each project and initiative as it stood then, with the status, log line and counts of
        then; those that did not exist yet are left out. Who may see them is read as it is now."""
        require_scope(principal, Scope.READ)
        roles = await self._portfolio.roles(principal)
        infos = await self._portfolio.projects(principal.org_id, roles, moment=moment)
        statuses = await self._sources.latest_status(principal, list(infos), moment=moment)
        lines = await self._sources.last_session_line(principal, list(infos), moment=moment)
        rows: list[OverviewRow] = []
        for project_id, info in sorted(infos.items(), key=lambda pair: pair[1].key):
            counts = await self._work.item_counts(principal.org_id, project_id, moment=moment)
            rows.append(OverviewRow(info, counts.now, statuses.get(project_id), lines.get(project_id)))
        initiatives = await self._portfolio.initiatives(principal)
        summaries = await self._portfolio.initiative_summaries(principal.org_id, list(initiatives), moment=moment)
        listed = [OverviewInitiative(s.id, s.slug, s.name, s.status) for s in summaries.values()]
        return OverviewReport(rows, sorted(listed, key=lambda i: i.slug))


def _member_uuid(member: Any) -> uuid.UUID | None:
    if isinstance(member, Mapping):
        value = cast("Mapping[str, Any]", member).get("id")
        if isinstance(value, str) and is_typeid(value, "mbr"):
            return decode(value, "mbr")
    return None


def _project_uuid(value: Any) -> uuid.UUID | None:
    if isinstance(value, str) and is_typeid(value, "prj"):
        return decode(value, "prj")
    return None


# -- Markdown (R31.5) -----------------------------------------------------------------------------------------------


def _inline(value: str) -> str:
    return sanitize_inline(value, 80).replace("|", "/")


def standup_markdown(report: StandupReport, project_keys: Mapping[uuid.UUID, str]) -> str:
    lines = [f"# Standup since {report.since:%Y-%m-%d %H:%M} ({_inline(report.time_zone)})", ""]
    for entry in report.entries:
        who = _inline(entry.member.display_name) if entry.member else "Unattributed"
        where = project_keys.get(entry.project_id, "no project") if entry.project_id else "no project"
        lines.append(f"## {who} · {where}")
        for label, values in (("Closed", entry.closed), ("Started", entry.started), ("Blocked", entry.blocked)):
            if values:
                lines.append(f"- {label}: {', '.join(values)}")
        if entry.results:
            lines.append(f"- Results: {len(entry.results)}")
        if entry.handoffs:
            lines.append(f"- Handoffs you can see: {len(entry.handoffs)}")
        for line in entry.session_lines:
            outcome = cast("Mapping[str, Any]", line.get("outcome", {})).get("text", "")
            lines.append(f"- Session: {_inline(str(outcome))}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def project_markdown(report: ProjectReport, title: str) -> str:
    lines = [
        f"# {_inline(title)}: last {report.days} days",
        "",
        f"**Health:** {report.health.replace('_', ' ')}: {report.health_reason}",
        "",
        "| Done | Open | In progress | Blocked |",
        "| --- | --- | --- | --- |",
        "| " + " | ".join(str(report.progress[key]) for key in ("done", "open", "in_progress", "blocked")) + " |",
        "",
    ]
    coverage = report.coverage
    if coverage.share is not None:
        lines += [
            f"Journal coverage: {coverage.with_session} of {coverage.commits} commits had a session "
            f"({round(coverage.share * 100)}%).",
            "",
        ]
    lines += [f"Handoffs you can see: {report.handoffs}.", ""]
    for label, values in (
        ("Done", report.done),
        ("In progress", report.in_progress),
        ("Next", report.next),
        ("Blockers", report.blockers),
    ):
        lines.append(f"## {label}")
        lines.extend(f"- {value}" for value in values) if values else lines.append("- none")
        lines.append("")
    if report.risks:
        lines.append("## Risks")
        lines.extend(
            f"- {_inline(r.title)} ({r.likelihood.value} likelihood, {r.impact.value} impact)" for r in report.risks
        )
        lines.append("")
    lines.append("## Team")
    lines.append(", ".join(_inline(p.display_name) for p in report.team) or "nobody active in the period")
    return "\n".join(lines).rstrip() + "\n"


def overview_markdown(report: OverviewReport) -> str:
    lines = ["# Overview", "", "| Project | Status | Priority | Now |", "| --- | --- | --- | --- |"]
    for row in report.projects:
        lines.append(f"| {row.project.key} | {row.project.status.value} | {row.project.priority} | {row.now_count} |")
    if report.initiatives:
        lines.extend(["", "## Initiatives", ""])
        lines.extend(f"- {i.slug}: {_inline(i.name)} ({i.status})" for i in report.initiatives)
    return "\n".join(lines).rstrip() + "\n"


def who_markdown(report: WhoReport) -> str:
    lines = [f"# Who works on what ({report.generated_at.isoformat()})", ""]
    for row in report.rows:
        session = cast("Mapping[str, Any]", row.get("session", {}))
        member = cast("Mapping[str, Any]", session.get("member") or {}).get("display_name", "a member")
        project = cast("Mapping[str, Any]", session.get("project") or {}).get("key", "no project")
        branch = session.get("branch") or "no branch"
        step = row.get("step") or "no step"
        claims = len(cast("Sequence[Any]", row.get("claims", [])))
        parts = [_inline(str(value)) for value in (member, project, branch, step)]
        lines.append(f"- {' · '.join(parts)} · {claims} claims")
    return "\n".join(lines).rstrip() + "\n"


def team_markdown(report: TeamReport) -> str:
    """The team view as Markdown for a handoff note (R31.5): one row per person, in name order."""
    lines = [
        f"# Team: {_inline(report.name)}",
        "",
        "| Person | Role | Load | In progress | Steps running | Claims |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for row in report.rows:
        member = row.roster.member
        who = _inline(member.display_name)
        away = " (away)" if row.roster.availability is not None and row.roster.availability.away else ""
        doing = ", ".join(row.items_in_progress) or "none"
        lines.append(
            f"| {who}{away} | {row.roster.role.value} | {row.load} of {member.capacity} | {doing} | "
            f"{len(row.now.steps_running)} | {row.claims_held} |"
        )
    return "\n".join(lines).rstrip() + "\n"


def project_overview_markdown(report: ProjectOverview) -> str:
    """The project overview as Markdown for a handoff note (R31.5)."""
    project = report.project
    lines = [
        f"# {_inline(project.key)}: overview",
        "",
        f"**Health:** {report.health.replace('_', ' ')}: {report.health_reason}",
        "",
        f"- Open: {sum(report.open_by_state.values())} "
        f"({report.blocked_items} blocked, {report.overdue_items} overdue)",
        f"- Nobody holds: {report.unassigned_items} items, {report.unassigned_steps} steps",
        f"- Waiting: {len(report.take_requests_waiting)} take requests, "
        f"{len(report.step_approvals_waiting)} step approvals",
        f"- Active runs: {len(report.runs_active)} · live sessions: {report.live_sessions}",
        "",
        "## Milestones",
    ]
    lines.extend(
        f"- {_inline(str(m.get('name', '')))} (due {m.get('due_date') or 'no date'})" for m in report.milestones
    ) if report.milestones else lines.append("- none open")
    lines += ["", "## Open work by person"]
    for person in report.open_by_person:
        lines.append(f"- {_inline(report.names.get(person.member_id, 'former member'))}: {person.items}")
    if not report.open_by_person:
        lines.append("- nobody holds open work")
    return "\n".join(lines).rstrip() + "\n"
