"""Lesson use cases (R29.1 to R29.3, R29.6, R29.7, D47): record, read, change, recur, supersede, retire, merge,
confirm, and recall with its marks and journal entries.

Lessons of a project follow its visibility; global lessons are the organization's. Active lessons are cached per
replica under keys that start with the organization (C-BE-21) and the cache is evicted on every change.
"""

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from pyfly.container import component, service
from pyfly.data import Isolation
from pyfly.data.transaction import Propagation, TransactionTemplate

from baton_protocol.ids import InvalidTypeIdError, decode, is_human_id, is_typeid
from baton_protocol.problems import ProblemType
from baton_server.journal.application.api import Journal
from baton_server.knowledge.application.ports import LessonCache, LessonQuery, LessonRepository, RecallMarks, Sessions
from baton_server.knowledge.domain.lessons import (
    TEXT_LIMIT,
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


@service
class LessonService:
    def __init__(self, deps: LessonDeps) -> None:
        self._d = deps

    # -- shared steps --------------------------------------------------------------------------------------------

    async def _text(self, principal: Principal, field_name: str, text: str, limit: int) -> TextField:
        return await self._d.journal.store_text(
            principal.org_id, field_name, text, author_member_id=principal.member_id, limit=limit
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

    async def _changed(self, lesson: Lesson) -> None:
        """Keep the search document and the replica caches in step with the lesson."""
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

    async def resolve_lesson(self, principal: Principal, ref: str) -> Lesson:
        """A lesson the caller may see: global, or of a visible project or initiative; and, unless shared, the
        caller's own (D47)."""
        lesson: Lesson | None = None
        if is_human_id(ref, "L"):
            lesson = await self._d.lessons.get_by_human_id(principal.org_id, ref)
        elif is_typeid(ref, "lsn"):
            try:
                lesson = await self._d.lessons.get(principal.org_id, decode(ref, "lsn"))
            except InvalidTypeIdError:
                lesson = None
        if lesson is None or not await self._visible(principal, lesson):
            raise NotFound("lesson")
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
        kind = parse_enum(ScopeKind, scope_kind, "/scope/kind")
        if kind is ScopeKind.PROJECT and project_id is not None:
            await self._d.portfolio.require_project(principal, project_id, ProjectRole.VIEWER, writable=True)
        if kind is ScopeKind.INITIATIVE and initiative_id is not None:
            await self._d.portfolio.require_initiative(principal, initiative_id, write=False)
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
        await self._changed(lesson)
        return lesson

    async def lesson(self, principal: Principal, ref: str) -> Lesson:
        require_scope(principal, Scope.READ)
        return await self.resolve_lesson(principal, ref)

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
    ) -> LessonPage:
        """``listLessons``; ``total`` counts every match across pages when the filter asks for unshared lessons, the
        count a bulk confirmation states (D62)."""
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
        page = await self._d.lessons.list(principal.org_id, query, PageRequest.of(limit, cursor))
        total = await self._d.lessons.count(principal.org_id, query) if shared is False else None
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
        lesson = await self.resolve_lesson(principal, ref)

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
        stored = lesson.version
        events = lesson.change(changes, based_on=based_on, why=reason)
        await self._d.lessons.save(lesson, based_on=stored)
        await self._record(principal, lesson, events)
        await self._changed(lesson)
        return lesson

    async def recur_lesson(
        self, principal: Principal, ref: str, *, evidence: str, session_id: uuid.UUID | None
    ) -> Lesson:
        """A repeat counts an occurrence on the known lesson instead of a second lesson (R29.2)."""
        require_scope(principal, Scope.WORK)
        lesson = await self.resolve_lesson(principal, ref)
        proof = await self._text(principal, "evidence", evidence, REASON_LIMIT)
        stored = lesson.version
        events = lesson.recur(proof, session_id=session_id, today=(await self._d.clock.now()).date())
        await self._d.lessons.save(lesson, based_on=stored)
        await self._record(principal, lesson, events)
        await self._changed(lesson)
        return lesson

    async def supersede_lesson(self, principal: Principal, ref: str, *, by: str, reason: str) -> Lesson:
        require_scope(principal, Scope.WORK)
        lesson = await self.resolve_lesson(principal, ref)
        successor = await self.resolve_lesson(principal, by)
        why = await self._text(principal, "reason", reason, REASON_LIMIT)
        stored = lesson.version
        events = lesson.supersede(by=successor.id, reason=why)
        await self._d.lessons.save(lesson, based_on=stored)
        await self._record(principal, lesson, events)
        await self._changed(lesson)
        return lesson

    async def retire_lesson(self, principal: Principal, ref: str, *, reason: str) -> Lesson:
        require_scope(principal, Scope.WORK)
        lesson = await self.resolve_lesson(principal, ref)
        why = await self._text(principal, "reason", reason, REASON_LIMIT)
        stored = lesson.version
        events = lesson.retire(why)
        await self._d.lessons.save(lesson, based_on=stored)
        await self._record(principal, lesson, events)
        await self._changed(lesson)
        return lesson

    async def merge_lessons(self, principal: Principal, *, keep: str, merge: Sequence[str], reason: str) -> Lesson:
        """Recur on the kept lesson once per merged one, and end the others (OQ-25)."""
        require_scope(principal, Scope.WORK)
        kept = await self.resolve_lesson(principal, keep)
        why = await self._text(principal, "reason", reason, REASON_LIMIT)
        today = (await self._d.clock.now()).date()
        for ref in dict.fromkeys(merge):
            other = await self.resolve_lesson(principal, ref)
            stored = other.version
            events = other.merge_into(keep=kept.id, reason=why)
            await self._d.lessons.save(other, based_on=stored)
            await self._record(principal, other, events)
            await self._changed(other)
            kept_stored = kept.version
            recurred = kept.recur(why, session_id=None, today=max(today, other.last_seen), count=other.occurrences)
            await self._d.lessons.save(kept, based_on=kept_stored)
            await self._record(principal, kept, recurred)
        await self._changed(kept)
        return kept

    async def confirm_lesson(self, principal: Principal, ref: str, *, based_on: int | None) -> Lesson:
        """A person in the console confirms an agent-written lesson so it reaches other members (D47)."""
        require_scope(principal, Scope.WORK)
        if principal.trust is not TrustLevel.CONSOLE or principal.member_id is None:
            raise Forbidden("A person confirms a lesson in the console.")
        lesson = await self.resolve_lesson(principal, ref)
        if lesson.shared:
            return lesson
        require_version(lesson.version, based_on)
        stored = lesson.version
        events = lesson.confirm(principal.member_id, await self._d.clock.now())
        if events:
            await self._d.lessons.save(lesson, based_on=stored)
            await self._record(principal, lesson, events)
            await self._d.cache.evict(lesson.org_id)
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
            stored = lesson.version
            events = lesson.confirm(member_id, now)
            if events:
                await self._d.lessons.save(lesson, based_on=stored)
                await self._record(principal, lesson, events)
        await self._d.cache.evict(principal.org_id)

    async def import_lesson(
        self,
        principal: Principal,
        *,
        author_member_id: uuid.UUID | None,
        scope_kind: str,
        project_id: uuid.UUID | None,
        initiative_id: uuid.UUID | None,
        title: str,
        kind: str,
        severity: str,
        texts: LessonText,
        anchors: LessonAnchors,
        author_label: str | None = None,
    ) -> Lesson:
        """A lesson from a devkit handoff repository (D67): recorded by the member the identity map gives for its
        author, with trust ``imported``; the importing member's own lessons arrive confirmed by that member
        (``lesson.confirmed`` via ``import``), the others wait for a person to confirm them."""
        lesson = await self.create_lesson(
            dataclasses.replace(principal, trust=TrustLevel.IMPORTED),
            scope_kind=scope_kind,
            project_id=project_id,
            initiative_id=initiative_id,
            title=title,
            kind=kind,
            severity=severity,
            texts=texts,
            anchors=anchors,
            imported=True,
            author_label=author_label,
            recorded_by=author_member_id,
        )
        if principal.member_id is not None and author_member_id == principal.member_id:
            stored = lesson.version
            events = lesson.confirm(principal.member_id, await self._d.clock.now(), via="import")
            await self._d.lessons.save(lesson, based_on=stored)
            await self._record(dataclasses.replace(principal, trust=TrustLevel.IMPORTED), lesson, events)
            await self._changed(lesson)
        return lesson

    # -- recall --------------------------------------------------------------------------------------------------

    async def _candidates(self, principal: Principal, project_id: uuid.UUID | None) -> Sequence[Lesson]:
        initiatives = await self._d.portfolio.initiatives(principal)
        scoped = (
            sorted(i for i, access in initiatives.items() if project_id in access.project_ids) if project_id else []
        )
        key = f"{project_id or '-'}:{','.join(map(str, scoped))}"
        cached = await self._d.cache.get(principal.org_id, key)
        if cached is not None:
            return cached
        found = await self._d.lessons.active(principal.org_id, [project_id] if project_id else [], scoped)
        await self._d.cache.put(principal.org_id, key, found)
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
    ) -> list[Recalled]:
        """The lessons the query's anchors match, at most ``limit``; with a session, each lesson at most once an
        hour, every lesson shown journaled as ``lesson.recalled`` (R29.3, R29.6, OQ-25)."""
        require_scope(principal, Scope.READ)
        if session_id is not None and self._d.sessions is not None:
            facts = await self._d.sessions.session_facts(principal, session_id)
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
        shown = ranked[: max(1, min(limit, MAX_RECALL))]
        if session_id is not None and shown:
            await self._d.marks.mark(principal.org_id, session_id, [m.lesson.id for m in shown], now)
            for match in shown:
                payload = {
                    "session": str(session_id),
                    "anchor_kind": match.anchor_kind,
                    "anchor": match.anchor,
                    "surface": surface,
                }
                await self._record(
                    principal, match.lesson, [DomainEvent("lesson.recalled", "lesson", match.lesson.id, payload)]
                )
        return [Recalled(m.lesson, m.anchor_kind, m.anchor) for m in shown]
