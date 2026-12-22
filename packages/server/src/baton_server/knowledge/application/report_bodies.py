"""The team views as the contract writes them (``WhoReport``, ``StandupReport``, ``ProjectReport``,
``OverviewReport``), shared by REST and MCP; the Markdown forms of a handoff note are ``reports.py``'s."""

from __future__ import annotations

import uuid
from typing import Any

from pyfly.container import service

from baton_protocol.canonical import format_time
from baton_protocol.ids import encode
from baton_server.identity.application.api import Agent, Availability
from baton_server.knowledge.application.ports import OpenStep
from baton_server.knowledge.application.reports import (
    OverviewReport,
    Person,
    ProjectOverview,
    ProjectReport,
    StandupReport,
    TeamReport,
    WhoReport,
)
from baton_server.portfolio.application.api import PortfolioApi, risk_authors, risk_body
from baton_server.shared.kernel.assignment import Holder
from baton_server.shared.kernel.principal import Principal
from baton_server.shared.kernel.references import ReferenceBook, References

type Body = dict[str, Any]


def _member(person: Person | None) -> Body | None:
    if person is None:
        return None
    return {"id": encode("mbr", person.id), "display_name": person.display_name, "former": person.former}


def who_body(report: WhoReport) -> Body:
    return {
        "generated_at": format_time(report.generated_at),
        "sessions": [
            {"session": dict(row["session"]), "step": row.get("step"), "claims": list(row.get("claims", []))}
            for row in report.rows
        ],
    }


def standup_body(report: StandupReport) -> Body:
    return {
        "since": format_time(report.since),
        "time_zone": report.time_zone,
        "entries": [
            {
                "member": _member(entry.member),
                "project": encode("prj", entry.project_id) if entry.project_id is not None else None,
                "closed": list(entry.closed),
                "started": list(entry.started),
                "blocked": list(entry.blocked),
                "results": [encode("res", result) for result in entry.results],
                "handoffs": [encode("hof", handoff) for handoff in entry.handoffs],
                "session_lines": [dict(line) for line in entry.session_lines],
            }
            for entry in report.entries
        ],
    }


@service
class ReportBodies:
    def __init__(self, references: References, portfolio: PortfolioApi) -> None:
        self._references = references
        self._portfolio = portfolio

    async def project(self, principal: Principal, report: ProjectReport) -> Body:
        book = await self._references.book(principal.org_id, members=risk_authors(report.risks))
        return {
            "scope": {
                "project": encode("prj", report.project_id) if report.project_id is not None else None,
                "initiative": encode("ini", report.initiative_id) if report.initiative_id is not None else None,
            },
            "days": report.days,
            "health": report.health,
            "health_reason": report.health_reason,
            "progress": {
                "done": report.progress.get("done", 0),
                "in_progress": report.progress.get("in_progress", 0),
                "next": len(report.next),
            },
            "done": list(report.done),
            "in_progress": list(report.in_progress),
            "next": list(report.next),
            "blockers": list(report.blockers),
            "risks": [risk_body(risk, book) for risk in report.risks],
            "team": [member for person in report.team if (member := _member(person)) is not None],
        }

    async def overview(self, principal: Principal, report: OverviewReport) -> Body:
        ids: list[uuid.UUID] = [row.project.id for row in report.projects]
        projects = await self._portfolio.project_bodies(principal, ids)
        return {
            "projects": [
                {
                    "project": projects[row.project.id],
                    "now_count": row.now_count,
                    "latest_status": dict(row.latest_status) if row.latest_status is not None else None,
                    "last_session": dict(row.last_session) if row.last_session is not None else None,
                }
                for row in report.projects
                if row.project.id in projects
            ],
            "initiatives": [
                {"initiative": encode("ini", i.id), "slug": i.slug, "name": i.name, "status": i.status}
                for i in report.initiatives
            ],
        }

    async def team(self, principal: Principal, report: TeamReport) -> Body:
        """``TeamView``: each person in name order with role, capabilities, agents and their live sessions, the
        availability this reader may see, load and work now; never ordered by load, no measured time (R36.2)."""
        rows: list[Body] = []
        for row in report.rows:
            member = row.roster.member
            rows.append(
                {
                    "member": {"id": encode("mbr", member.id), "display_name": member.display_name, "former": False},
                    "role": row.roster.role.value,
                    "capabilities": sorted(row.roster.capabilities),
                    "agents": [
                        {
                            "agent": _agent(agent, member.id, member.display_name),
                            "live_sessions": [dict(s) for s in row.now.sessions_by_agent.get(agent.id, ())],
                        }
                        for agent in row.roster.agents
                    ],
                    "availability": _availability(row.roster.availability),
                    "load": {"open": row.load, "capacity": member.capacity},
                    "now": {
                        "items_in_progress": list(row.items_in_progress),
                        "steps_running": [encode("stp", step) for step in row.now.steps_running],
                        "claims_held": row.claims_held,
                    },
                }
            )
        return {"team": {"id": encode("team", report.team_id), "name": report.name}, "rows": rows}

    async def project_overview(self, principal: Principal, report: ProjectOverview) -> Body:
        """``ProjectOverview``: what a lead reads of one project; counts cover what the reader may see."""
        agents = [agent for person in report.open_by_person for agent in person.agents]
        holders = [h for step in report.steps_needing for h in (step.responsible, *step.consulted, *step.informed) if h]
        people = [p.member_id for p in report.open_by_person] + [
            s.accountable for s in report.steps_needing if s.accountable
        ]
        book = await self._references.book(
            principal.org_id,
            members=people + [h.member_id for h in holders if h.member_id],
            agents=agents + [h.agent_id for h in holders if h.agent_id],
        )
        project = report.project
        return {
            "project": {
                "id": encode("prj", project.id),
                "key": project.key,
                "name": project.name,
                "status": project.status.value,
                "priority": project.priority,
                "health": report.health,
                "health_reason": report.health_reason,
                "time_zone": report.time_zone,
            },
            "milestones": [dict(m) for m in report.milestones],
            "open_by_state": dict(report.open_by_state),
            "open_by_person": [
                {
                    "person": book.member(person.member_id) or _former(person.member_id),
                    "items": person.items,
                    "agents": [
                        {
                            "agent": book.agent(agent) or {"id": encode("agt", agent), "host_kind": "", "label": ""},
                            "items": count,
                        }
                        for agent, count in sorted(person.agents.items(), key=lambda pair: str(pair[0]))
                    ],
                }
                for person in report.open_by_person
            ],
            "unassigned_items": report.unassigned_items,
            "unassigned_steps": report.unassigned_steps,
            "overdue_items": report.overdue_items,
            "blocked_items": report.blocked_items,
            "over_limit_columns": [dict(c) for c in report.over_limit_columns],
            "take_requests_waiting": [
                {"request": encode("req", request), "age_hours": age} for request, age in report.take_requests_waiting
            ],
            "step_approvals_waiting": [
                {"request": encode("req", request), "age_hours": age} for request, age in report.step_approvals_waiting
            ],
            "runs_active": [encode("run", run) for run in report.runs_active],
            "needs_new_responsible": [dict(unit) for unit in report.needs_new_responsible]
            + [_step_unit(step, book) for step in report.steps_needing],
            "live_sessions": report.live_sessions,
            "latest_status": dict(report.latest_status) if report.latest_status is not None else None,
        }


def _former(member_id: uuid.UUID) -> Body:
    return {"id": encode("mbr", member_id), "display_name": "former member", "former": True}


def _agent(agent: Agent, person_id: uuid.UUID, person_name: str) -> Body:
    """``Agent``: the agent with its person (R46.5) and its own capacity, counted inside its person's (H4)."""
    return {
        "id": encode("agt", agent.id),
        "member": {"id": encode("mbr", person_id), "display_name": person_name, "former": False},
        "service_account": encode("sva", agent.service_account_id) if agent.service_account_id else None,
        "host_kind": agent.host_kind,
        "label": agent.label,
        "created_at": format_time(agent.created_at),
        "version": agent.version,
        "capabilities": sorted(agent.capabilities),
        "surfaces": sorted(agent.surfaces),
        "capacity": agent.capacity,
    }


def _availability(found: Availability | None) -> Body | None:
    if found is None:
        return None
    nxt = found.next
    return {
        "away": found.away,
        "until": found.until.isoformat() if found.until is not None else None,
        "next": {"starts_on": nxt[0].isoformat(), "ends_on": nxt[1].isoformat()} if nxt is not None else None,
    }


def _holder(holder: Holder, book: ReferenceBook) -> Body:
    """``AssigneeRef``: the person first on an agent (R46.5)."""
    person = book.member(holder.member_id) if holder.member_id is not None else None
    body: Body = {"kind": holder.kind.value, "member": person, "team": None, "agent": None, "lane": None}
    if holder.team_id is not None:
        body["team"] = {"id": encode("team", holder.team_id), "name": ""}
    if holder.agent_id is not None:
        body["agent"] = book.agent(holder.agent_id)
    if holder.lane_id is not None:
        body["lane"] = {"id": encode("lan", holder.lane_id), "label": ""}
    return body


def _step_unit(step: OpenStep, book: ReferenceBook) -> Body:
    """An open step as a ``WorkUnit``."""
    step_id = encode("stp", step.step_id)
    return {
        "unit": f"step:{step_id}",
        "kind": "step",
        "id": step_id,
        "number": step.number,
        "title": step.name,
        "run": encode("run", step.run_id),
        "project": encode("prj", step.project_id) if step.project_id is not None else None,
        "plan": None,
        "state": step.state,
        "responsible": _holder(step.responsible, book) if step.responsible is not None else None,
        "accountable": book.member(step.accountable),
        "consulted": [_holder(h, book) for h in sorted(step.consulted, key=lambda h: (h.kind.value, str(h.id)))],
        "informed": [_holder(h, book) for h in sorted(step.informed, key=lambda h: (h.kind.value, str(h.id)))],
        "due_date": None,
        "overdue": False,
        "milestone": None,
        "capability": step.kind_of_work,
        "estimate_minutes": step.estimate_minutes,
        "take_requests_open": 0,
        "version": step.version,
    }
