"""Lessons and their recall marks on PostgreSQL (data-model.md, "Knowledge"), as pyfly ``@repository`` classes, one
per port and each the one writer of its table.

A lesson's texts are referenced by id and read back as ``TextField`` values; its anchors are five text arrays.
``shared`` is the stored generated column of D47 (recorded by a person, or confirmed by one). Lists are newest
first, ``(created_at, id)`` as ``listLessons`` declares; recall, and the count of the lessons that wait for a person
(the Inbox's lessons ask, D493), read the active lessons through ``lessons_active_ix``, whose status predicate the
queries repeat as literals.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from pyfly.container import repository
from pyfly.data.relational.sqlalchemy import Repository, Specification
from pyfly.data.relational.upsert import upsert
from sqlalchemy import Table, Text, Uuid, and_, column, func, insert, literal_column, or_, select, table, text

from baton_server.knowledge.adapters.persistence.models import LessonModel, LessonRecallMarkModel
from baton_server.knowledge.application.ports import (
    LessonQuery,
    LessonRepository,
    OrganizationPeople,
    RecallMarks,
    WaitingLessons,
)
from baton_server.knowledge.domain.lessons import Lesson, LessonAnchors, LessonStatus, ScopeKind, Severity
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.pagination import Page, PageRequest
from baton_server.shared.kernel.principal import OrgRole
from baton_server.shared.persistence.notify import Channel, notify_on
from baton_server.shared.persistence.pages import bound, page_of, position, sort
from baton_server.shared.persistence.positions import AsOfReader, Moment, page_as_of
from baton_server.shared.persistence.records import text_fields, text_id, write_versioned

ACTIVE = tuple(status.value for status in LessonStatus if status is not LessonStatus.RETIRED)
# One transaction lock per project's lessons ask, in ascending key order: PostgreSQL evaluates a volatile function of
# the select list after ORDER BY.
_LOCK_ASKS = text(
    "SELECT s.key, pg_advisory_xact_lock(s.key) "
    "FROM (SELECT DISTINCT hashtextextended('baton:lessons-ask:' || CAST(:org_id AS text) || ':' || "
    "project, 0) AS key FROM unnest(CAST(:projects AS text[])) AS project) AS s "
    "ORDER BY s.key"
)
TEXTS = ("happened", "cause", "fix", "prevention", "detection")


def _table(model: type[Any]) -> Table:
    table = model.__table__
    if not isinstance(table, Table):
        raise TypeError(f"{model.__name__} is not mapped to a table")
    return table


def _words(*values: str) -> list[Any]:
    return [literal_column(f"'{value}'") for value in values]  # enum values (lowercase words), never input


def _lesson(row: LessonModel, texts: Mapping[uuid.UUID, TextField]) -> Lesson:
    def text(name: str) -> TextField | None:
        found = getattr(row, f"{name}_text_id")
        return texts[found] if found is not None else None

    return Lesson(
        id=row.id,
        org_id=row.org_id,
        human_id=row.human_id,
        scope_kind=ScopeKind(row.scope_kind),
        project_id=row.project_id,
        initiative_id=row.initiative_id,
        title=row.title,
        kind=row.kind,
        severity=Severity(row.severity),
        prevention=text("prevention"),  # None for a lesson prevented by a kind and a reference (D223)
        first_seen=row.first_seen,
        last_seen=row.last_seen,
        created_at=row.created_at,
        recorded_trust=TrustLevel(row.recorded_trust),
        recorded_by_member_id=row.recorded_by_member_id,
        status=LessonStatus(row.status),
        occurrences=row.occurrences,
        happened=text("happened"),
        cause=text("cause"),
        fix=text("fix"),
        detection=text("detection"),
        prevention_kind=row.prevention_kind,
        prevention_ref=row.prevention_ref,
        anchors=LessonAnchors(
            files=tuple(row.anchor_files or ()),
            commands=tuple(row.anchor_commands or ()),
            errors=tuple(row.anchor_errors or ()),
            activities=tuple(row.anchor_activities or ()),
            stack=tuple(row.anchor_stack or ()),
        ),
        superseded_by_lesson_id=row.superseded_by_lesson_id,
        merged_into_lesson_id=row.merged_into_lesson_id,
        author_label=row.author_label,
        confirmed_by_member_id=row.confirmed_by_member_id,
        confirmed_at=row.confirmed_at,
        imported=row.imported,
        version=row.version,
    )


def _values(lesson: Lesson) -> dict[str, Any]:
    return {
        "org_id": lesson.org_id,
        "id": lesson.id,
        "human_id": lesson.human_id,
        "scope_kind": lesson.scope_kind.value,
        "project_id": lesson.project_id,
        "initiative_id": lesson.initiative_id,
        "title": lesson.title,
        "kind": lesson.kind,
        "severity": lesson.severity.value,
        "status": lesson.status.value,
        "occurrences": lesson.occurrences,
        "happened_text_id": text_id(lesson.happened, "lessons.happened_text_id"),
        "cause_text_id": text_id(lesson.cause, "lessons.cause_text_id"),
        "fix_text_id": text_id(lesson.fix, "lessons.fix_text_id"),
        "prevention_text_id": text_id(lesson.prevention, "lessons.prevention_text_id"),
        "detection_text_id": text_id(lesson.detection, "lessons.detection_text_id"),
        "prevention_kind": lesson.prevention_kind,
        "prevention_ref": lesson.prevention_ref,
        "anchor_files": list(lesson.anchors.files),
        "anchor_commands": list(lesson.anchors.commands),
        "anchor_errors": list(lesson.anchors.errors),
        "anchor_activities": list(lesson.anchors.activities),
        "anchor_stack": list(lesson.anchors.stack),
        "first_seen": lesson.first_seen,
        "last_seen": lesson.last_seen,
        "superseded_by_lesson_id": lesson.superseded_by_lesson_id,
        "merged_into_lesson_id": lesson.merged_into_lesson_id,
        "author_label": lesson.author_label,
        "imported": lesson.imported,
        "recorded_by_member_id": lesson.recorded_by_member_id,
        "recorded_trust": lesson.recorded_trust.value,
        "confirmed_by_member_id": lesson.confirmed_by_member_id,
        "confirmed_at": lesson.confirmed_at,
        "created_at": lesson.created_at,
    }


def _scoped(root: Any, projects: Collection[uuid.UUID], initiatives: Collection[uuid.UUID]) -> Any:
    """Global lessons, and lessons of these projects and initiatives."""
    scopes: list[Any] = [root.scope_kind == literal_column(f"'{ScopeKind.GLOBAL.value}'")]
    if projects:
        scopes.append(
            and_(
                root.scope_kind == literal_column(f"'{ScopeKind.PROJECT.value}'"), root.project_id.in_(sorted(projects))
            )
        )
    if initiatives:
        scopes.append(
            and_(
                root.scope_kind == literal_column(f"'{ScopeKind.INITIATIVE.value}'"),
                root.initiative_id.in_(sorted(initiatives)),
            )
        )
    return or_(*scopes)


def _matching(root: Any, org_id: uuid.UUID, query: LessonQuery) -> list[Any]:
    criteria: list[Any] = [root.org_id == org_id, _scoped(root, query.visible_projects, query.visible_initiatives)]
    if query.project_id is not None:
        criteria.append(root.project_id == query.project_id)
    if query.status is not None:
        criteria.append(root.status == query.status.value)
    if query.scope is not None:
        criteria.append(root.scope_kind == query.scope.value)
    if query.shared is not None:
        criteria.append(root.shared.is_(query.shared))
    if query.recorded_by_member_id is not None:
        criteria.append(root.recorded_by_member_id == query.recorded_by_member_id)
    if query.recorded_trust is not None:
        criteria.append(root.recorded_trust == query.recorded_trust.value)
    if query.text:
        pattern = "%" + query.text.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        criteria.append(
            or_(func.lower(root.title).like(pattern, escape="\\"), func.lower(root.human_id).like(pattern, escape="\\"))
        )
    return criteria


@repository
class SqlLessons(Repository[LessonModel, tuple[uuid.UUID, uuid.UUID]], LessonRepository):
    """Lessons learned from mistakes (R29, devkit's ``L-…`` records)."""

    async def _lessons(self, org_id: uuid.UUID, rows: Sequence[LessonModel]) -> list[Lesson]:
        ids = [getattr(row, f"{name}_text_id") for row in rows for name in TEXTS]
        texts = await text_fields(self._require_session(), org_id, ids)
        return [_lesson(row, texts) for row in rows]

    async def _where(self, org_id: uuid.UUID, *criteria: Any, order: Sequence[Any] = ()) -> list[Lesson]:
        rows = list(
            await self._require_session().scalars(
                select(LessonModel)
                .where(LessonModel.org_id == org_id, *criteria)
                .order_by(*order, LessonModel.id)
                .execution_options(populate_existing=True)
            )
        )
        return await self._lessons(org_id, rows)

    async def _then(self, org_id: uuid.UUID, moment: Moment, where: Any) -> Lesson | None:
        """The one lesson ``where`` names as it stood at ``moment``."""
        past = await AsOfReader(self._require_session()).one(
            LessonModel, moment, lambda t: and_(t.c.org_id == org_id, where(t.c))
        )
        found = await self._lessons(org_id, [past] if past is not None else [])
        return found[0] if found else None

    async def get(self, org_id: uuid.UUID, lesson_id: uuid.UUID, *, moment: Moment | None = None) -> Lesson | None:
        if moment is not None:
            return await self._then(org_id, moment, lambda c: c.id == lesson_id)
        found = await self._where(org_id, LessonModel.id == lesson_id)
        return found[0] if found else None

    async def get_by_human_id(self, org_id: uuid.UUID, human_id: str, *, moment: Moment | None = None) -> Lesson | None:
        if moment is not None:
            return await self._then(org_id, moment, lambda c: c.human_id == human_id)
        found = await self._where(org_id, LessonModel.human_id == human_id)
        return found[0] if found else None

    async def add(self, lesson: Lesson) -> None:
        """Insert the lesson; every replica's lesson cache empties for its organization once this commits."""
        session = self._require_session()
        await session.execute(insert(LessonModel).values(**_values(lesson), version=lesson.version))
        await notify_on(session, Channel.LESSONS_CHANGED, str(lesson.org_id))

    async def save(self, lesson: Lesson, *, based_on: int) -> None:  # pyright: ignore[reportIncompatibleMethodOverride] - the port's save
        """Update the lesson from ``based_on``; every replica's lesson cache empties for its organization once this
        commits."""
        values = {
            name: value
            for name, value in _values(lesson).items()
            if name not in ("org_id", "id", "human_id", "created_at")
        }
        session = self._require_session()
        await write_versioned(
            session,
            LessonModel,
            {"org_id": lesson.org_id, "id": lesson.id},
            {**values, "version": lesson.version},
            based_on=based_on,
        )
        await notify_on(session, Channel.LESSONS_CHANGED, str(lesson.org_id))

    async def list(
        self, org_id: uuid.UUID, query: LessonQuery, page: PageRequest, *, moment: Moment | None = None
    ) -> Page[Lesson]:
        """``listLessons``: newest first, then id ascending; as of ``moment``, the lessons as they stood then."""
        if moment is not None:
            past = await page_as_of(
                self._require_session(),
                LessonModel,
                moment,
                lambda t: and_(*_matching(t.c, org_id, query)),
                page,
                org_id=org_id,
                sort_property="created_at",
                item=lambda row: row,
                descending=True,
            )
            return Page(await self._lessons(org_id, list(past.items)), past.next_cursor)
        order = sort("created_at")
        after = position(page, LessonModel, org_id=org_id, sort_property="created_at")
        spec: Specification[LessonModel] = Specification(
            lambda root, statement: statement.where(*_matching(root, org_id, query))
        )
        window = await self.scroll(order, after, size=page.limit, spec=bound(spec, after, order))
        lessons = {lesson.id: lesson for lesson in await self._lessons(org_id, window.items)}
        return page_of(window, lambda row: lessons[row.id], sort_property="created_at")

    async def human_ids(self, org_id: uuid.UUID, lesson_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]:
        """The ``L-…`` ids of these lessons; unknown ids are left out."""
        if not lesson_ids:
            return {}
        rows = await self._require_session().execute(
            select(LessonModel.id, LessonModel.human_id).where(
                LessonModel.org_id == org_id, LessonModel.id.in_(sorted(lesson_ids))
            )
        )
        return {row.id: row.human_id for row in rows}

    async def count(self, org_id: uuid.UUID, query: LessonQuery, *, moment: Moment | None = None) -> int:  # pyright: ignore[reportIncompatibleMethodOverride] - the port's count
        """Every lesson ``list`` returns across its pages (as of ``moment`` when given)."""
        if moment is not None:
            past = (
                AsOfReader(self._require_session())
                .union(LessonModel, moment, lambda t: and_(*_matching(t.c, org_id, query)))
                .subquery("as_of")
            )
            return int(await self._require_session().scalar(select(func.count()).select_from(past)) or 0)
        found = await self._require_session().scalar(
            select(func.count()).select_from(LessonModel).where(*_matching(LessonModel, org_id, query))
        )
        return int(found or 0)

    async def active(
        self, org_id: uuid.UUID, project_ids: Collection[uuid.UUID], initiative_ids: Collection[uuid.UUID]
    ) -> Sequence[Lesson]:
        """Open, dormant and prevented lessons, global or of these projects and initiatives, newest first
        (``lessons_active_ix``)."""
        return await self._where(
            org_id,
            LessonModel.status.in_(_words(*ACTIVE)),
            _scoped(LessonModel, project_ids, initiative_ids),
            order=[LessonModel.created_at.desc()],
        )

    async def waiting(
        self, org_id: uuid.UUID, project_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, WaitingLessons]:
        """Per project, its unshared lessons that have not ended and the earliest one's ``created_at``, in one
        statement through ``lessons_active_ix``."""
        if not project_ids:
            return {}
        rows = await self._require_session().execute(
            select(LessonModel.project_id, func.count(), func.min(LessonModel.created_at))
            .where(
                LessonModel.org_id == org_id,
                LessonModel.scope_kind == literal_column(f"'{ScopeKind.PROJECT.value}'"),
                LessonModel.project_id.in_(sorted(project_ids)),
                LessonModel.status.in_(_words(*ACTIVE)),
                LessonModel.shared.is_(False),
            )
            .group_by(LessonModel.project_id)
        )
        return {project: WaitingLessons(int(count), since) for project, count, since in rows if project is not None}

    async def lock_waiting(self, org_id: uuid.UUID, project_ids: Collection[uuid.UUID]) -> None:
        """``hashtextextended('baton:lessons-ask:' || org_id || ':' || project_id, 0)`` of each project, all in one
        statement in ascending key order, held until the transaction ends."""
        if project_ids:
            await self._require_session().execute(
                _LOCK_ASKS, {"org_id": str(org_id), "projects": [str(project) for project in sorted(project_ids)]}
            )


@repository
class SqlRecallMarks(Repository[LessonRecallMarkModel, tuple[uuid.UUID, uuid.UUID, uuid.UUID]], RecallMarks):
    """When a session last saw each lesson, so recall shows one at most once an hour (R29.3)."""

    async def recent(
        self, org_id: uuid.UUID, session_id: uuid.UUID, lesson_ids: Collection[uuid.UUID], since: dt.datetime
    ) -> set[uuid.UUID]:
        """The lessons the session saw at or after ``since`` (the primary key)."""
        if not lesson_ids:
            return set()
        rows = await self._require_session().scalars(
            select(LessonRecallMarkModel.lesson_id).where(
                LessonRecallMarkModel.org_id == org_id,
                LessonRecallMarkModel.session_id == session_id,
                LessonRecallMarkModel.lesson_id.in_(sorted(lesson_ids)),
                LessonRecallMarkModel.last_at >= since,
            )
        )
        return set(rows)

    async def mark(
        self, org_id: uuid.UUID, session_id: uuid.UUID, lesson_ids: Collection[uuid.UUID], at: dt.datetime
    ) -> None:
        """``last_at`` of each lesson, moved forward only (a replayed recall never moves it back)."""
        session = self._require_session()
        for lesson_id in sorted(lesson_ids):
            await upsert(
                session,
                _table(LessonRecallMarkModel),
                {"org_id": org_id, "session_id": session_id, "lesson_id": lesson_id, "last_at": at},
                key=("org_id", "session_id", "lesson_id"),
                where=lambda old, new: old.last_at < new.last_at,
            )


_members = table(
    "members",
    column("org_id", Uuid()),
    column("id", Uuid()),
    column("kind", Text()),
    column("status", Text()),
    column("org_role", Text()),
    schema="baton",
)
"""Identity's members, read by name for the organization roles a lessons ask needs (layout.md)."""


@repository
class SqlPeopleRoles(Repository[LessonModel, tuple[uuid.UUID, uuid.UUID]], OrganizationPeople):
    """The organization roles of the people a lessons ask may name: one statement on the members' primary key for
    exactly those people, never the whole organization."""

    async def roles_of(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, OrgRole]:
        wanted = sorted(set(member_ids), key=str)
        if not wanted:
            return {}
        rows = await self._require_session().execute(
            select(_members.c.id, _members.c.org_role).where(
                _members.c.org_id == org_id,
                _members.c.id.in_(wanted),
                _members.c.kind == literal_column("'person'"),
                _members.c.status == literal_column("'active'"),
            )
        )
        return {member_id: OrgRole(role) for member_id, role in rows}
