"""``/v1/reports`` (R31): who works on what, the standup, a project's or initiative's report and the overview, as
JSON or, with ``format=markdown``, as the Markdown of a handoff note (R31.5)."""

from __future__ import annotations

from typing import Any

from pyfly.container import rest_controller
from pyfly.cqrs import QueryBus
from pyfly.security import pre_authorize
from pyfly.web import QueryParam, get_mapping, request_mapping
from starlette.responses import Response

from baton_server.knowledge.application.commands import (
    ReportOverview,
    ReportProject,
    ReportProjectOverview,
    ReportStandup,
    ReportTeam,
    ReportWho,
)
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.web.as_of import parse_as_of
from baton_server.shared.web.principal import current_principal
from baton_server.shared.web.representation import json_answer, query_id, query_time

READ = "hasPermission('scope:read')"
MARKDOWN = "text/markdown; charset=utf-8"


def markdown_wanted(value: str | None) -> bool:
    if value in (None, "json"):
        return False
    if value == "markdown":
        return True
    raise ValidationFailed("format is json or markdown.", errors=[("/query/format", "json or markdown")])


def _answer(found: dict[str, Any] | str) -> Response:
    if isinstance(found, str):
        return Response(found, media_type=MARKDOWN)
    return json_answer(found)


def _present(as_of: str | None) -> None:
    """The team view and the project overview read the present; a past moment answers 422."""
    if parse_as_of(as_of) is not None:
        raise ValidationFailed(
            "This report is read at the present; as_of is not kept for it.",
            errors=[("/query/as_of", "not kept for this read")],
        )


@rest_controller
@request_mapping("/v1/reports")
class ReportController:
    def __init__(self, queries: QueryBus) -> None:
        self._queries = queries

    @get_mapping("/team")
    @pre_authorize(READ)
    async def report_team(
        self, team: QueryParam[str], format: QueryParam[str | None] = None, as_of: QueryParam[str | None] = None
    ) -> Response:
        _present(as_of)
        team_id = query_id(team, "team", "team")
        if team_id is None:
            raise ValidationFailed("Name the team.", errors=[("/query/team", "required")])
        return _answer(await self._queries.query(ReportTeam(current_principal(), team_id, markdown_wanted(format))))

    @get_mapping("/project-overview")
    @pre_authorize(READ)
    async def report_project_overview(
        self, project: QueryParam[str], format: QueryParam[str | None] = None, as_of: QueryParam[str | None] = None
    ) -> Response:
        _present(as_of)
        project_id = query_id(project, "prj", "project")
        if project_id is None:
            raise ValidationFailed("Name the project.", errors=[("/query/project", "required")])
        query = ReportProjectOverview(current_principal(), project_id, markdown_wanted(format))
        return _answer(await self._queries.query(query))

    @get_mapping("/who")
    @pre_authorize(READ)
    async def report_who(
        self,
        project: QueryParam[str | None] = None,
        team: QueryParam[str | None] = None,
        format: QueryParam[str | None] = None,
    ) -> Response:
        query = ReportWho(
            current_principal(),
            query_id(project, "prj", "project"),
            query_id(team, "team", "team"),
            markdown_wanted(format),
        )
        return _answer(await self._queries.query(query))

    @get_mapping("/standup")
    @pre_authorize(READ)
    async def report_standup(
        self,
        since: QueryParam[str],
        project: QueryParam[str | None] = None,
        member: QueryParam[str | None] = None,
        tz: QueryParam[str | None] = None,
        format: QueryParam[str | None] = None,
    ) -> Response:
        moment = query_time(since, "since")
        assert moment is not None  # noqa: S101 - since is required
        query = ReportStandup(
            current_principal(),
            moment,
            query_id(project, "prj", "project"),
            query_id(member, "mbr", "member"),
            tz,
            markdown_wanted(format),
        )
        return _answer(await self._queries.query(query))

    @get_mapping("/project")
    @pre_authorize(READ)
    async def report_project(
        self,
        days: QueryParam[int],
        project: QueryParam[str | None] = None,
        initiative: QueryParam[str | None] = None,
        format: QueryParam[str | None] = None,
    ) -> Response:
        query = ReportProject(
            current_principal(),
            days,
            query_id(project, "prj", "project"),
            query_id(initiative, "ini", "initiative"),
            markdown_wanted(format),
        )
        return _answer(await self._queries.query(query))

    @get_mapping("/overview")
    @pre_authorize(READ)
    async def report_overview(
        self,
        format: QueryParam[str | None] = None,
    ) -> Response:
        return _answer(await self._queries.query(ReportOverview(current_principal(), markdown_wanted(format))))
