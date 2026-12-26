"""The knowledge context's published interface (layout.md rule 3), in the caller's unit of work.

``integration/hooks`` asks for lessons to recall in a hook answer and for the session-start briefing; the
composition root passes ``note_facts`` to the portfolio as its ``NoteFactsSource`` and calls ``lessons_changed``
when ``NOTIFY baton_lessons_changed`` arrives from another replica; the devkit importer upserts lessons with
``import_lesson``.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from pyfly.container import service

from baton_server.knowledge.application.bodies import KnowledgeBodies
from baton_server.knowledge.application.briefing import Briefing, BriefingService
from baton_server.knowledge.application.facts import ProjectNoteFacts
from baton_server.knowledge.application.lessons import ImportHistory, LessonService, LessonText, Recalled
from baton_server.knowledge.application.ports import LessonCache
from baton_server.knowledge.domain.lessons import Lesson, LessonAnchors
from baton_server.knowledge.domain.recall import PER_ANSWER, RecallQuery
from baton_server.shared.kernel.principal import Principal

__all__ = [
    "Briefing",
    "ImportHistory",
    "KnowledgeApi",
    "Lesson",
    "LessonAnchors",
    "LessonText",
    "RecallQuery",
    "Recalled",
]


@service
class KnowledgeApi:
    def __init__(
        self,
        lessons: LessonService,
        briefing: BriefingService,
        note_facts: ProjectNoteFacts,
        cache: LessonCache,
        bodies: KnowledgeBodies,
    ) -> None:
        self.lessons = lessons
        self.briefing = briefing
        self.note_facts = note_facts
        self._cache = cache
        self._bodies = bodies

    async def recall(
        self,
        principal: Principal,
        *,
        session_id: uuid.UUID,
        paths: Sequence[str] = (),
        commands: Sequence[str] = (),
        errors: Sequence[str] = (),
        kind_of_work: str | None = None,
        surface: str = "hook",
    ) -> list[Recalled]:
        """At most three lessons for a hook answer, each at most once per session an hour (R29.3)."""
        query = RecallQuery(tuple(paths), tuple(commands), tuple(errors), kind_of_work)
        return await self.lessons.recall(
            principal, session_id=session_id, project_id=None, query=query, limit=PER_ANSWER, surface=surface
        )

    async def recall_bodies(
        self,
        principal: Principal,
        *,
        session_id: uuid.UUID,
        paths: Sequence[str] = (),
        commands: Sequence[str] = (),
        errors: Sequence[str] = (),
        kind_of_work: str | None = None,
        surface: str = "hook",
    ) -> list[dict[str, Any]]:
        """``recall`` as the contract's ``LessonRecall`` bodies, for a hook answer or a session start."""
        recalled = await self.recall(
            principal,
            session_id=session_id,
            paths=paths,
            commands=commands,
            errors=errors,
            kind_of_work=kind_of_work,
            surface=surface,
        )
        return await self._bodies.recalled(principal.org_id, recalled)

    async def compose_briefing(
        self,
        principal: Principal,
        session_id: uuid.UUID,
        *,
        reserve: int = 0,
        adopted: Sequence[uuid.UUID] = (),
        adopting: int = 0,
        recall: bool = False,
    ) -> Briefing:
        return await self.briefing.compose(
            principal, session_id, reserve=reserve, adopted=adopted, adopting=adopting, recall=recall
        )

    async def briefing_body(
        self,
        principal: Principal,
        session_id: uuid.UUID,
        *,
        reserve: int = 0,
        adopted: Sequence[uuid.UUID] = (),
        adopting: int = 0,
        recall: bool = False,
    ) -> dict[str, Any]:
        """The session-start briefing as the contract's ``Briefing`` (``getBriefing``, the hook and MCP session
        start); its text leaves ``reserve`` characters for the fixed lines the hook answer adds after it. A start
        passes the claims it ``adopted`` and how many it is still ``adopting`` (claims.md P16), which the first
        line names and ``adopted_claims`` lists. Only a start passes ``recall``, which marks and journals the lessons
        shown; a read of the briefing writes nothing (D628)."""
        composed = await self.compose_briefing(
            principal, session_id, reserve=reserve, adopted=adopted, adopting=adopting, recall=recall
        )
        return await self._bodies.briefing(principal.org_id, composed)

    async def import_lesson(
        self,
        principal: Principal,
        *,
        human_id: str,
        author_member_id: uuid.UUID | None,
        agent_authored: bool,
        scope_kind: str,
        project_id: uuid.UUID | None,
        initiative_id: uuid.UUID | None,
        title: str,
        kind: str,
        severity: str,
        status: str,
        archived: bool,
        occurrences: int,
        prevention: str | None,
        prevention_ref: str | None,
        sections: Mapping[str, str],
        anchors: Mapping[str, Sequence[str]],
        first_seen: dt.date | None,
        last_seen: dt.date | None,
        original_time: dt.datetime | None,
        original_member: uuid.UUID | None,
        history: Sequence[ImportHistory] = (),
    ) -> tuple[uuid.UUID, bool]:
        """The devkit importer's lessons (D47, D67): an upsert by devkit id; the bool says the lesson is stored
        confirmed by the importing member."""
        return await self.lessons.import_lesson(
            principal,
            human_id=human_id,
            author_member_id=author_member_id,
            agent_authored=agent_authored,
            scope_kind=scope_kind,
            project_id=project_id,
            initiative_id=initiative_id,
            title=title,
            kind=kind,
            severity=severity,
            status=status,
            archived=archived,
            occurrences=occurrences,
            prevention=prevention,
            prevention_ref=prevention_ref,
            sections=sections,
            anchors=anchors,
            first_seen=first_seen,
            last_seen=last_seen,
            original_time=original_time,
            original_member=original_member,
            history=history,
        )

    async def lessons_changed(self, org_id: uuid.UUID) -> None:
        await self._cache.evict(org_id)
