"""The session-start briefing (R29.4, R29.5, R2.4): structured lists for tools and a text form for agents.

Order: pending handoffs for the member, the note's current state, the member's Now items, items locked by others,
other live sessions in the project, claims of others overlapping the session's branch scope, the three most relevant
lessons, then decisions of the last seven days and accepted handoffs. Each list shows five entries and counts the
rest; the text form stays within 2,000 characters (about 500 tokens, inside the 1,500-token ceiling of agent text)
and frames or sanitizes every person-written value (C-SN-01).
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Final, cast

from pyfly.container import service

from baton_server.knowledge.application.lessons import LessonService, Recalled
from baton_server.knowledge.application.ports import BriefingSources, Directory, Listing, Sessions
from baton_server.knowledge.domain.briefing import BriefingSection, Entry, compose_text
from baton_server.knowledge.domain.recall import PER_ANSWER, RecallQuery
from baton_server.portfolio.application.api import NoteSection, PortfolioApi
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.principal import Principal
from baton_server.work.application.api import ItemList, WorkApi

SHOWN: Final = 5
DECISION_WINDOW: Final = dt.timedelta(days=7)
TTL_MS: Final = 30_000
NOTE_DIGEST: Final = 400


@dataclass(frozen=True, slots=True)
class Briefing:
    session_id: uuid.UUID
    project_id: uuid.UUID | None
    coordinated: bool
    text: str
    pending_handoffs: Listing = field(default_factory=lambda: Listing((), 0))
    note_current_state: NoteSection | None = None
    now_items: ItemList = field(default_factory=lambda: ItemList([], 0))
    locked_by_others: ItemList = field(default_factory=lambda: ItemList([], 0))
    live_sessions: Listing = field(default_factory=lambda: Listing((), 0))
    claims_by_others: Listing = field(default_factory=lambda: Listing((), 0))
    lessons: list[Recalled] = field(default_factory=list[Recalled])
    recent_decisions: Listing = field(default_factory=lambda: Listing((), 0))
    accepted_handoffs: Listing = field(default_factory=lambda: Listing((), 0))
    names: dict[uuid.UUID, str] = field(default_factory=dict[uuid.UUID, str])

    @property
    def counts(self) -> dict[str, int]:
        """Entries beyond the five shown, per list."""
        lists: dict[str, int] = {
            "pending_handoffs": self.pending_handoffs.total,
            "now_items": self.now_items.total,
            "locked_by_others": self.locked_by_others.total,
            "live_sessions": self.live_sessions.total,
            "claims_by_others": self.claims_by_others.total,
            "recent_decisions": self.recent_decisions.total,
            "accepted_handoffs": self.accepted_handoffs.total,
        }
        return {name: max(0, total - SHOWN) for name, total in lists.items()}


def _get(record: Mapping[str, Any], *path: str) -> Any:
    value: Any = record
    for key in path:
        if not isinstance(value, Mapping):
            return None
        value = cast("Mapping[str, Any]", value).get(key)
    return value


def _str(value: Any, default: str = "") -> str:
    return value if isinstance(value, str) else default


@service
class BriefingService:
    def __init__(
        self,
        *,
        sessions: Sessions,
        sources: BriefingSources,
        portfolio: PortfolioApi,
        work: WorkApi,
        lessons: LessonService,
        clock: DatabaseClock,
        directory: Directory,
    ) -> None:
        self._sessions = sessions
        self._sources = sources
        self._portfolio = portfolio
        self._work = work
        self._lessons = lessons
        self._clock = clock
        self._directory = directory

    async def compose(self, principal: Principal, session_id: uuid.UUID) -> Briefing:
        facts = await self._sessions.session_facts(principal, session_id)
        project_id = facts.project_id
        if project_id is None:
            text = "baton: this repository is not bound to a baton project, so baton coordinates nothing here."
            pending = await self._sources.pending_handoffs(principal, None, SHOWN)
            return Briefing(session_id, None, False, text, pending_handoffs=pending)
        info = (await self._portfolio.projects(principal.org_id, [project_id])).get(project_id)
        now = await self._clock.now()
        pending = await self._sources.pending_handoffs(principal, project_id, SHOWN)
        note = await self._portfolio.note_section(principal, project_id, "current_state")
        now_items = await self._work.now_items(principal, [project_id], limit=SHOWN)
        locked = await self._work.locked_by_others(principal, project_id, limit=SHOWN)
        live = await self._sources.live_sessions(principal, project_id, session_id, SHOWN)
        claims = await self._sources.claims_by_others(principal, session_id, SHOWN)
        lessons = await self._lessons.recall(
            principal,
            session_id=session_id,
            project_id=project_id,
            query=RecallQuery(),
            limit=PER_ANSWER,
            surface="briefing",
        )
        decisions = await self._sources.recent_decisions(principal, project_id, now - DECISION_WINDOW, SHOWN)
        accepted = await self._sources.accepted_handoffs(principal, project_id, SHOWN)
        authors = {note.updated_by_member_id if note else None} | {r.lesson.recorded_by_member_id for r in lessons}
        found = await self._directory.members(principal.org_id, {a for a in authors if a is not None})
        names = {member.id: member.display_name for member in found.values()}
        header = f"baton briefing for {info.key if info else 'this project'}"
        text = compose_text(
            self._sections(pending, note, now_items, locked, live, claims, lessons, decisions, accepted, names),
            header=header,
        )
        return Briefing(
            session_id,
            project_id,
            True,
            text,
            pending,
            note,
            now_items,
            locked,
            live,
            claims,
            lessons,
            decisions,
            accepted,
            names,
        )

    def _sections(
        self,
        pending: Listing,
        note: NoteSection | None,
        now_items: ItemList,
        locked: ItemList,
        live: Listing,
        claims: Listing,
        lessons: list[Recalled],
        decisions: Listing,
        accepted: Listing,
        names: Mapping[uuid.UUID, str],
    ) -> list[BriefingSection]:
        sections: list[BriefingSection] = []

        def listed(title: str, listing: Listing, entry: Any) -> None:
            entries = [entry(record) for record in listing.items[:SHOWN]]
            sections.append(BriefingSection(title, entries, max(0, listing.total - len(entries))))

        def handoff(record: Mapping[str, Any]) -> Entry:
            sender = _str(_get(record, "sender", "member", "display_name"), "a teammate")
            context = _get(record, "context", "current_state", "text")
            authored = (context, sender, None) if isinstance(context, str) and context else None
            return ("handoff from {}", (sender,), authored)

        listed("Pending handoffs for you", pending, handoff)
        if note is not None and note.text.text:
            author = names.get(note.updated_by_member_id) if note.updated_by_member_id else None
            entry: Entry = ("current state:", (), (note.text.text[:NOTE_DIGEST], author or "a teammate", None))
            sections.append(BriefingSection("Project note", [entry], 0))

        def item_entry(view: Any) -> Entry:
            return ("{} {} ({})", (view.item.human_id, view.item.title, view.item.state.value.replace("_", " ")), None)

        sections.append(
            BriefingSection(
                "Your Now items",
                [item_entry(v) for v in now_items.items[:SHOWN]],
                max(0, now_items.total - min(SHOWN, len(now_items.items))),
            )
        )

        def locked_entry(view: Any) -> Entry:
            holder = view.people.get(view.lock.holder_member_id) if view.lock else None
            name = holder.display_name if holder else "another member"
            return ("{} {} locked by {}", (view.item.human_id, view.item.title, name), None)

        sections.append(
            BriefingSection(
                "Items locked by others",
                [locked_entry(v) for v in locked.items[:SHOWN]],
                max(0, locked.total - min(SHOWN, len(locked.items))),
            )
        )

        def session_entry(record: Mapping[str, Any]) -> Entry:
            """The session's agent with its person first (R46.5): the person ``AgentRef.member`` names, else the
            session's member; its place is a part of a source, the branch only for a git session."""
            person = _get(record, "agent", "member", "display_name") or _get(record, "member", "display_name")
            host = _str(_get(record, "agent", "host_kind"), "an agent")
            place = _get(record, "place", "part", "label") or record.get("branch")
            return ("{}'s {} on {}", (_str(person, "a member"), host, _str(place, "no place named")), None)

        listed("Other live sessions here", live, session_entry)

        def claim_entry(record: Mapping[str, Any]) -> Entry:
            holder = _str(_get(record, "holder", "member", "display_name"), "another member")
            key = _str(record.get("resource_key") or record.get("pattern"), "a resource")
            mode = _str(record.get("mode"), "exclusive")
            reason = _get(record, "reason", "text")
            authored = (reason, holder, None) if isinstance(reason, str) and reason else None
            return ("{} holds {} ({})", (holder, key, mode), authored)

        listed("Claims of others on your branch scope", claims, claim_entry)
        lesson_entries: list[Entry] = []
        for recalled in lessons:
            lesson = recalled.lesson
            author = names.get(lesson.recorded_by_member_id) if lesson.recorded_by_member_id else None
            who = author or lesson.author_label or "a teammate"
            role = f"lesson, {lesson.recorded_trust.value}"
            if lesson.prevention is not None:
                lesson_entries.append(("{} {}", (lesson.human_id, lesson.title), (lesson.prevention.text, who, role)))
            elif lesson.prevention_ref:  # a kind and its reference, with no text of its own (D223)
                reference = (lesson.human_id, lesson.title, lesson.prevention_kind or "", lesson.prevention_ref)
                lesson_entries.append(("{} {} (prevention: {}, {})", reference, None))
            else:  # a kind alone (D228)
                kind = (lesson.human_id, lesson.title, lesson.prevention_kind or "")
                lesson_entries.append(("{} {} (prevention: {})", kind, None))
        sections.append(BriefingSection("Lessons", lesson_entries, 0))

        def decision_entry(record: Mapping[str, Any]) -> Entry:
            question = _str(record.get("question"))
            chosen = _str(record.get("chosen") or record.get("recommended"), "?")
            asker = _str(_get(record, "asked_by", "member", "display_name"), "a teammate")
            return ("decision, option {}:", (chosen,), (question, asker, None) if question else None)

        listed("Decisions of the last 7 days", decisions, decision_entry)
        listed("Handoffs you accepted", accepted, handoff)
        return sections
