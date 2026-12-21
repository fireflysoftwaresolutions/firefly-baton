"""The team views as the contract writes them (``WhoReport``, ``StandupReport``, ``ProjectReport``,
``OverviewReport``), shared by REST and MCP; the Markdown forms of a handoff note are ``reports.py``'s."""

from __future__ import annotations

import uuid
from typing import Any

from pyfly.container import service

from baton_protocol.canonical import format_time
from baton_protocol.ids import encode
from baton_server.knowledge.application.reports import (
    OverviewReport,
    Person,
    ProjectReport,
    StandupReport,
    WhoReport,
)
from baton_server.portfolio.application.api import PortfolioApi, risk_authors, risk_body
from baton_server.shared.kernel.principal import Principal
from baton_server.shared.kernel.references import References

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
