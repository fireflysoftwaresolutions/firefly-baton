"""The knowledge context's records as the contract writes them (``Lesson``, ``LessonPage``, ``LessonRecall``,
``Briefing``), shared by REST, MCP and the hook endpoints.

A page reads the members it names in one batch (``References.book``) and the devkit ids of the lessons it points
to in one more; free text comes as ``AuthoredText`` with the frame agents receive.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

from pyfly.container import service

from baton_protocol.canonical import format_time
from baton_protocol.ids import encode
from baton_server.knowledge.application.briefing import LIVE_SHOWN, SHOWN, TTL_MS, Briefing
from baton_server.knowledge.application.lessons import LessonPage, Recalled
from baton_server.knowledge.application.ports import LessonRepository
from baton_server.knowledge.domain.lessons import Lesson
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.references import ReferenceBook, References
from baton_server.shared.kernel.text import frame
from baton_server.work.application.api import WorkApi

type Body = dict[str, Any]

TEXT_LIMIT = 10_000


def _authored(text: TextField | None, book: ReferenceBook, label: str | None = None) -> Body | None:
    if text is None:
        return None
    author = book.member(text.author_member_id)
    name = str(author["display_name"]) if author is not None else (label or "unknown")
    return {"text": text.text, "author": author, "framed": frame(text.text, name, None, TEXT_LIMIT)}


def _id(prefix: str, value: uuid.UUID | None) -> str | None:
    return encode(prefix, value) if value is not None else None


def _members(lessons: Sequence[Lesson]) -> list[uuid.UUID]:
    found: list[uuid.UUID] = []
    for lesson in lessons:
        texts = (lesson.prevention, lesson.happened, lesson.cause, lesson.fix, lesson.detection)
        found.extend(text.author_member_id for text in texts if text is not None and text.author_member_id)
    return found


@service
class KnowledgeBodies:
    def __init__(self, references: References, lessons: LessonRepository, work: WorkApi) -> None:
        self._references = references
        self._lessons = lessons
        self._work = work

    async def lessons(self, org_id: uuid.UUID, lessons: Sequence[Lesson]) -> list[Body]:
        book = await self._references.book(org_id, members=_members(lessons))
        pointed = {x for lesson in lessons for x in (lesson.superseded_by_lesson_id, lesson.merged_into_lesson_id) if x}
        names = await self._lessons.human_ids(org_id, pointed) if pointed else {}
        return [self._lesson(lesson, book, names) for lesson in lessons]

    async def lesson(self, lesson: Lesson) -> Body:
        return (await self.lessons(lesson.org_id, [lesson]))[0]

    async def lesson_page(self, org_id: uuid.UUID, page: LessonPage) -> Body:
        return {"items": await self.lessons(org_id, page.items), "next_cursor": page.next_cursor, "total": page.total}

    @staticmethod
    def _lesson(lesson: Lesson, book: ReferenceBook, names: dict[uuid.UUID, str] | Any) -> Body:
        label = lesson.author_label
        return {
            "id": lesson.human_id,
            "uuid": encode("lsn", lesson.id),
            "scope": {
                "kind": lesson.scope_kind.value,
                "project": _id("prj", lesson.project_id),
                "initiative": _id("ini", lesson.initiative_id),
            },
            "title": lesson.title,
            "kind": lesson.kind,
            "severity": lesson.severity.value,
            "status": lesson.status.value,
            "occurrences": lesson.occurrences,
            "happened": _authored(lesson.happened, book, label),
            "cause": _authored(lesson.cause, book, label),
            "fix": _authored(lesson.fix, book, label),
            "prevention": _authored(lesson.prevention, book, label),
            "detection": _authored(lesson.detection, book, label),
            "prevention_kind": lesson.prevention_kind,
            "prevention_ref": lesson.prevention_ref,
            "anchors": {
                "files": list(lesson.anchors.files),
                "commands": list(lesson.anchors.commands),
                "errors": list(lesson.anchors.errors),
                "activities": list(lesson.anchors.activities),
                "stack": list(lesson.anchors.stack),
            },
            "first_seen": lesson.first_seen.isoformat(),
            "last_seen": lesson.last_seen.isoformat(),
            "superseded_by": names.get(lesson.superseded_by_lesson_id) if lesson.superseded_by_lesson_id else None,
            "merged_into": names.get(lesson.merged_into_lesson_id) if lesson.merged_into_lesson_id else None,
            "author_label": label,
            "imported": lesson.imported,
            "recorded_by": _id("mbr", lesson.recorded_by_member_id),
            "recorded_trust": lesson.recorded_trust.value,
            "confirmed_by": _id("mbr", lesson.confirmed_by_member_id),
            "confirmed_at": format_time(lesson.confirmed_at) if lesson.confirmed_at is not None else None,
            "shared": lesson.shared,
            "version": lesson.version,
        }

    async def recalled(self, org_id: uuid.UUID, recalled: Sequence[Recalled]) -> list[Body]:
        """``LessonRecall`` bodies: what to do, the anchor that matched, and how the lesson reached baton."""
        book = await self._references.book(org_id, members=_members([r.lesson for r in recalled]))
        bodies: list[Body] = []
        for item in recalled:
            lesson = item.lesson
            bodies.append(
                {
                    "lesson": lesson.human_id,
                    "title": lesson.title,
                    "prevention": _authored(lesson.prevention, book, lesson.author_label),
                    "prevention_kind": lesson.prevention_kind,
                    "prevention_ref": lesson.prevention_ref,
                    "anchor_kind": item.anchor_kind,
                    "anchor": item.anchor,
                    "recorded_trust": lesson.recorded_trust.value,
                    "confirmed_by": _id("mbr", lesson.confirmed_by_member_id),
                }
            )
        return bodies

    async def briefing(self, org_id: uuid.UUID, briefing: Briefing) -> Body:
        """The contract's ``Briefing``: the text form and each list's first five (three live sessions, D649) as their
        owners' bodies (the other contexts' lists come as bodies already), with the count of the rest per list."""
        note = briefing.note_current_state
        book = await self._references.book(
            org_id, members=[note.text.author_member_id] if note is not None and note.text.author_member_id else []
        )
        return {
            "session": encode("ses", briefing.session_id),
            "project": _id("prj", briefing.project_id),
            "coordinated": briefing.coordinated,
            "text": briefing.text,
            "pending_handoffs": list(briefing.pending_handoffs.items[:SHOWN]),
            "note_current_state": _authored(note.text, book) if note is not None else None,
            "now_items": await self._work.item_bodies(org_id, briefing.now_items.items[:SHOWN]),
            "locked_by_others": await self._work.item_bodies(org_id, briefing.locked_by_others.items[:SHOWN]),
            "live_sessions": list(briefing.live_sessions.items[:LIVE_SHOWN]),
            "claims_by_others": list(briefing.claims_by_others.items[:SHOWN]),
            "lessons": await self.recalled(org_id, briefing.lessons),
            "recent_decisions": list(briefing.recent_decisions.items[:SHOWN]),
            "accepted_handoffs": list(briefing.accepted_handoffs.items[:SHOWN]),
            "adopted_claims": list(briefing.adopted_claims.items[:SHOWN]),
            "agent_notices": [
                {"kind": notice.kind, "ref": notice.ref, "summary": notice.summary, "at": format_time(notice.at)}
                for notice in briefing.agent_notices.items[:SHOWN]
            ],
            "counts": briefing.counts,
            "ttl_ms": TTL_MS,
        }
