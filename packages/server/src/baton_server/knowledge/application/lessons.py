"""Lesson use cases (R29.1 to R29.3, R29.6, R29.7, D47): record, read, change, recur, supersede, retire, merge,
confirm, and recall with its marks and journal entries.

Lessons of a project follow its visibility; global lessons are the organization's. Active lessons are cached per
replica under keys that start with the organization (C-BE-21) and the cache is evicted on every change.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from pyfly.container import component, service
from pyfly.data import Isolation
from pyfly.data.transaction import Propagation, TransactionTemplate

from baton_protocol.canonical import format_time
from baton_protocol.ids import InvalidTypeIdError, decode, is_human_id, is_typeid
from baton_protocol.problems import ProblemType
from baton_server.journal.application.api import AsOf, Journal
from baton_server.knowledge.application.asks import LessonAsks
from baton_server.knowledge.application.ports import LessonCache, LessonQuery, LessonRepository, RecallMarks, Sessions
from baton_server.knowledge.domain.lessons import (
    TEXT_LIMIT,
    ImportedLesson,
    Lesson,
    LessonAnchors,
    LessonChanges,
    LessonStatus,
    ScopeKind,
)
from baton_server.knowledge.domain.recall import PER_ANSWER, RECALL_WINDOW, RecallMatch, RecallQuery, match_lesson, rank
from baton_server.knowledge.domain.values import UNSET, Unset, parse_enum
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Conflict, Forbidden, NotFound, ValidationFailed
from baton_server.shared.kernel.events import ChainRef, DomainEvent, TextField
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import Principal, ProjectRole, Scope
from baton_server.shared.kernel.versions import require_version
from baton_server.work.application.api import DocumentKind, SearchDocument, WorkApi, new_human_id

REASON_LIMIT = 2_000
# devkit's lesson sections and the lesson texts they fill. Evidence has no field of its own: it is kept as the free
# text of the import's journal entry, so the lesson's history shows it.
EVIDENCE: Final = "Evidence"
IMPORTED_SECTIONS: Final = {
    "What happened": "happened",
    "Root cause": "cause",
    "Fix": "fix",
    "Prevention": "prevention",
    "Detection": "detection",
}
ANCHOR_KINDS: Final = ("files", "commands", "errors", "activities", "stack")
CONFIRM_BATCH = 500
MAX_CONFIRM = 10_000
MAX_RECALL = 10


def require_scope(principal: Principal, scope: Scope) -> None:
    if not principal.has_scope(scope):
        raise Forbidden(
            f"The token lacks the {scope.value} scope this operation needs.",
            slug=ProblemType.INSUFFICIENT_SCOPE,
            extensions={"scope": scope.value},
        )


@dataclass(frozen=True, slots=True)
class LessonText:
    """The free texts of a lesson as the caller sends them; ``None`` leaves a text out, ``""`` clears it."""

    happened: str | None = None
    cause: str | None = None
    fix: str | None = None
    prevention: str | None = None
    detection: str | None = None


@dataclass(frozen=True, slots=True)
class ImportHistory:
    """One devkit changelog entry, its actor mapped to a member or placeholder id."""

    version: int | None
    original_time: dt.datetime
    original_member: uuid.UUID | None
    change: str
    why: str | None


@dataclass(frozen=True, slots=True)
class LessonPage:
    items: list[Lesson]
    next_cursor: str | None
    total: int | None = None


@dataclass(frozen=True, slots=True)
class Recalled:
    lesson: Lesson
    anchor_kind: str
    anchor: str


@component
@dataclass(slots=True)
class LessonDeps:
    lessons: LessonRepository
    marks: RecallMarks
    cache: LessonCache
    portfolio: PortfolioApi
    work: WorkApi
    journal: Journal
    clock: DatabaseClock
    sessions: Sessions | None = None
    asks: LessonAsks | None = None


@service
class LessonService:
    def __init__(self, deps: LessonDeps) -> None:
        self._d = deps

    # -- shared steps --------------------------------------------------------------------------------------------

    async def _text(self, principal: Principal, field_name: str, text: str, limit: int) -> TextField:
        return await self._d.journal.store_text(
            principal.org_id, field_name, text, author_member_id=principal.member_id, limit=limit
        )

    async def _imported_text(
        self, principal: Principal, field_name: str, text: str, limit: int, author: uuid.UUID | None
    ) -> TextField:
        """A text of an imported lesson: as its original member wrote it, or by nobody when devkit names none;
        never by the importing member, whose journal entry records the import."""
        return await self._d.journal.store_text(
            principal.org_id, field_name, text, author_member_id=author, limit=limit
        )

    @staticmethod
    def _chain(lesson: Lesson) -> ChainRef:
        if lesson.project_id is not None:
            return ChainRef.project(lesson.project_id)
        if lesson.initiative_id is not None:
            return ChainRef.initiative(lesson.initiative_id)
        return ChainRef.organization(lesson.org_id)

    async def _record(self, principal: Principal, lesson: Lesson, events: Sequence[DomainEvent]) -> None:
        if events:
            await self._d.journal.record(
                principal.org_id, self._chain(lesson), events, principal.attribution(), project_id=lesson.project_id
            )

    def _asked(self, lesson: Lesson, waited: bool) -> None:
        """The Inbox's lessons ask follows a lesson that started or stopped waiting for a person (D493)."""
        if self._d.asks is not None:
            self._d.asks.lesson_changed(lesson, waited=waited)

    async def _changed(self, lesson: Lesson, waited: bool) -> None:
        """Keep the search document, the replica caches and the Inbox's lessons ask in step with the lesson;
        ``waited`` says whether it waited for a person's confirmation before this change."""
        if lesson.active:
            body = "\n".join(t.text for t in (lesson.prevention, lesson.happened, lesson.cause, lesson.fix) if t)
            await self._d.work.index(
                lesson.org_id,
                SearchDocument(
                    DocumentKind.LESSON,
                    lesson.id,
                    f"{lesson.human_id} {lesson.title}",
                    body[:100_000],
                    lesson.project_id,
                    lesson.initiative_id,
                    lesson.recorded_by_member_id,
                ),
            )
        else:
            await self._d.work.unindex(lesson.org_id, DocumentKind.LESSON, lesson.id)
        await self._d.cache.evict(lesson.org_id)
        self._asked(lesson, waited)

    async def _find(self, principal: Principal, ref: str, moment: AsOf | None) -> Lesson | None:
        if is_human_id(ref, "L"):
            return await self._d.lessons.get_by_human_id(principal.org_id, ref, moment=moment)
        if is_typeid(ref, "lsn"):
            try:
                return await self._d.lessons.get(principal.org_id, decode(ref, "lsn"), moment=moment)
            except InvalidTypeIdError:
                return None
        return None

    async def resolve_lesson(self, principal: Principal, ref: str, *, moment: AsOf | None = None) -> Lesson:
        """A lesson the caller may see: global, or of a visible project or initiative; and, unless shared, the
        caller's own (D47). As of ``moment``, the lesson as it stood then (404 ``did_not_exist_as_of`` when it was
        recorded later and the caller sees it now; today's rights decide)."""
        lesson = await self._find(principal, ref, moment)
        if lesson is None and moment is not None:
            present = await self._find(principal, ref, None)
            if present is not None and await self._visible(principal, present):
                raise NotFound.did_not_exist("lesson", moment.committed_at)
        if lesson is None or not await self._visible(principal, lesson):
            raise NotFound("lesson")
        return lesson

    async def writable_lesson(self, principal: Principal, ref: str) -> Lesson:
        """A lesson the caller may see and change: of a project they may work in, or of an initiative they are a
        member of; a viewer, and their agents, get 403 (ADR 0048). An organization's lessons take no project role."""
        lesson = await self.resolve_lesson(principal, ref)
        await self._scope(principal, lesson.scope_kind.value, lesson.project_id, lesson.initiative_id)
        return lesson

    async def _visible(self, principal: Principal, lesson: Lesson) -> bool:
        if lesson.project_id is not None:
            return lesson.project_id in await self._d.portfolio.visible_projects(principal)
        if lesson.initiative_id is not None:
            return lesson.initiative_id in await self._d.portfolio.initiatives(principal)
        return True

    async def _scope(
        self, principal: Principal, scope_kind: str, project_id: uuid.UUID | None, initiative_id: uuid.UUID | None
    ) -> ScopeKind:
        """The lesson's scope, after the right to write in it: a project's needs contributor (writable), an
        initiative's a member project the caller contributes to."""
        kind = parse_enum(ScopeKind, scope_kind, "/scope/kind")
        if kind is ScopeKind.PROJECT and project_id is not None:
            await self._d.portfolio.require_project(principal, project_id, ProjectRole.CONTRIBUTOR, writable=True)
        if kind is ScopeKind.INITIATIVE and initiative_id is not None:
            await self._d.portfolio.require_initiative(principal, initiative_id, write=True)
        return kind

    # -- use cases -----------------------------------------------------------------------------------------------

    async def create_lesson(
        self,
        principal: Principal,
        *,
        scope_kind: str,
        project_id: uuid.UUID | None,
        initiative_id: uuid.UUID | None,
        title: str,
        kind: str,
        severity: str,
        texts: LessonText,
        anchors: LessonAnchors,
        imported: bool = False,
        author_label: str | None = None,
        recorded_by: uuid.UUID | Unset | None = UNSET,
    ) -> Lesson:
        require_scope(principal, Scope.WORK)
        scope = await self._scope(principal, scope_kind, project_id, initiative_id)
        if texts.prevention is None or texts.prevention == "":
            raise ValidationFailed("A lesson states its prevention.", errors=[("/prevention", "required")])
        now = await self._d.clock.now()

        async def optional(field_name: str, value: str | None) -> TextField | None:
            return await self._text(principal, field_name, value, TEXT_LIMIT) if value else None

        lesson, events = Lesson.record(
            id=uuid7(),
            org_id=principal.org_id,
            human_id=new_human_id("lesson", now),
            scope_kind=scope,
            project_id=project_id,
            initiative_id=initiative_id,
            title=title,
            kind=kind,
            severity=severity,
            prevention=await self._text(principal, "prevention", texts.prevention, TEXT_LIMIT),
            happened=await optional("happened", texts.happened),
            cause=await optional("cause", texts.cause),
            fix=await optional("fix", texts.fix),
            detection=await optional("detection", texts.detection),
            anchors=anchors,
            recorded_by=principal.member_id if isinstance(recorded_by, Unset) else recorded_by,
            trust=principal.trust,
            now=now,
            imported=imported,
            author_label=author_label,
        )
        await self._d.lessons.add(lesson)
        await self._record(principal, lesson, events)
        await self._changed(lesson, waited=False)
        return lesson

    async def lesson(self, principal: Principal, ref: str, *, moment: AsOf | None = None) -> Lesson:
        require_scope(principal, Scope.READ)
        return await self.resolve_lesson(principal, ref, moment=moment)

    async def list_lessons(
        self,
        principal: Principal,
        *,
        limit: int | None,
        cursor: str | None,
        project_id: uuid.UUID | None = None,
        status: str | None = None,
        scope: str | None = None,
        text: str | None = None,
        shared: bool | None = None,
        recorded_by: uuid.UUID | None = None,
        recorded_trust: str | None = None,
        moment: AsOf | None = None,
    ) -> LessonPage:
        """``listLessons``; ``total`` counts every match across pages when the filter asks for unshared lessons, the
        count a bulk confirmation states (D62); as of ``moment``, the lessons as they stood then."""
        require_scope(principal, Scope.READ)
        query = LessonQuery(
            visible_projects=await self._d.portfolio.visible_projects(principal),
            visible_initiatives=frozenset(await self._d.portfolio.initiatives(principal)),
            project_id=project_id,
            status=parse_enum(LessonStatus, status, "/status") if status else None,
            scope=parse_enum(ScopeKind, scope, "/scope") if scope else None,
            text=text,
            shared=shared,
            recorded_by_member_id=recorded_by,
            recorded_trust=parse_enum(TrustLevel, recorded_trust, "/recorded_trust") if recorded_trust else None,
        )
        page = await self._d.lessons.list(principal.org_id, query, PageRequest.of(limit, cursor), moment=moment)
        total = await self._d.lessons.count(principal.org_id, query, moment=moment) if shared is False else None
        return LessonPage(list(page.items), page.next_cursor, total)

    async def update_lesson(
        self,
        principal: Principal,
        ref: str,
        *,
        based_on: int | None,
        why: str | None,
        title: str | Unset = UNSET,
        severity: str | Unset = UNSET,
        status: str | Unset = UNSET,
        texts: LessonText = LessonText(),
        prevention_kind: str | Unset = UNSET,
        prevention_ref: str | Unset = UNSET,
        anchors: LessonAnchors | Unset = UNSET,
    ) -> Lesson:
        require_scope(principal, Scope.WORK)
        lesson = await self.writable_lesson(principal, ref)

        async def text(field_name: str, value: str | None, current: TextField | None) -> TextField | Unset | None:
            if value is None:
                return UNSET
            if value == "":
                return None
            if current is not None and current.text == value:
                return current
            return await self._text(principal, field_name, value, TEXT_LIMIT)

        prevention = await text("prevention", texts.prevention, lesson.prevention)
        changes = LessonChanges(
            title=title,
            severity=severity,
            status=status,
            happened=await text("happened", texts.happened, lesson.happened),
            cause=await text("cause", texts.cause, lesson.cause),
            fix=await text("fix", texts.fix, lesson.fix),
            prevention=UNSET if prevention is None else prevention,
            detection=await text("detection", texts.detection, lesson.detection),
            prevention_kind=prevention_kind,
            prevention_ref=prevention_ref,
            anchors=anchors,
        )
        reason = await self._text(principal, "reason", why, REASON_LIMIT) if why else None
        stored, waited = lesson.version, lesson.awaits_confirmation
        events = lesson.change(changes, based_on=based_on, why=reason)
        await self._d.lessons.save(lesson, based_on=stored)
        await self._record(principal, lesson, events)
        await self._changed(lesson, waited)
        return lesson

    async def recur_lesson(
        self, principal: Principal, ref: str, *, evidence: str, session_id: uuid.UUID | None
    ) -> Lesson:
        """A repeat counts an occurrence on the known lesson instead of a second lesson (R29.2)."""
        require_scope(principal, Scope.WORK)
        lesson = await self.writable_lesson(principal, ref)
        proof = await self._text(principal, "evidence", evidence, REASON_LIMIT)
        stored, waited = lesson.version, lesson.awaits_confirmation
        events = lesson.recur(proof, session_id=session_id, today=(await self._d.clock.now()).date())
        await self._d.lessons.save(lesson, based_on=stored)
        await self._record(principal, lesson, events)
        await self._changed(lesson, waited)
        return lesson

    async def supersede_lesson(self, principal: Principal, ref: str, *, by: str, reason: str) -> Lesson:
        require_scope(principal, Scope.WORK)
        lesson = await self.writable_lesson(principal, ref)
        successor = await self.resolve_lesson(principal, by)
        why = await self._text(principal, "reason", reason, REASON_LIMIT)
        stored, waited = lesson.version, lesson.awaits_confirmation
        events = lesson.supersede(by=successor.id, reason=why)
        await self._d.lessons.save(lesson, based_on=stored)
        await self._record(principal, lesson, events)
        await self._changed(lesson, waited)
        return lesson

    async def retire_lesson(self, principal: Principal, ref: str, *, reason: str) -> Lesson:
        require_scope(principal, Scope.WORK)
        lesson = await self.writable_lesson(principal, ref)
        why = await self._text(principal, "reason", reason, REASON_LIMIT)
        stored, waited = lesson.version, lesson.awaits_confirmation
        events = lesson.retire(why)
        await self._d.lessons.save(lesson, based_on=stored)
        await self._record(principal, lesson, events)
        await self._changed(lesson, waited)
        return lesson

    async def merge_lessons(self, principal: Principal, *, keep: str, merge: Sequence[str], reason: str) -> Lesson:
        """Recur on the kept lesson once per merged one, and end the others (OQ-25)."""
        require_scope(principal, Scope.WORK)
        kept = await self.writable_lesson(principal, keep)
        merged = [await self.writable_lesson(principal, ref) for ref in dict.fromkeys(merge)]
        why = await self._text(principal, "reason", reason, REASON_LIMIT)
        today = (await self._d.clock.now()).date()
        kept_waited = kept.awaits_confirmation
        for other in merged:
            stored, waited = other.version, other.awaits_confirmation
            events = other.merge_into(keep=kept.id, reason=why)
            await self._d.lessons.save(other, based_on=stored)
            await self._record(principal, other, events)
            await self._changed(other, waited)
            kept_stored = kept.version
            recurred = kept.recur(why, session_id=None, today=max(today, other.last_seen), count=other.occurrences)
            await self._d.lessons.save(kept, based_on=kept_stored)
            await self._record(principal, kept, recurred)
        await self._changed(kept, kept_waited)
        return kept

    async def confirm_lesson(self, principal: Principal, ref: str, *, based_on: int | None) -> Lesson:
        """A person in the console confirms an agent-written lesson so it reaches other members (D47)."""
        require_scope(principal, Scope.WORK)
        if principal.trust is not TrustLevel.CONSOLE or principal.member_id is None:
            raise Forbidden("A person confirms a lesson in the console.")
        lesson = await self.writable_lesson(principal, ref)
        if lesson.shared:
            return lesson
        require_version(lesson.version, based_on)
        stored, waited = lesson.version, lesson.awaits_confirmation
        events = lesson.confirm(principal.member_id, await self._d.clock.now())
        if events:
            await self._d.lessons.save(lesson, based_on=stored)
            await self._record(principal, lesson, events)
            await self._d.cache.evict(lesson.org_id)
            self._asked(lesson, waited)
        return lesson

    async def confirm_lessons(
        self,
        principal: Principal,
        *,
        project_id: uuid.UUID,
        expected_count: int,
        lessons: Sequence[str] | None = None,
        recorded_by: uuid.UUID | None = None,
        recorded_trust: str | None = None,
    ) -> int:
        """``confirmLessons`` (D47, D62): the project's unshared lessons matching the filters, confirmed together when
        their number is the one the console stated (else 409 ``selection-changed`` with ``current_count``), in
        transactions of 500 with one ``lesson.confirmed`` entry each. A repeat selects only what is still unshared."""
        require_scope(principal, Scope.WORK)
        member_id = principal.member_id
        if principal.trust is not TrustLevel.CONSOLE or member_id is None or principal.agent_id is not None:
            raise Forbidden("A person confirms lessons in the console.")
        await self._d.portfolio.require_project(principal, project_id, ProjectRole.CONTRIBUTOR, writable=True)
        query = LessonQuery(
            visible_projects=frozenset({project_id}),
            project_id=project_id,
            shared=False,
            recorded_by_member_id=recorded_by,
            recorded_trust=parse_enum(TrustLevel, recorded_trust, "/recorded_trust") if recorded_trust else None,
        )
        wanted = set(lessons) if lessons else None
        selected: list[Lesson] = []
        cursor: str | None = None
        while True:
            page = await self._d.lessons.list(principal.org_id, query, PageRequest.of(CONFIRM_BATCH, cursor))
            selected.extend(lesson for lesson in page.items if wanted is None or lesson.human_id in wanted)
            if page.next_cursor is None or len(selected) > MAX_CONFIRM:
                break
            cursor = page.next_cursor
        if len(selected) != expected_count:
            raise Conflict(
                ProblemType.SELECTION_CHANGED,
                f"The selection now holds {len(selected)} lessons, not {expected_count}; review it again.",
                extensions={"current_count": len(selected)},
            )
        for start in range(0, len(selected), CONFIRM_BATCH):
            batch = selected[start : start + CONFIRM_BATCH]
            await TransactionTemplate(propagation=Propagation.REQUIRES_NEW, isolation=Isolation.READ_COMMITTED).execute(
                self._confirm_batch, principal, member_id, batch
            )
        return len(selected)

    async def _confirm_batch(self, principal: Principal, member_id: uuid.UUID, batch: Sequence[Lesson]) -> None:
        now = await self._d.clock.now()
        for lesson in batch:
            stored, waited = lesson.version, lesson.awaits_confirmation
            events = lesson.confirm(member_id, now)
            if events:
                await self._d.lessons.save(lesson, based_on=stored)
                await self._record(principal, lesson, events)
                self._asked(lesson, waited)
        await self._d.cache.evict(principal.org_id)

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
        """A devkit lesson, upserted by its devkit id in the importer's unit (ADR 0015, D67): recorded with trust
        ``imported`` by the member its author maps to, or changed in place to the state its repository has now
        (an archived lesson is retired, so it is recalled no more). The importing member's own lesson arrives
        confirmed by that member; an agent's lesson, or another member's, waits for a person (D47). Answers the
        lesson's id and whether it is stored confirmed by the importing member."""
        require_scope(principal, Scope.IMPORT)
        importer = dataclasses.replace(principal, trust=TrustLevel.IMPORTED)
        if not is_human_id(human_id, "L"):
            raise ValidationFailed("A lesson keeps its devkit id L-….", errors=[("/human_id", "not a lesson id")])
        unknown = sorted(set(sections) - set(IMPORTED_SECTIONS) - {EVIDENCE})
        if unknown:
            raise ValidationFailed(
                "A lesson holds What happened, Root cause, Fix, Prevention, Detection and Evidence.",
                errors=[(f"/sections/{unknown[0]}", "no lesson text for this section")],
            )
        wrong = sorted(set(anchors) - set(ANCHOR_KINDS))
        if wrong:
            raise ValidationFailed("Unknown anchor kind.", errors=[(f"/anchors/{wrong[0]}", "not an anchor kind")])
        await self._imported_scope(principal, project_id, initiative_id)
        now = await self._d.clock.now()
        first = first_seen or (original_time.date() if original_time is not None else now.date())
        state = ImportedLesson(
            title=title,
            kind=kind,
            severity=severity,
            status=LessonStatus.RETIRED.value if archived else status,
            occurrences=occurrences,
            prevention_kind=prevention,
            prevention_ref=prevention_ref,
            anchors=LessonAnchors.of(**{name: tuple(anchors.get(name, ())) for name in ANCHOR_KINDS}),
            first_seen=first,
            last_seen=last_seen or first,
        )
        wanted = {
            field: sections[name].strip() or None for name, field in IMPORTED_SECTIONS.items() if name in sections
        }
        author = original_member or author_member_id
        lesson = await self._d.lessons.get_by_human_id(principal.org_id, human_id)
        waited = lesson is not None and lesson.awaits_confirmation
        if lesson is None:
            stored: int | None = None
            lesson, events = await self._new_import(
                importer, human_id, scope_kind, project_id, initiative_id, state, wanted, author_member_id, author, now
            )
        else:
            if (lesson.scope_kind.value, lesson.project_id, lesson.initiative_id) != (
                scope_kind,
                project_id,
                initiative_id,
            ):
                raise ValidationFailed(
                    "An imported lesson keeps the scope it was first imported with.",
                    errors=[("/scope", "the lesson's scope differs")],
                )
            stored = lesson.version
            texts: dict[str, TextField | None] = {}
            for field, value in wanted.items():
                current: TextField | None = getattr(lesson, field)
                if (current.text if current else None) != value:
                    texts[field] = (
                        await self._imported_text(importer, field, value, TEXT_LIMIT, author) if value else None
                    )
            events = lesson.take_imported(state, texts=texts, why=None)
            why = await self._why(importer, history) if events else None
            if why is not None:
                events[0] = dataclasses.replace(events[0], texts=(*events[0].texts, why))
        evidence = sections.get(EVIDENCE, "").strip()
        if events and evidence:
            kept = await self._imported_text(importer, "evidence", evidence, TEXT_LIMIT, author)
            events[0] = dataclasses.replace(events[0], texts=(*events[0].texts, kept))
        member = principal.member_id
        if member is not None and author_member_id == member and not agent_authored:
            events += lesson.confirm(member, now, via="import")
        if stored is None:
            await self._d.lessons.add(lesson)
        elif events:
            await self._d.lessons.save(lesson, based_on=stored)
        origin = {
            "original_time": format_time(original_time) if original_time is not None else None,
            "original_member": str(original_member) if original_member is not None else None,
        }
        await self._record(importer, lesson, [event.with_payload(**origin) for event in events])
        if events:
            await self._changed(lesson, waited)
        return lesson.id, member is not None and lesson.confirmed_by_member_id == member

    async def _why(self, principal: Principal, history: Sequence[ImportHistory]) -> TextField | None:
        """The reason of an imported change: the newest changelog entry's why, as that entry's member wrote it."""
        if not history:
            return None
        newest = history[-1]
        why = (newest.why or "").strip()
        return await self._imported_text(principal, "why", why, REASON_LIMIT, newest.original_member) if why else None

    async def _imported_scope(
        self, principal: Principal, project_id: uuid.UUID | None, initiative_id: uuid.UUID | None
    ) -> None:
        if project_id is not None and project_id not in await self._d.portfolio.projects(
            principal.org_id, [project_id]
        ):
            raise NotFound("project")
        if initiative_id is not None and initiative_id not in await self._d.portfolio.initiative_summaries(
            principal.org_id, [initiative_id]
        ):
            raise NotFound("initiative")

    async def _new_import(
        self,
        principal: Principal,
        human_id: str,
        scope_kind: str,
        project_id: uuid.UUID | None,
        initiative_id: uuid.UUID | None,
        state: ImportedLesson,
        wanted: Mapping[str, str | None],
        recorded_by: uuid.UUID | None,
        author: uuid.UUID | None,
        now: dt.datetime,
    ) -> tuple[Lesson, list[DomainEvent]]:
        if not wanted.get("prevention") and not state.prevention_kind:
            # A prevention that is a kind (with its reference when devkit has one) needs no text; baton invents none
            # (D223, D228).
            raise ValidationFailed("A lesson states its prevention.", errors=[("/sections/Prevention", "required")])

        async def stored(field: str) -> TextField | None:
            value = wanted.get(field)
            return await self._imported_text(principal, field, value, TEXT_LIMIT, author) if value else None

        return Lesson.import_new(
            id=uuid7(),
            org_id=principal.org_id,
            human_id=human_id,
            scope_kind=scope_kind,
            project_id=project_id,
            initiative_id=initiative_id,
            state=state,
            prevention=await stored("prevention"),
            happened=await stored("happened"),
            cause=await stored("cause"),
            fix=await stored("fix"),
            detection=await stored("detection"),
            recorded_by=recorded_by,
            now=now,
        )

    # -- recall --------------------------------------------------------------------------------------------------

    async def _candidates(self, principal: Principal, project_id: uuid.UUID | None) -> Sequence[Lesson]:
        since = await self._d.cache.changes(principal.org_id)  # before any read the fill depends on
        initiatives = await self._d.portfolio.initiatives(principal)
        scoped = (
            sorted(i for i, access in initiatives.items() if project_id in access.project_ids) if project_id else []
        )
        key = f"{project_id or '-'}:{','.join(map(str, scoped))}"
        cached = await self._d.cache.get(principal.org_id, key)
        if cached is not None:
            return cached
        found = await self._d.lessons.active(principal.org_id, [project_id] if project_id else [], scoped)
        await self._d.cache.put(principal.org_id, key, found, since=since)
        return found

    async def recall(
        self,
        principal: Principal,
        *,
        session_id: uuid.UUID | None,
        project_id: uuid.UUID | None,
        query: RecallQuery,
        limit: int = PER_ANSWER,
        surface: str = "mcp",
        journal: bool = True,
    ) -> list[Recalled]:
        """The lessons the query's anchors match, at most ``limit``; with a session, each lesson at most once an
        hour, every lesson shown journaled as ``lesson.recalled`` (R29.3, R29.6, OQ-25). ``journal=False`` leaves the
        marks and the entries to :meth:`mark_recalled`, for a caller that shows only some of them (the briefing's
        cut). A recall that journals marks the lessons and writes ``lesson.recalled`` in the session's name, so it
        reads only a session the caller may act in (D613): any other answers 404 like an unknown id."""
        require_scope(principal, Scope.READ)
        if session_id is not None and self._d.sessions is not None:
            facts = await self._d.sessions.session_facts(principal, session_id, acting=journal)
            project_id = project_id or facts.project_id
        stack: tuple[str, ...] = ()
        if project_id is not None:
            info = await self._d.portfolio.require_project(principal, project_id, ProjectRole.VIEWER)
            policy = (await self._d.portfolio.effective_policy(principal.org_id, project_id)).values
            stack = info.stack
            query = dataclasses.replace(
                query, stack=query.stack or stack, case_sensitive=policy.get("path_case") == "sensitive"
            )
        candidates = [
            lesson for lesson in await self._candidates(principal, project_id) if lesson.reaches(principal.member_id)
        ]
        matches: list[RecallMatch] = [
            m for m in (match_lesson(lesson, query) for lesson in candidates) if m is not None
        ]
        ranked = rank(matches)
        now = await self._d.clock.now()
        if session_id is not None:
            seen = await self._d.marks.recent(
                principal.org_id, session_id, [m.lesson.id for m in ranked], now - RECALL_WINDOW
            )
            ranked = [m for m in ranked if m.lesson.id not in seen]
        shown = [Recalled(m.lesson, m.anchor_kind, m.anchor) for m in ranked[: max(1, min(limit, MAX_RECALL))]]
        if session_id is not None and journal:
            await self.mark_recalled(principal, session_id, shown, surface=surface, now=now)
        return shown

    async def mark_recalled(
        self,
        principal: Principal,
        session_id: uuid.UUID,
        shown: Sequence[Recalled],
        *,
        surface: str,
        now: dt.datetime | None = None,
    ) -> None:
        """The lessons a session was shown: each marked for the hour and journaled as ``lesson.recalled`` (R29.6)."""
        if not shown:
            return
        at = now or await self._d.clock.now()
        await self._d.marks.mark(principal.org_id, session_id, [recalled.lesson.id for recalled in shown], at)
        for recalled in shown:
            payload = {
                "session": str(session_id),
                "anchor_kind": recalled.anchor_kind,
                "anchor": recalled.anchor,
                "surface": surface,
            }
            await self._record(
                principal, recalled.lesson, [DomainEvent("lesson.recalled", "lesson", recalled.lesson.id, payload)]
            )
