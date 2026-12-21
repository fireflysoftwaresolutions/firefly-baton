"""Team views and reports (R31): who works on what now, the standup since a time, the report over N days, the
overview, each as data and as Markdown for a handoff note (R31.5).

Every view reads only what the reader may see (C-SN-03): projects come from the portfolio's visible set, sessions
and lines from the execution context filtered by it, items and their transitions from the work context and the
journal.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, cast

from pyfly.container import service

from baton_protocol.ids import decode, is_typeid
from baton_server.journal.application.api import EntryQuery, Journal
from baton_server.knowledge.application.lessons import require_scope
from baton_server.knowledge.application.ports import Directory, TeamViewSources
from baton_server.portfolio.application.api import PortfolioApi, ProjectInfo
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import NotFound, ValidationFailed
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import Principal, Scope
from baton_server.shared.kernel.text import sanitize_inline
from baton_server.work.application.api import WorkApi

TRANSITION_PAGE: Final = 500
MAX_DAYS: Final = 90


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
class StandupReport:
    since: dt.datetime
    time_zone: str
    entries: list[StandupEntry]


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
    ) -> None:
        self._portfolio = portfolio
        self._work = work
        self._sources = sources
        self._journal = journal
        self._directory = directory
        self._clock = clock

    async def _people(self, org_id: uuid.UUID, ids: set[uuid.UUID]) -> dict[uuid.UUID, Person]:
        found = await self._directory.members(org_id, ids)
        return {m.id: Person(m.id, m.display_name, m.former) for m in found.values()}

    async def _scope(self, principal: Principal, project_id: uuid.UUID | None) -> list[uuid.UUID]:
        visible = await self._portfolio.visible_projects(principal)
        if project_id is None:
            return sorted(visible)
        if project_id not in visible:
            raise NotFound("project")
        return [project_id]

    async def who(self, principal: Principal, *, project_id: uuid.UUID | None, team_id: uuid.UUID | None) -> WhoReport:
        """Every live session the reader may see, with its step and claims (R31.1)."""
        require_scope(principal, Scope.READ)
        projects = await self._scope(principal, project_id)
        members = list(await self._directory.team_members(principal.org_id, team_id)) if team_id else None
        rows = await self._sources.who(principal, projects, members)
        return WhoReport(await self._clock.now(), rows)

    async def _transitions(
        self, principal: Principal, project_ids: Sequence[uuid.UUID], since: dt.datetime, member_id: uuid.UUID | None
    ) -> list[Any]:
        found: list[Any] = []
        for project_id in project_ids:
            page = await self._journal.entries(
                principal.org_id,
                EntryQuery(
                    project_id=project_id, member_id=member_id, type_prefixes=("item.transitioned",), since=since
                ),
                PageRequest(limit=TRANSITION_PAGE),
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
    ) -> StandupReport:
        """What happened since a time, per member and project (R31.2)."""
        require_scope(principal, Scope.READ)
        if since.tzinfo is None:
            raise ValidationFailed("since carries a time zone.", errors=[("/since", "no time zone")])
        projects = await self._scope(principal, project_id)
        entries: dict[tuple[uuid.UUID | None, uuid.UUID | None], StandupEntry] = {}

        def entry(member: uuid.UUID | None, project: uuid.UUID | None) -> StandupEntry:
            return entries.setdefault((member, project), StandupEntry(None, project))

        transitions = await self._transitions(principal, projects, since, member_id)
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
        for result in await self._sources.results_since(principal, since, projects, member_id):
            entry(result.member_id, result.project_id).results.append(result.id)
        for handoff in await self._sources.handoffs_since(principal, since, projects, member_id):
            entry(handoff.member_id, handoff.project_id).handoffs.append(handoff.id)
        for line in await self._sources.session_lines(principal, since, projects, member_id):
            member_ref = cast("Mapping[str, Any]", line.get("attribution", {})).get("member")
            member = _member_uuid(member_ref)
            project = _project_uuid(line.get("project"))
            entry(member, project).session_lines.append(line)
        people = await self._people(principal.org_id, {m for m, _ in entries if m is not None})
        for (member, _), row in entries.items():
            row.member = people.get(member) if member else None
        ordered = sorted(entries.values(), key=lambda r: (r.member.display_name if r.member else "", str(r.project_id)))
        return StandupReport(since, time_zone or "UTC", ordered)

    async def project_report(
        self, principal: Principal, *, project_id: uuid.UUID | None, initiative_id: uuid.UUID | None, days: int
    ) -> ProjectReport:
        """Health with its reason, progress, done, in progress, next, blockers, risks and team over N days (R31.3)."""
        require_scope(principal, Scope.READ)
        if not 1 <= days <= MAX_DAYS:
            raise ValidationFailed("days is 1 to 90.", errors=[("/days", "range")])
        if (project_id is None) == (initiative_id is None):
            raise ValidationFailed("Report on one project or one initiative.", errors=[("/project", "one scope")])
        risks: list[Any] = []
        if initiative_id is not None:
            access = await self._portfolio.require_initiative(principal, initiative_id, write=False)
            visible = await self._portfolio.visible_projects(principal)
            projects = sorted(p for p in access.project_ids if p in visible)
            risks = list(await self._portfolio.initiative_risks(principal, initiative_id))
        else:
            projects = await self._scope(principal, project_id)
        now = await self._clock.now()
        since = now - dt.timedelta(days=days)
        transitions = await self._transitions(principal, projects, since, None)
        done_ids = {uuid.UUID(t.subject_id) for t in transitions if t.payload.get("to") == "done"}
        listing = await self._work.open_items(principal, projects, initiative_id=initiative_id)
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
        )

    async def overview(self, principal: Principal) -> OverviewReport:
        """Every project the reader can see with status, priority, Now count, latest status and last session."""
        require_scope(principal, Scope.READ)
        roles = await self._portfolio.roles(principal)
        infos = await self._portfolio.projects(principal.org_id, roles)
        statuses = await self._sources.latest_status(principal, list(infos))
        lines = await self._sources.last_session_line(principal, list(infos))
        rows: list[OverviewRow] = []
        for project_id, info in sorted(infos.items(), key=lambda pair: pair[1].key):
            counts = await self._work.item_counts(principal.org_id, project_id)
            rows.append(OverviewRow(info, counts.now, statuses.get(project_id), lines.get(project_id)))
        initiatives = await self._portfolio.initiatives(principal)
        summaries = await self._portfolio.initiative_summaries(principal.org_id, list(initiatives))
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
    lines = [f"# Standup since {report.since.isoformat()} ({_inline(report.time_zone)})", ""]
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
            lines.append(f"- Handoffs: {len(entry.handoffs)}")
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
