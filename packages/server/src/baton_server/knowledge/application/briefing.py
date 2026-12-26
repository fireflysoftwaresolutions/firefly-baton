"""The session-start briefing (R29.4, R29.5, R2.4): structured lists for tools and a text form for agents.

Its first line names the claims parked for the member that the session's start adopted (R35.14). Order: pending
handoffs for the member, the member's steps left unverified with their last checkpoint (R52.8), the note's current
state, the member's Now items, the member's claims held by their other sessions or parked for them (R41.6), items
locked by others, other live sessions in the project, claims of others overlapping the session's branch scope, the
three most relevant lessons, then decisions of the last seven days, accepted handoffs and the changes of work the
session's agent is consulted or informed on (R54.3, ADR 0057). Each list shows five entries and counts the rest;
the text form stays within 2,000 characters (about 500 tokens, inside the 1,500-token ceiling of agent text) and
frames or sanitizes every person-written value (C-SN-01).
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, cast
from urllib.parse import unquote, urlsplit

from pyfly.container import service

from baton_protocol.ids import encode
from baton_server.knowledge.application.lessons import LessonService, Recalled
from baton_server.knowledge.application.ports import (
    BriefingSources,
    Directory,
    Listing,
    Sessions,
    StepsToResume,
    StepToResume,
    WorkChange,
)
from baton_server.knowledge.domain.briefing import AdoptedClaims, BriefingSection, Entry, compose
from baton_server.knowledge.domain.recall import PER_ANSWER, RecallQuery
from baton_server.portfolio.application.api import NoteSection, PortfolioApi
from baton_server.shared.kernel.assignment import HolderKind
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.principal import Principal
from baton_server.shared.kernel.text import sanitize_inline
from baton_server.work.application.api import ItemList, WorkApi

SHOWN: Final = 5
LIVE_SHOWN: Final = 3
"""The other live sessions a briefing lists (D649): a session is its largest entry, and the JSON stays within 16 KiB
(NFR-6); ``reportWho`` and ``baton_who`` list them all."""
DECISION_WINDOW: Final = dt.timedelta(days=7)
PENDING_HANDOFFS: Final = "Pending handoffs for you"
"""The title of the pending handoffs' section; a start acknowledges the handoffs it shows."""
AGENT_NOTICES: Final = "Changes of work you follow"
"""The title of the agent notices' section, after the handoffs. It never folds: derived from the journal between the
agent's sessions, a notice the text leaves out is not shown again (ADR 0057 decision 3)."""
_FOLDING: Final = {
    "Other live sessions here": 0,
    "Your Now items": 1,
    "Decisions of the last 7 days": 2,
    "Project note": 3,
    "Lessons": 4,
    "Items locked by others": 5,
    "Handoffs you accepted": 6,
    "Your other claims here": 7,
}
"""The order whole sections fold to their title and count when the text is too long (contracts/hooks.md); pending
handoffs, the member's unverified steps and claims by others overlapping the session's place never fold."""
TTL_MS: Final = 30_000
NOTE_DIGEST: Final = 400


@dataclass(frozen=True, slots=True)
class AgentNotice:
    """A change of work the session's agent is consulted or informed on (the contract's ``AgentNotice``): baton's
    words as a fixed template and the values of its slots, which the summary and the text's line both fill through
    ``sanitize_inline()``."""

    kind: str
    ref: str
    template: str
    values: tuple[str, ...]
    at: dt.datetime

    @property
    def summary(self) -> str:
        return self.template.format(*(sanitize_inline(value) for value in self.values))


@dataclass(frozen=True, slots=True)
class AgentNotices:
    items: Sequence[AgentNotice]
    total: int


def _notice(change: WorkChange, names: Mapping[uuid.UUID, str], teams: Mapping[uuid.UUID, str]) -> AgentNotice:
    """The words of a change (R54.3): the start for a consulted agent, the new state or the new responsible for an
    informed one, then who made it."""
    holder = change.responsible
    values: tuple[str, ...]
    if change.state is not None and change.kind == "consulted":
        template, values = "{} started", (change.ref,)
    elif change.state is not None:
        template, values = "{} moved to {}", (change.ref, change.state.replace("_", " "))
    elif holder is None:
        template, values = "{} responsible changed to nobody", (change.ref,)
    elif holder.kind is HolderKind.TEAM and holder.team_id is not None:
        template, values = "{} responsible changed to {}", (change.ref, teams.get(holder.team_id, "a team"))
    else:
        person = names.get(holder.member_id, "a teammate") if holder.member_id is not None else "a teammate"
        agent = holder.kind is HolderKind.AGENT
        template, values = "{} responsible changed to {}" + ("'s agent" if agent else ""), (change.ref, person)
    actor = names.get(change.actor_member_id) if change.actor_member_id is not None else None
    if actor is not None:
        template, values = template + " ({})", (*values, actor)
    return AgentNotice(change.kind, change.ref, template, values, change.at)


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
    adopted_claims: Listing = field(default_factory=lambda: Listing((), 0))
    adopting: int = 0
    """Claims parked for the member that are still being adopted after the start (claims.md P16)."""
    own_claims: Listing = field(default_factory=lambda: Listing((), 0))
    unverified_steps: StepsToResume = field(default_factory=lambda: StepsToResume((), 0))
    agent_notices: AgentNotices = field(default_factory=lambda: AgentNotices((), 0))

    @property
    def counts(self) -> dict[str, int]:
        """Entries beyond those shown, per list: beyond five, and beyond three for the live sessions (D649)."""
        lists: dict[str, int] = {
            "pending_handoffs": self.pending_handoffs.total,
            "now_items": self.now_items.total,
            "locked_by_others": self.locked_by_others.total,
            "live_sessions": self.live_sessions.total,
            "claims_by_others": self.claims_by_others.total,
            "recent_decisions": self.recent_decisions.total,
            "accepted_handoffs": self.accepted_handoffs.total,
            "adopted_claims": self.adopted_claims.total,
            "agent_notices": self.agent_notices.total,
        }
        counts = {
            name: max(0, total - (LIVE_SHOWN if name == "live_sessions" else SHOWN)) for name, total in lists.items()
        }
        return {**counts, "adopted_claims_pending": self.adopting}


def _get(record: Mapping[str, Any], *path: str) -> Any:
    value: Any = record
    for key in path:
        if not isinstance(value, Mapping):
            return None
        value = cast("Mapping[str, Any]", value).get(key)
    return value


def _str(value: Any, default: str = "") -> str:
    return value if isinstance(value, str) else default


def _moment(at: dt.datetime, now: dt.datetime) -> str:
    """A time of day in UTC, with its date when that is not today's."""
    at, today = at.astimezone(dt.UTC), now.astimezone(dt.UTC)
    return at.strftime("%H:%M UTC") if at.date() == today.date() else at.strftime("%Y-%m-%d %H:%M UTC")


def _key(record: Mapping[str, Any]) -> str:
    return _str(record.get("resource_key") or record.get("pattern"), "a resource")


def _document(ref: Mapping[str, Any]) -> str:
    """A document as people name it: a URL by its last path segment, decoded, else as the claim gives it."""
    named = _str(ref.get("uri") or ref.get("document"), "a document")
    if "://" not in named:
        return named
    segments = [segment for segment in urlsplit(named).path.split("/") if segment]
    return unquote(segments[-1]) if segments else urlsplit(named).netloc or named


def _what(record: Mapping[str, Any]) -> str:
    """What a ``Claim`` body covers as people read it (D380, as ``Claim.resource_text`` writes it): a path claim's
    first pattern, a document with its part, a dataset with its partition, a named resource by its name; else the
    claim's key."""
    resource = record.get("resource")
    if not isinstance(resource, Mapping):
        return _key(record)
    ref = cast("Mapping[str, Any]", resource)
    kind = ref.get("kind")
    if kind == "path" and ref.get("patterns"):
        return _str(cast("list[Any]", ref["patterns"])[0], _key(record))
    if kind in ("doc", "doc_part"):
        part = cast("Mapping[str, Any]", ref.get("part") or {}) if kind == "doc_part" else {}
        path = "/".join(str(segment) for segment in cast("list[Any]", part.get("path") or []))
        label = part.get("label") or path or part.get("sheet") or part.get("range") or part.get("id")
        return f"{_document(ref)} §{label}" if label else _document(ref)
    if kind == "dataset" and isinstance(ref.get("dataset"), Mapping):
        dataset = cast("Mapping[str, Any]", ref["dataset"])
        partition = cast("list[Mapping[str, Any]]", dataset.get("partition") or [])
        pairs = ", ".join(f"{pair.get('key')}={pair.get('value')}" for pair in partition)
        name = _str(dataset.get("name"), _key(record))
        return f"{name} ({pairs})" if pairs else name
    if kind == "named" and isinstance(ref.get("named"), str):
        return str(ref["named"])
    return _key(record)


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

    async def compose(
        self,
        principal: Principal,
        session_id: uuid.UUID,
        *,
        reserve: int = 0,
        adopted: Sequence[uuid.UUID] = (),
        adopting: int = 0,
        recall: bool = False,
    ) -> Briefing:
        """The briefing; its text leaves ``reserve`` characters for the fixed lines a hook answer adds after it, and
        only the lessons the text shows are answered (contracts/hooks.md). With ``recall`` (the session's start, a
        writing unit) those lessons are marked for the hour and journaled as recalled from the briefing (R29.3,
        R29.6); without it (``getBriefing`` and ``baton_briefing``, reads at a journal position, R51) the briefing
        still leaves out the lessons marked this hour and writes nothing (D628). ``adopted``: the
        claims the session's start adopted, in adoption order, and ``adopting`` how many more it adopts after the
        start commits (claims.md P16); the first line names them. Every list checks the caller's projects, so the
        caller's project roles are read once for the whole briefing."""
        # Nothing inside writes a team, grant or project or starts a task that outlives the block: the remembered
        # roles would go stale or leak.
        with self._portfolio.remembering_roles(principal):
            return await self._compose(
                principal, session_id, reserve=reserve, adopted=adopted, adopting=adopting, recall=recall
            )

    async def _compose(
        self,
        principal: Principal,
        session_id: uuid.UUID,
        *,
        reserve: int,
        adopted: Sequence[uuid.UUID],
        adopting: int,
        recall: bool,
    ) -> Briefing:
        facts = await self._sessions.session_facts(principal, session_id)
        project_id = facts.project_id
        if project_id is None:
            text = "baton: this repository is not coordinated"
            pending = await self._sources.pending_handoffs(principal, None, SHOWN)
            return Briefing(session_id, None, False, text, pending_handoffs=pending)
        info = (await self._portfolio.projects(principal.org_id, [project_id])).get(project_id)
        now = await self._clock.now()
        pending = await self._sources.pending_handoffs(principal, project_id, SHOWN)
        adopted_claims = await self._sources.adopted_claims(principal, adopted, SHOWN) if adopted else Listing((), 0)
        steps = await self._sources.unverified_steps(principal, project_id, SHOWN)
        note = await self._portfolio.note_section(principal, project_id, "current_state")
        now_items = await self._work.now_items(principal, [project_id], limit=SHOWN)
        here = await self._sources.claims_here(principal, session_id, project_id, facts.branch, SHOWN)
        own, claims = here.own, here.others
        locked = await self._work.locked_by_others(principal, project_id, limit=SHOWN)
        live = await self._sources.live_sessions(principal, project_id, session_id, LIVE_SHOWN)
        lessons = await self._lessons.recall(
            principal,
            session_id=session_id,
            project_id=project_id,
            query=RecallQuery(),
            limit=PER_ANSWER,
            surface="briefing",
            journal=False,
        )
        decisions = await self._sources.recent_decisions(principal, project_id, now - DECISION_WINDOW, SHOWN)
        accepted = await self._sources.accepted_handoffs(principal, project_id, SHOWN)
        changes = await self._sources.agent_changes(principal, session_id, SHOWN)
        authors = {note.updated_by_member_id if note else None} | {r.lesson.recorded_by_member_id for r in lessons}
        authors |= {c.actor_member_id for c in changes.items} | {
            c.responsible.member_id for c in changes.items if c.responsible
        }
        found = await self._directory.members(principal.org_id, {a for a in authors if a is not None})
        names = {member.id: member.display_name for member in found.values()}
        held = {c.responsible.team_id for c in changes.items if c.responsible and c.responsible.team_id is not None}
        teams = await self._directory.team_names(principal.org_id, held) if held else {}
        notices = AgentNotices([_notice(change, names, teams) for change in changes.items], changes.total)
        header = f"baton briefing for {info.key if info else 'this project'}"
        sections = self._sections(
            pending, note, now_items, locked, live, claims, lessons, decisions, accepted, names, steps, own, now
        )
        sections.append(self._notices_section(notices))
        keys = [_what(record) for record in adopted_claims.items[:SHOWN]]
        composed = compose(
            [dataclasses.replace(section, fold=_FOLDING.get(section.title)) for section in sections],
            header=header,
            reserve=reserve,
            adopted=AdoptedClaims(keys, adopted_claims.total, adopting),
        )
        text = composed.text
        lessons = lessons[: composed.shown.get("Lessons", 0)]
        if recall:
            await self._lessons.mark_recalled(principal, session_id, lessons, surface="briefing", now=now)
            shown = pending.items[: composed.shown.get(PENDING_HANDOFFS, 0)]
            if shown:
                await self._sources.acknowledge_handoffs(principal, [str(record["id"]) for record in shown])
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
            adopted_claims=adopted_claims,
            adopting=adopting,
            own_claims=own,
            unverified_steps=steps,
            agent_notices=notices,
        )

    @staticmethod
    def _steps_section(steps: StepsToResume, now: dt.datetime) -> BriefingSection:
        """The member's steps that the sessions running them left unverified, each by its number, name and handle
        with its last checkpoint (R52.8)."""

        def entry(step: StepToResume) -> Entry:
            named = (str(step.number), step.name, encode("stp", step.step_id))
            if step.checkpoint_at is None:
                return ("step {} {} ({}), no checkpoint", named, None)
            return ("step {} {} ({}), last checkpoint {}", (*named, _moment(step.checkpoint_at, now)), None)

        entries = [entry(step) for step in steps.items[:SHOWN]]
        return BriefingSection("Your unverified steps", entries, max(0, steps.total - len(entries)))

    @staticmethod
    def _notices_section(notices: AgentNotices) -> BriefingSection:
        """The changes of work the session's agent is consulted or informed on, one line each (ADR 0057)."""
        entries: list[Entry] = [(notice.template, notice.values, None) for notice in notices.items[:SHOWN]]
        return BriefingSection(AGENT_NOTICES, entries, max(0, notices.total - len(entries)))

    @staticmethod
    def _own_section(own: Listing) -> BriefingSection:
        """The member's claims held by their other sessions or parked for them, each by its key and mode (R41.6)."""

        def entry(record: Mapping[str, Any]) -> Entry:
            mode = _str(record.get("mode"), "exclusive")
            if record.get("lease_class") == "parked":
                return ("{} ({}, parked)", (_what(record), mode), None)
            return ("{} ({})", (_what(record), mode), None)

        entries = [entry(record) for record in own.items[:SHOWN]]
        return BriefingSection("Your other claims here", entries, max(0, own.total - len(entries)))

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
        steps: StepsToResume,
        own: Listing,
        now: dt.datetime,
    ) -> list[BriefingSection]:
        sections: list[BriefingSection] = []

        def listed(title: str, listing: Listing, entry: Any) -> None:
            entries = [entry(record) for record in listing.items[:SHOWN]]
            sections.append(BriefingSection(title, entries, max(0, listing.total - len(entries))))

        def handoff(record: Mapping[str, Any]) -> Entry:
            """The sender and, framed, what the receiver does next (AC-128); the current state when it names none."""
            sender = _str(_get(record, "sender", "member", "display_name"), "a teammate")
            next_steps = _get(record, "context", "next_steps", "text")
            context = next_steps if isinstance(next_steps, str) and next_steps else None
            context = context or _get(record, "context", "current_state", "text")
            authored = (context, sender, None) if isinstance(context, str) and context else None
            return ("handoff from {}", (sender,), authored)

        listed(PENDING_HANDOFFS, pending, handoff)
        sections.append(self._steps_section(steps, now))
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
        sections.append(self._own_section(own))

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
            """A ``Conflict`` body: its holder, then every pattern it covers (a named resource's key is its one
            pattern), then its mode."""
            holder = _str(_get(record, "holder", "member", "display_name"), "another member")
            patterns = [pattern for pattern in record.get("patterns") or () if isinstance(pattern, str) and pattern]
            key = ", ".join(patterns) or _key(record)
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
