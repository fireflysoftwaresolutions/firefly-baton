"""The knowledge context's published interface (layout.md rule 3), in the caller's unit of work.

``integration/hooks`` asks for lessons to recall in a hook answer and for the session-start briefing; the
composition root passes ``note_facts`` to the portfolio as its ``NoteFactsSource`` and calls ``lessons_changed``
when ``NOTIFY baton_lessons_changed`` arrives from another replica.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from baton_server.knowledge.application.briefing import Briefing, BriefingService
from baton_server.knowledge.application.facts import ProjectNoteFacts
from baton_server.knowledge.application.lessons import LessonService, Recalled
from baton_server.knowledge.application.ports import LessonCache
from baton_server.knowledge.domain.recall import PER_ANSWER, RecallQuery
from baton_server.shared.kernel.principal import Principal

__all__ = ["Briefing", "KnowledgeApi", "RecallQuery", "Recalled"]


class KnowledgeApi:
    def __init__(
        self, lessons: LessonService, briefing: BriefingService, note_facts: ProjectNoteFacts, cache: LessonCache
    ) -> None:
        self.lessons = lessons
        self.briefing = briefing
        self.note_facts = note_facts
        self._cache = cache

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

    async def compose_briefing(self, principal: Principal, session_id: uuid.UUID) -> Briefing:
        return await self.briefing.compose(principal, session_id)

    async def lessons_changed(self, org_id: uuid.UUID) -> None:
        await self._cache.evict(org_id)
