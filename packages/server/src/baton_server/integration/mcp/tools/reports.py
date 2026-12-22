"""A team's view and a project's overview (contracts/mcp.md: ``baton_team_view``, ``baton_project_overview``), on the
knowledge context's ``reportTeam`` and ``reportProjectOverview`` (R31.6, R31.7, ADR 0045).

Both read the present: ``as_of`` answers 422 ``validation`` as their REST operations do (the dispatcher refuses it,
since neither tool set answers a past moment). The structured content is the operation's JSON answer as it is.

The team view's text names each person in the order the report gives (name order, never ranked by load) with their
role, load as "3 of 5", availability, their agents with live sessions, and what they work on now; it never says how
long anyone worked (R36.2). The overview's text gives the project's health and the counts a lead acts on.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, cast

from pyfly.container import component

from baton_server.integration.mcp.answers import ToolAnswer
from baton_server.integration.mcp.calls import ToolCall
from baton_server.integration.mcp.dispatch import ToolFunction, ToolSet
from baton_server.integration.mcp.text import Lines, member_name, name, quoted
from baton_server.integration.mcp.tools.kit import ToolKit, position_meta
from baton_server.knowledge.application.commands import ReportProjectOverview, ReportTeam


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


def team_text(view: Mapping[str, Any], budget: int) -> str:
    team = cast("Mapping[str, Any]", view.get("team") or {})
    rows = cast("list[Mapping[str, Any]]", view.get("rows") or [])
    lines = Lines(budget).add(
        f"Team {name(team.get('name') or team.get('id'), 120)}: {_plural(len(rows), 'person', 'people')}"
        + (", in name order." if rows else ".")
    )
    for row in rows:
        lines.extend(team_row_lines(row))
    return lines.text()


def overview_text(overview: Mapping[str, Any], budget: int) -> str:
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


@component
class ReportTools(ToolSet):
    def __init__(self, kit: ToolKit) -> None:
        self._kit = kit

    def tools(self) -> Mapping[str, ToolFunction]:
        return {"baton_team_view": self.team_view, "baton_project_overview": self.project_overview}

    async def team_view(self, call: ToolCall) -> ToolAnswer:
        view = cast(
            "Mapping[str, Any]", await self._kit.ask(ReportTeam(call.principal, call.required_id("team", "team")))
        )
        return ToolAnswer(view, team_text(view, call.spec.text_budget), position_meta())

    async def project_overview(self, call: ToolCall) -> ToolAnswer:
        query = ReportProjectOverview(call.principal, call.required_id("project", "prj"))
        overview = cast("Mapping[str, Any]", await self._kit.ask(query))
        return ToolAnswer(overview, overview_text(overview, call.spec.text_budget), position_meta())
