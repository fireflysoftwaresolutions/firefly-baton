"""``/v1/reports`` (R31): who works on what, the standup, a project's or initiative's report and the overview, as
JSON or, with ``format=markdown``, as the Markdown of a handoff note (R31.5)."""

from __future__ import annotations

from typing import Any

from pyfly.container import rest_controller
from pyfly.cqrs import QueryBus
from pyfly.security import pre_authorize
from pyfly.web import QueryParam, get_mapping, request_mapping
from starlette.responses import Response

from baton_server.knowledge.application.commands import ReportOverview, ReportProject, ReportStandup, ReportWho
from baton_server.shared.kernel.errors import ValidationFailed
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


@rest_controller
@request_mapping("/v1/reports")
class ReportController:
    def __init__(self, queries: QueryBus) -> None:
        self._queries = queries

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
