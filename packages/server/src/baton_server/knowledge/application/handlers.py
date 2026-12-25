"""The knowledge context's command and query handlers on pyfly's buses.

Each is one unit of work (commands in READ COMMITTED inside the command gateway's unit, queries read-only); the
use case is the service's, and the handler renders its answer as the contract's body in the same unit.
"""

from __future__ import annotations

from pyfly.container import service
from pyfly.cqrs import CommandHandler, QueryHandler, command_handler, query_handler
from pyfly.data import Isolation, transactional

from baton_server.knowledge.application.bodies import Body, KnowledgeBodies
from baton_server.knowledge.application.commands import (
    ConfirmLesson,
    ConfirmLessons,
    CreateLesson,
    GetLesson,
    ListLessons,
    MergeLessons,
    RecallLessons,
    RecurLesson,
    ReportOverview,
    ReportProject,
    ReportProjectOverview,
    ReportStandup,
    ReportTeam,
    ReportWho,
    RetireLesson,
    SupersedeLesson,
    UpdateLesson,
)
from baton_server.knowledge.application.lessons import LessonService
from baton_server.knowledge.application.report_bodies import ReportBodies, standup_body, who_body
from baton_server.knowledge.application.reports import (
    ReportService,
    overview_markdown,
    project_markdown,
    project_overview_markdown,
    standup_markdown,
    team_markdown,
    who_markdown,
)
from baton_server.knowledge.domain.recall import PER_ANSWER, RecallQuery
from baton_server.portfolio.application.api import PortfolioApi


class _LessonHandler:
    def __init__(self, lessons: LessonService, bodies: KnowledgeBodies) -> None:
        super().__init__()
        self._lessons = lessons
        self._bodies = bodies


@command_handler
@service
class CreateLessonHandler(_LessonHandler, CommandHandler[CreateLesson, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: CreateLesson) -> Body:
        lesson = await self._lessons.create_lesson(
            command.principal,
            scope_kind=command.scope_kind,
            project_id=command.project_id,
            initiative_id=command.initiative_id,
            title=command.title,
            kind=command.kind,
            severity=command.severity,
            texts=command.texts,
            anchors=command.anchors,
        )
        return await self._bodies.lesson(lesson)


@command_handler
@service
class UpdateLessonHandler(_LessonHandler, CommandHandler[UpdateLesson, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: UpdateLesson) -> Body:
        lesson = await self._lessons.update_lesson(
            command.principal,
            command.lesson,
            based_on=command.based_on,
            why=command.why,
            title=command.title,
            severity=command.severity,
            status=command.status,
            texts=command.texts,
            prevention_kind=command.prevention_kind,
            prevention_ref=command.prevention_ref,
            anchors=command.anchors,
        )
        return await self._bodies.lesson(lesson)


@command_handler
@service
class RecurLessonHandler(_LessonHandler, CommandHandler[RecurLesson, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: RecurLesson) -> Body:
        lesson = await self._lessons.recur_lesson(
            command.principal, command.lesson, evidence=command.evidence, session_id=command.session_id
        )
        return await self._bodies.lesson(lesson)


@command_handler
@service
class SupersedeLessonHandler(_LessonHandler, CommandHandler[SupersedeLesson, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: SupersedeLesson) -> Body:
        lesson = await self._lessons.supersede_lesson(
            command.principal, command.lesson, by=command.by, reason=command.reason
        )
        return await self._bodies.lesson(lesson)


@command_handler
@service
class RetireLessonHandler(_LessonHandler, CommandHandler[RetireLesson, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: RetireLesson) -> Body:
        lesson = await self._lessons.retire_lesson(command.principal, command.lesson, reason=command.reason)
        return await self._bodies.lesson(lesson)


@command_handler
@service
class ConfirmLessonHandler(_LessonHandler, CommandHandler[ConfirmLesson, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: ConfirmLesson) -> Body:
        lesson = await self._lessons.confirm_lesson(command.principal, command.lesson, based_on=command.based_on)
        return await self._bodies.lesson(lesson)


@command_handler
@service
class ConfirmLessonsHandler(_LessonHandler, CommandHandler[ConfirmLessons, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: ConfirmLessons) -> Body:
        confirmed = await self._lessons.confirm_lessons(
            command.principal,
            project_id=command.project_id,
            expected_count=command.expected_count,
            lessons=command.lessons or None,
            recorded_by=command.recorded_by,
            recorded_trust=command.recorded_trust,
        )
        return {"confirmed": confirmed}


@command_handler
@service
class MergeLessonsHandler(_LessonHandler, CommandHandler[MergeLessons, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: MergeLessons) -> Body:
        lesson = await self._lessons.merge_lessons(
            command.principal, keep=command.keep, merge=command.merge, reason=command.reason
        )
        return await self._bodies.lesson(lesson)


@command_handler
@service
class RecallLessonsHandler(_LessonHandler, CommandHandler[RecallLessons, Body]):
    @transactional(isolation=Isolation.READ_COMMITTED)
    async def do_handle(self, command: RecallLessons) -> Body:
        query = RecallQuery(command.paths, command.commands, command.errors, command.kind_of_work)
        recalled = await self._lessons.recall(
            command.principal,
            session_id=command.session_id,
            project_id=command.project_id,
            query=query,
            limit=command.limit or PER_ANSWER,
            surface="rest",
        )
        return {"lessons": await self._bodies.recalled(command.principal.org_id, recalled)}


@query_handler
@service
class GetLessonHandler(_LessonHandler, QueryHandler[GetLesson, Body]):
    @transactional(read_only=True)
    async def do_handle(self, query: GetLesson) -> Body:
        return await self._bodies.lesson(await self._lessons.lesson(query.principal, query.lesson, moment=query.moment))


@query_handler
@service
class ListLessonsHandler(_LessonHandler, QueryHandler[ListLessons, Body]):
    @transactional(read_only=True)
    async def do_handle(self, query: ListLessons) -> Body:
        page = await self._lessons.list_lessons(
            query.principal,
            limit=query.limit,
            cursor=query.cursor,
            project_id=query.project_id,
            status=query.status,
            scope=query.scope,
            text=query.text,
            shared=query.shared,
            recorded_by=query.recorded_by,
            recorded_trust=query.recorded_trust,
            moment=query.moment,
        )
        return await self._bodies.lesson_page(query.principal.org_id, page)


# -- team views ------------------------------------------------------------------------------------------------------


class _ReportHandler:
    def __init__(self, reports: ReportService, bodies: ReportBodies, portfolio: PortfolioApi) -> None:
        super().__init__()
        self._reports = reports
        self._bodies = bodies
        self._portfolio = portfolio


@query_handler
@service
class ReportWhoHandler(_ReportHandler, QueryHandler[ReportWho, Body | str]):
    @transactional(read_only=True)
    async def do_handle(self, query: ReportWho) -> Body | str:
        report = await self._reports.who(
            query.principal,
            project_id=query.project_id,
            team_id=query.team_id,
            claims_per_session=query.claims_per_session,
            listed_bytes=query.listed_bytes,
            measure=query.measure,
            moment=query.moment,
        )
        return who_markdown(report) if query.markdown else who_body(report)


@query_handler
@service
class ReportStandupHandler(_ReportHandler, QueryHandler[ReportStandup, Body | str]):
    @transactional(read_only=True)
    async def do_handle(self, query: ReportStandup) -> Body | str:
        report = await self._reports.standup(
            query.principal,
            since=query.since,
            project_id=query.project_id,
            member_id=query.member_id,
            time_zone=query.time_zone,
            team_id=query.team_id,
            moment=query.moment,
        )
        if not query.markdown:
            return standup_body(report)
        ids = {entry.project_id for entry in report.entries if entry.project_id is not None}
        keys = {pid: info.key for pid, info in (await self._portfolio.projects(query.principal.org_id, ids)).items()}
        return standup_markdown(report, keys)


@query_handler
@service
class ReportProjectHandler(_ReportHandler, QueryHandler[ReportProject, Body | str]):
    @transactional(read_only=True)
    async def do_handle(self, query: ReportProject) -> Body | str:
        report = await self._reports.project_report(
            query.principal,
            project_id=query.project_id,
            initiative_id=query.initiative_id,
            days=query.days,
            moment=query.moment,
        )
        if not query.markdown:
            return await self._bodies.project(query.principal, report)
        org_id = query.principal.org_id
        if query.project_id is not None:
            found = await self._portfolio.projects(org_id, [query.project_id])
            title = found[query.project_id].key if query.project_id in found else "Project"
        else:
            slugs = await self._portfolio.initiative_slugs(org_id, [query.initiative_id] if query.initiative_id else [])
            title = next(iter(slugs.values()), "Initiative")
        return project_markdown(report, title)


@query_handler
@service
class ReportOverviewHandler(_ReportHandler, QueryHandler[ReportOverview, Body | str]):
    @transactional(read_only=True)
    async def do_handle(self, query: ReportOverview) -> Body | str:
        report = await self._reports.overview(query.principal, moment=query.moment)
        return overview_markdown(report) if query.markdown else await self._bodies.overview(query.principal, report)


@query_handler
@service
class ReportTeamHandler(_ReportHandler, QueryHandler[ReportTeam, Body | str]):
    @transactional(read_only=True)
    async def do_handle(self, query: ReportTeam) -> Body | str:
        report = await self._reports.team(query.principal, query.team_id)
        return team_markdown(report) if query.markdown else await self._bodies.team(query.principal, report)


@query_handler
@service
class ReportProjectOverviewHandler(_ReportHandler, QueryHandler[ReportProjectOverview, Body | str]):
    @transactional(read_only=True)
    async def do_handle(self, query: ReportProjectOverview) -> Body | str:
        report = await self._reports.project_overview(query.principal, query.project_id)
        if query.markdown:
            return project_overview_markdown(report)
        return await self._bodies.project_overview(query.principal, report)
