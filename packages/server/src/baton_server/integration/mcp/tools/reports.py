"""A team's view, a project's overview and the standup (contracts/mcp.md: ``baton_team_view``,
``baton_project_overview``, ``baton_standup``), on the knowledge context's ``reportTeam``, ``reportProjectOverview``
and ``reportStandup`` (R31.2, R31.6, R31.7, ADR 0045).

The team view and the overview read the present: ``as_of`` answers 422 ``validation`` as their REST operations do
(the dispatcher refuses it). The standup reads now or as of a past moment, as ``reportStandup`` does: in one
``REPEATABLE READ READ ONLY`` unit through ``StateReads`` (ADR 0036), the answer's ``_meta`` carrying the moment's
position. The structured content is the operation's JSON answer as it is.

The standup's text gives its start as the reader's weekday, date and time in their zone, then one line per person and
project with what they closed, started and blocked and how many results, handoffs and session notes they have, then
each list with the titles the answer names and each session note through ``frame()``.

The team view's text names each person in the order the report gives (name order, never ranked by load) with their
role, load as "3 of 5", availability, their agents with live sessions, and what they work on now; it never says how
long anyone worked (R36.2). The overview's text gives the project's health and the counts a lead acts on.

Each structured content stays within 64 KiB as it is sent (ADR 0038), as ``baton_board``'s and ``baton_who``'s do: a
large team, project or organization passes it. The team view lists its first people and the overview cuts its lists
from their ends, the longest first (``fit``); the standup lists its first entries with the titles only they name
(``fit_standup``). The text's second line says how many it left out and how to read the rest.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence
from typing import Any, cast
from zoneinfo import ZoneInfo

from pyfly.container import component

from baton_protocol.ids import decode
from baton_server.integration.mcp.answers import ToolAnswer
from baton_server.integration.mcp.calls import ToolCall
from baton_server.integration.mcp.dispatch import ToolFunction, ToolSet
from baton_server.integration.mcp.text import Lines, member_name, name, quoted
from baton_server.integration.mcp.tools.kit import ToolKit, position_meta
from baton_server.integration.mcp.tools.projects import project_id
from baton_server.integration.mcp.tools.status import STRUCTURED_LIMIT, WITHIN, fit, sent_size
from baton_server.journal.application.api import AsOf
from baton_server.knowledge.application.commands import ReportProjectOverview, ReportStandup, ReportTeam
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.principal import Principal
from baton_server.shared.web.as_of import StateReads, parse_as_of
from baton_server.shared.web.representation import rfc3339_moment, typeid

WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
OVERVIEW_LISTS = {
    "milestones": "milestones",
    "open_by_person": "people with open work",
    "over_limit_columns": "columns over their limit",
    "take_requests_waiting": "take requests",
    "step_approvals_waiting": "step approvals",
    "runs_active": "active runs",
    "needs_new_responsible": "units that need a new responsible",
}
"""The overview's lists, cut from their ends to fit, with the words its text counts what it left out in."""
STANDUP_REFS = ("closed", "started", "blocked", "results", "handoffs")
"""The lists of a standup entry whose ids ``titles`` names."""


def _plural(count: object, one: str, many: str) -> str:
    return f"{count} {one if count == 1 else many}"


def _away(availability: object) -> str:
    if not isinstance(availability, Mapping):
        return ""
    found = cast("Mapping[str, Any]", availability)
    if found.get("away"):
        return f", away until {name(found.get('until'), 20)}" if found.get("until") else ", away"
    upcoming = found.get("next")
    if isinstance(upcoming, Mapping):
        window = cast("Mapping[str, Any]", upcoming)
        return f", away from {name(window.get('starts_on'), 20)} to {name(window.get('ends_on'), 20)}"
    return ""


def team_row_lines(row: Mapping[str, Any]) -> list[str]:
    load = cast("Mapping[str, Any]", row.get("load") or {})
    now = cast("Mapping[str, Any]", row.get("now") or {})
    agents = cast("list[Mapping[str, Any]]", row.get("agents") or [])
    items = cast("list[Any]", now.get("items_in_progress") or [])
    steps = cast("list[Any]", now.get("steps_running") or [])
    lines = [
        f"- {member_name(row.get('member'))} ({name(row.get('role'))}): load {load.get('open', 0)} of "
        f"{load.get('capacity', '-')}{_away(row.get('availability'))}; now "
        f"{_plural(len(items), 'item', 'items')} in progress, {_plural(len(steps), 'step', 'steps')} running, "
        f"{_plural(now.get('claims_held', 0), 'claim', 'claims')} held"
    ]
    if items:
        lines.append(f"  In progress: {name(', '.join(str(item) for item in items), 400)}")
    for entry in agents:
        agent = cast("Mapping[str, Any]", entry.get("agent") or {})
        live = cast("list[Any]", entry.get("live_sessions") or [])
        lines.append(
            f"  Agent {name(agent.get('label') or agent.get('host_kind') or 'agent', 60)}: "
            f"{_plural(len(live), 'live session', 'live sessions')}"
        )
    return lines


def team_text(view: Mapping[str, Any], budget: int, missing: int = 0) -> str:
    """The team as text; ``missing`` people the answer leaves out at its end, which the second line counts."""
    team = cast("Mapping[str, Any]", view.get("team") or {})
    rows = cast("list[Mapping[str, Any]]", view.get("rows") or [])
    lines = Lines(budget).add(
        f"Team {name(team.get('name') or team.get('id'), 120)}: {_plural(len(rows) + missing, 'person', 'people')}"
        + (", in name order." if rows else ".")
    )
    if missing:
        lines.add(
            f"{_plural(missing, 'more person is', 'more people are')} not listed, {WITHIN}; the team's page in the "
            "baton console lists everyone, and baton_standup with member reads one person's work."
        )
    for row in rows:
        lines.extend(team_row_lines(row))
    return lines.text()


def overview_text(overview: Mapping[str, Any], budget: int, cut: Mapping[str, int] | None = None) -> str:
    """The overview as text; ``cut`` says how many entries of each list the answer leaves out, which the second line
    counts."""
    project = cast("Mapping[str, Any]", overview.get("project") or {})
    by_state = cast("Mapping[str, Any]", overview.get("open_by_state") or {})
    milestones = cast("list[Mapping[str, Any]]", overview.get("milestones") or [])
    people = cast("list[Mapping[str, Any]]", overview.get("open_by_person") or [])
    columns = cast("list[Mapping[str, Any]]", overview.get("over_limit_columns") or [])
    takes = cast("list[Any]", overview.get("take_requests_waiting") or [])
    approvals = cast("list[Any]", overview.get("step_approvals_waiting") or [])
    reassign = cast("list[Mapping[str, Any]]", overview.get("needs_new_responsible") or [])
    lines = Lines(budget).add(
        f"Project {name(project.get('key'), 120)} ({name(project.get('name'), 120)}): {name(project.get('status'))}, "
        f"{name(project.get('priority'))} priority, {name(str(project.get('health') or '-').replace('_', ' '))}"
        + (f" ({name(project.get('health_reason'), 200).rstrip('.')})" if project.get("health_reason") else "")
        + "."
    )
    rest = [f"{count} more {OVERVIEW_LISTS[key]}" for key, count in (cut or {}).items() if count]
    if rest:
        lines.add(
            f"{' and '.join(rest)} are not listed, {WITHIN}; the project's Overview in the baton console lists them "
            "all."
        )
    lines.add(
        "Open work: "
        + ("; ".join(f"{name(state)} {count}" for state, count in by_state.items()) or "none")
        + f". {_plural(overview.get('live_sessions', 0), 'live session', 'live sessions')}."
    )
    lines.add(
        f"Unassigned: {_plural(overview.get('unassigned_items', 0), 'item', 'items')}, "
        f"{_plural(overview.get('unassigned_steps', 0), 'step', 'steps')}. "
        f"Overdue: {overview.get('overdue_items', 0)}. Blocked: {overview.get('blocked_items', 0)}."
    )
    if takes or approvals:
        lines.add(
            f"Waiting: {_plural(len(takes), 'take request', 'take requests')}, "
            f"{_plural(len(approvals), 'step approval', 'step approvals')}."
        )
    if columns:
        lines.add(
            "Over their limit: "
            + "; ".join(f"{name(c.get('label'))} {c.get('count')} of {c.get('limit')}" for c in columns)
            + "."
        )
    if reassign:
        lines.add(f"Needs a new responsible (theirs is away or gone): {len(reassign)}")
        lines.extend(f"- {name(unit.get('id'))} {name(unit.get('title'), 120)}" for unit in reassign)
    for milestone in milestones:
        lines.add(
            f"Milestone {name(milestone.get('name'), 120)} ({name(milestone.get('state'))}"
            + (f", due {name(milestone.get('due_date'), 20)}" if milestone.get("due_date") else "")
            + f"): {milestone.get('items_done', 0)} of {milestone.get('items_total', 0)} items done"
        )
    for person in people:
        lines.add(
            f"- {member_name(person.get('person'))}: {_plural(person.get('items', 0), 'open item', 'open items')}"
        )
    latest = overview.get("latest_status")
    if isinstance(latest, Mapping):
        lines.add(f"Latest status: {quoted(cast('Mapping[str, Any]', latest).get('text'), 400)}")
    return lines.text()


def fit_overview(overview: dict[str, Any]) -> dict[str, int]:
    """The overview within the structured ceiling as it is sent (ADR 0038): each of its lists cut from its end, the
    longest first (``fit``); answers how many entries each list left out."""
    return fit(overview, tuple(OVERVIEW_LISTS), measure=sent_size)


def _named(titles: Mapping[str, Any], ref: object) -> str:
    """One id of the standup with what its ``titles`` entry says: an item's title and state, a result's kind and
    title, a handoff's title, receiver and state; the id alone when the reader may not read it."""
    seen = titles.get(str(ref))
    if not isinstance(seen, Mapping):
        return name(ref)
    found = cast("Mapping[str, Any]", seen)
    parts = [name(ref)]
    if found.get("kind") == "result":
        parts.append(name(found.get("result_kind")))
    if found.get("title") is not None:
        parts.append(name(found.get("title"), 120))
    receiver, team = found.get("receiver"), found.get("receiver_team")
    if isinstance(receiver, Mapping):
        parts.append(f"to {member_name(receiver)}")
    elif isinstance(team, Mapping):
        parts.append(f"to team {name(cast('Mapping[str, Any]', team).get('name'))}")
    state = found.get("item_state") or found.get("handoff_state")
    return " ".join(parts) + (f" ({name(state)})" if state else "")


def standup_entry_lines(
    entry: Mapping[str, Any], titles: Mapping[str, Any], project_keys: Mapping[str, str]
) -> list[str]:
    lists = {key: cast("list[Any]", entry.get(key) or []) for key in ("closed", "started", "blocked")}
    results = cast("list[Any]", entry.get("results") or [])
    handoffs = cast("list[Any]", entry.get("handoffs") or [])
    notes = cast("list[Mapping[str, Any]]", entry.get("session_lines") or [])
    who = member_name(entry.get("member")) if entry.get("member") else "Nobody named"
    project = entry.get("project")
    where = project_keys.get(str(project), name(project)) if project else "no project"
    lines = [
        f"- {who} in {name(where, 120)}: {len(lists['closed'])} closed, {len(lists['started'])} started, "
        f"{len(lists['blocked'])} blocked, {_plural(len(results), 'result', 'results')}, "
        f"{_plural(len(handoffs), 'handoff', 'handoffs')}, {_plural(len(notes), 'session note', 'session notes')}"
    ]
    for label, refs in (
        ("Closed", lists["closed"]),
        ("Started", lists["started"]),
        ("Blocked", lists["blocked"]),
        ("Results", results),
        ("Handoffs", handoffs),
    ):
        if refs:
            lines.append(f"  {label}: " + "; ".join(_named(titles, ref) for ref in refs))
    lines.extend(f"  Session note: {quoted(note.get('outcome'))}" for note in notes)
    return lines


def _local(value: str, time_zone: object) -> dt.datetime:
    """The standup's ``since``, an RFC 3339 time, as the wall time of the time zone the report is read in."""
    moment = rfc3339_moment(value)
    if moment is None:
        raise ValueError(f"the standup's since is no RFC 3339 time: {value!r}")
    return moment.astimezone(ZoneInfo(str(time_zone or "UTC")))  # the zone the server read the report in


def standup_text(report: Mapping[str, Any], project_keys: Mapping[str, str], budget: int, missing: int = 0) -> str:
    """The standup as text; ``missing`` entries the answer leaves out at its end, which the second line counts."""
    entries = cast("list[Mapping[str, Any]]", report.get("entries") or [])
    titles = cast("Mapping[str, Any]", report.get("titles") or {})
    since = _local(str(report.get("since")), report.get("time_zone"))
    lines = Lines(budget).add(
        f"Standup since {WEEKDAYS[since.weekday()]} {since:%Y-%m-%d %H:%M} ({name(report.get('time_zone'))}): "
        f"{_plural(len(entries) + missing, 'entry', 'entries')}."
    )
    if missing:
        lines.add(
            f"{_plural(missing, 'more entry is', 'more entries are')} not listed, {WITHIN}; narrow it to a project, "
            "a person or a team, or a later since."
        )
    for entry in entries:
        lines.extend(standup_entry_lines(entry, titles, project_keys))
    return lines.text()


def fit_standup(report: Mapping[str, Any]) -> tuple[dict[str, Any], int]:
    """The standup within the structured ceiling as it is sent (ADR 0038): its first entries, as many as fit, with
    the titles only they name; answers the report and how many entries it left out. More entries never take fewer
    bytes, so the count is searched by halves."""
    entries = cast("list[Mapping[str, Any]]", report.get("entries") or [])
    if sent_size(report) <= STRUCTURED_LIMIT:
        return dict(report), 0
    fits, too_many = 0, len(entries)  # the first ``fits`` entries fit; the first ``too_many`` do not
    while too_many - fits > 1:
        middle = (fits + too_many) // 2
        if sent_size(_first_entries(report, middle)) <= STRUCTURED_LIMIT:
            fits = middle
        else:
            too_many = middle
    return _first_entries(report, fits), len(entries) - fits


def _first_entries(report: Mapping[str, Any], count: int) -> dict[str, Any]:
    """The standup with its first ``count`` entries and the titles of the ids they name."""
    kept = list(cast("list[Mapping[str, Any]]", report.get("entries") or [])[:count])
    named = {str(ref) for entry in kept for key in STANDUP_REFS for ref in cast("list[Any]", entry.get(key) or [])}
    titles = cast("Mapping[str, Any]", report.get("titles") or {})
    return {**report, "entries": kept, "titles": {ref: title for ref, title in titles.items() if ref in named}}


def _since(call: ToolCall) -> dt.datetime:
    value = call.text("since")
    moment = rfc3339_moment(value) if value is not None else None
    if moment is None:
        raise ValidationFailed("since is an RFC 3339 time with its offset.", errors=[("/since", "an RFC 3339 time")])
    return moment


def _as_of(call: ToolCall) -> int | dt.datetime | None:
    try:
        return parse_as_of(call.text("as_of"))
    except ValidationFailed:
        raise ValidationFailed(
            "as_of is a journal position or an RFC 3339 time with its offset.",
            errors=[("/as_of", "a position or a time")],
        ) from None


@component
class ReportTools(ToolSet):
    def __init__(self, kit: ToolKit, reads: StateReads, portfolio: PortfolioApi) -> None:
        self._kit = kit
        self._reads = reads
        self._portfolio = portfolio

    def tools(self) -> Mapping[str, ToolFunction]:
        return {
            "baton_team_view": self.team_view,
            "baton_project_overview": self.project_overview,
            "baton_standup": self.standup,
        }

    def answers_as_of(self) -> frozenset[str]:
        return frozenset({"baton_standup"})

    async def team_view(self, call: ToolCall) -> ToolAnswer:
        view = dict(
            cast("Mapping[str, Any]", await self._kit.ask(ReportTeam(call.principal, call.required_id("team", "team"))))
        )
        missing = fit(view, ("rows",), measure=sent_size)["rows"]
        return ToolAnswer(view, team_text(view, call.spec.text_budget, missing), position_meta())

    async def project_overview(self, call: ToolCall) -> ToolAnswer:
        query = ReportProjectOverview(call.principal, call.required_id("project", "prj"))
        overview = dict(cast("Mapping[str, Any]", await self._kit.ask(query)))
        cut = fit_overview(overview)
        return ToolAnswer(overview, overview_text(overview, call.spec.text_budget, cut), position_meta())

    async def standup(self, call: ToolCall) -> ToolAnswer:
        principal, since, as_of = call.principal, _since(call), _as_of(call)
        project = await project_id(self._kit, call)

        async def read(moment: AsOf | None) -> tuple[Mapping[str, Any], dict[str, str]]:
            query = ReportStandup(
                principal,
                since,
                project_id=project,
                member_id=call.id("member", "mbr"),
                time_zone=call.text("tz"),
                team_id=call.id("team", "team"),
                moment=moment,
            )
            report = cast("Mapping[str, Any]", await self._kit.ask(query))
            entries = cast("Sequence[Mapping[str, Any]]", report.get("entries") or [])
            return report, await self._project_keys(principal, entries, moment)

        (report, keys), _ = await self._reads.read(principal, as_of, read)
        fitted, missing = fit_standup(report)
        return ToolAnswer(fitted, standup_text(fitted, keys, call.spec.text_budget, missing), position_meta())

    async def _project_keys(
        self, principal: Principal, entries: Sequence[Mapping[str, Any]], moment: AsOf | None
    ) -> dict[str, str]:
        """Each entry's project by its key, read in the standup's own unit and as of its moment, as its Markdown
        names them."""
        ids = {decode(str(entry["project"]), "prj") for entry in entries if entry.get("project")}
        found = await self._portfolio.projects(principal.org_id, ids, moment=moment) if ids else {}
        return {typeid("prj", key): info.key for key, info in found.items()}
