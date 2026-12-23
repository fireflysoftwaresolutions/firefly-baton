"""Lessons (R29.1, R29.2, R29.7): one per prevention, with anchors that recall it, and their provenance (D47).

A repeat of a known lesson counts an occurrence instead of creating a second one; supersede, retire and merge end a
lesson and keep its history (OQ-25). A lesson written through any trust other than ``console`` or ``device_cli``
reaches only its author's sessions until a person confirms it (C-SN-02): lessons are instructions by design, so an
agent-written one must not steer other members' agents unreviewed.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Final

from pyfly.domain import AggregateRoot, ValueObject

from baton_protocol.paths import InvalidPatternError, parse_pattern
from baton_server.knowledge.domain.values import UNSET, Unset, bounded_text, parse_enum, require_reason
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import TransitionNotAllowed, ValidationFailed
from baton_server.shared.kernel.events import DomainEvent, TextField
from baton_server.shared.kernel.versions import require_version

TEXT_LIMIT: Final = 10_000
SHARED_TRUST: Final = frozenset({TrustLevel.CONSOLE, TrustLevel.DEVICE_CLI})
_LIMITS: Final = {
    "files": (50, 4096),
    "commands": (50, 100),
    "errors": (50, 500),
    "activities": (20, 60),
    "stack": (20, 60),
}


class LessonStatus(StrEnum):
    OPEN = "open"
    DORMANT = "dormant"
    PREVENTED = "prevented"
    RETIRED = "retired"


class Severity(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class ScopeKind(StrEnum):
    GLOBAL = "global"
    PROJECT = "project"
    INITIATIVE = "initiative"


@dataclass(frozen=True, slots=True)
class LessonAnchors(ValueObject):
    """What recalls a lesson: file patterns (the claim language), command words, error texts, kinds of work, stack."""

    files: tuple[str, ...] = ()
    commands: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()
    activities: tuple[str, ...] = ()
    stack: tuple[str, ...] = ()

    @classmethod
    def of(
        cls,
        *,
        files: Sequence[str] = (),
        commands: Sequence[str] = (),
        errors: Sequence[str] = (),
        activities: Sequence[str] = (),
        stack: Sequence[str] = (),
    ) -> LessonAnchors:
        lists = {"files": files, "commands": commands, "errors": errors, "activities": activities, "stack": stack}
        kept: dict[str, tuple[str, ...]] = {}
        for name, values in lists.items():
            most, longest = _LIMITS[name]
            if len(values) > most:
                raise ValidationFailed(f"At most {most} {name} anchors.", errors=[(f"/anchors/{name}", "too many")])
            clean = tuple(
                dict.fromkeys(
                    bounded_text(value, pointer=f"/anchors/{name}/{n}", minimum=1, maximum=longest)
                    for n, value in enumerate(values)
                )
            )
            kept[name] = clean
        for index, pattern in enumerate(kept["files"]):
            try:
                parse_pattern(pattern)
            except InvalidPatternError as error:
                raise ValidationFailed(
                    "A file anchor is a pattern of the claim language.",
                    errors=[(f"/anchors/files/{index}", str(error))],
                ) from error
        return cls(**kept)

    def journal_form(self) -> dict[str, Any]:
        """Error texts stay out of the journal: only their count (contracts/events.md)."""
        return {
            "files": list(self.files),
            "commands": list(self.commands),
            "errors_count": len(self.errors),
            "activities": list(self.activities),
            "stack": list(self.stack),
        }


@dataclass(frozen=True, slots=True)
class LessonChanges:
    title: str | Unset = UNSET
    severity: str | Unset = UNSET
    status: str | Unset = UNSET
    happened: TextField | Unset | None = UNSET
    cause: TextField | Unset | None = UNSET
    fix: TextField | Unset | None = UNSET
    prevention: TextField | Unset = UNSET
    detection: TextField | Unset | None = UNSET
    prevention_kind: str | Unset = UNSET
    prevention_ref: str | Unset = UNSET
    anchors: LessonAnchors | Unset = UNSET


_TEXTS: Final = ("happened", "cause", "fix", "prevention", "detection")


@dataclass(frozen=True, slots=True)
class ImportedLesson:
    """A devkit lesson's state as its handoff repository has it now (D67); the texts come separately."""

    title: str
    kind: str
    severity: str
    status: str
    occurrences: int
    prevention_kind: str | None
    prevention_ref: str | None
    anchors: LessonAnchors
    first_seen: dt.date
    last_seen: dt.date


@dataclass(slots=True, eq=False)
class Lesson(AggregateRoot[uuid.UUID]):
    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored aggregate has its id
    org_id: uuid.UUID
    human_id: str
    scope_kind: ScopeKind
    project_id: uuid.UUID | None
    initiative_id: uuid.UUID | None
    title: str
    kind: str
    severity: Severity
    prevention: TextField | None
    """The prevention as a text; None only for an imported lesson whose prevention is a kind, with its reference when
    devkit has one (D223, D228)."""
    first_seen: dt.date
    last_seen: dt.date
    created_at: dt.datetime
    recorded_trust: TrustLevel
    recorded_by_member_id: uuid.UUID | None = None
    status: LessonStatus = LessonStatus.OPEN
    occurrences: int = 1
    happened: TextField | None = None
    cause: TextField | None = None
    fix: TextField | None = None
    detection: TextField | None = None
    prevention_kind: str | None = None
    prevention_ref: str | None = None
    anchors: LessonAnchors = field(default_factory=LessonAnchors)
    superseded_by_lesson_id: uuid.UUID | None = None
    merged_into_lesson_id: uuid.UUID | None = None
    author_label: str | None = None
    confirmed_by_member_id: uuid.UUID | None = None
    confirmed_at: dt.datetime | None = None
    imported: bool = False
    version: int = 1

    @classmethod
    def record(
        cls,
        *,
        id: uuid.UUID,
        org_id: uuid.UUID,
        human_id: str,
        scope_kind: ScopeKind | str,
        project_id: uuid.UUID | None,
        initiative_id: uuid.UUID | None,
        title: str,
        kind: str,
        severity: Severity | str,
        prevention: TextField | None,
        happened: TextField | None,
        cause: TextField | None,
        fix: TextField | None,
        detection: TextField | None,
        anchors: LessonAnchors,
        recorded_by: uuid.UUID | None,
        trust: TrustLevel,
        now: dt.datetime,
        imported: bool = False,
        author_label: str | None = None,
    ) -> tuple[Lesson, list[DomainEvent]]:
        scope = parse_enum(ScopeKind, scope_kind, "/scope/kind")
        if scope is ScopeKind.PROJECT and project_id is None:
            raise ValidationFailed("A project lesson names its project.", errors=[("/scope/project", "required")])
        if scope is ScopeKind.INITIATIVE and initiative_id is None:
            raise ValidationFailed(
                "An initiative lesson names its initiative.", errors=[("/scope/initiative", "required")]
            )
        if scope is ScopeKind.GLOBAL and (project_id or initiative_id):
            raise ValidationFailed("A global lesson names no project or initiative.", errors=[("/scope", "global")])
        if prevention is None and not imported:
            raise ValidationFailed("A lesson states its prevention.", errors=[("/prevention", "required")])
        if prevention is not None and not 1 <= len(prevention.text) <= TEXT_LIMIT:
            raise ValidationFailed("A prevention is 1 to 10,000 characters.", errors=[("/prevention", "length")])
        today = now.date()
        lesson = cls(
            id=id,
            org_id=org_id,
            human_id=human_id,
            scope_kind=scope,
            project_id=project_id,
            initiative_id=initiative_id,
            title=bounded_text(title, pointer="/title", minimum=1, maximum=200),
            kind=bounded_text(kind, pointer="/kind", minimum=1, maximum=40),
            severity=parse_enum(Severity, severity, "/severity"),
            prevention=prevention,
            first_seen=today,
            last_seen=today,
            created_at=now,
            recorded_trust=trust,
            recorded_by_member_id=recorded_by,
            happened=happened,
            cause=cause,
            fix=fix,
            detection=detection,
            anchors=anchors,
            imported=imported,
            author_label=author_label,
        )
        payload = {
            "human_id": human_id,
            "kind": lesson.kind,
            "severity": lesson.severity.value,
            "anchors": anchors.journal_form(),
            "shared": lesson.shared,
        }
        texts = tuple(t for t in (happened, cause, fix, prevention, detection) if t is not None)
        return lesson, [DomainEvent("lesson.recorded", "lesson", id, payload, texts)]

    @classmethod
    def import_new(
        cls,
        *,
        id: uuid.UUID,
        org_id: uuid.UUID,
        human_id: str,
        scope_kind: ScopeKind | str,
        project_id: uuid.UUID | None,
        initiative_id: uuid.UUID | None,
        state: ImportedLesson,
        prevention: TextField | None,
        happened: TextField | None,
        cause: TextField | None,
        fix: TextField | None,
        detection: TextField | None,
        recorded_by: uuid.UUID | None,
        now: dt.datetime,
    ) -> tuple[Lesson, list[DomainEvent]]:
        """A devkit lesson met for the first time: recorded with trust ``imported`` under its devkit id, in the
        state its repository has (status, occurrences, dates, prevention), with one ``lesson.recorded`` entry. Its
        prevention is a text, or a kind with its reference when devkit has one, and no text (D223, D228)."""
        _require_prevention(prevention, state.prevention_kind)
        lesson, events = cls.record(
            id=id,
            org_id=org_id,
            human_id=human_id,
            scope_kind=scope_kind,
            project_id=project_id,
            initiative_id=initiative_id,
            title=state.title,
            kind=state.kind,
            severity=state.severity,
            prevention=prevention,
            happened=happened,
            cause=cause,
            fix=fix,
            detection=detection,
            anchors=state.anchors,
            recorded_by=recorded_by,
            trust=TrustLevel.IMPORTED,
            now=now,
            imported=True,
        )
        for name, value in lesson._imported_fields(state, {}).items():
            setattr(lesson, name, value)
        return lesson, events

    @property
    def shared(self) -> bool:
        """May reach other members' sessions: recorded by a person, or confirmed by one."""
        return self.recorded_trust in SHARED_TRUST or self.confirmed_by_member_id is not None

    @property
    def active(self) -> bool:
        return self.status is not LessonStatus.RETIRED

    @property
    def awaits_confirmation(self) -> bool:
        """Written by an agent (or imported for someone else), confirmed by nobody yet, and not ended: it waits for a
        person, and until then reaches only its author (D47). A project's waiting lessons are the Inbox's ask to its
        contributors and maintainers (D493)."""
        return not self.shared and self.active

    def reaches(self, member_id: uuid.UUID | None) -> bool:
        """Whether recall may show this lesson to a session of ``member_id`` (D47)."""
        return self.shared or (member_id is not None and member_id == self.recorded_by_member_id)

    def confirm(self, member_id: uuid.UUID, now: dt.datetime, *, via: str = "console") -> list[DomainEvent]:
        """A person confirms an agent-written lesson, in the console or by importing their own (D67); confirming a
        shared one changes nothing."""
        if self.shared:
            return []
        self.confirmed_by_member_id = member_id
        self.confirmed_at = now
        self.version += 1
        return [DomainEvent("lesson.confirmed", "lesson", self.id, {"via": via})]

    def _require_active(self, event: str) -> None:
        if not self.active:
            raise TransitionNotAllowed("lesson", self.status.value, event, [])

    def recur(
        self, evidence: TextField, *, session_id: uuid.UUID | None, today: dt.date, count: int = 1
    ) -> list[DomainEvent]:
        """``count`` repeats at once: a merge brings over the occurrences of the lesson merged in."""
        self._require_active("recur")
        if count < 1:
            raise ValueError("a recurrence counts at least one occurrence")
        self.occurrences += count
        self.last_seen = max(self.last_seen, today)
        self.version += 1
        payload = {"occurrences": self.occurrences, "session": str(session_id) if session_id else None}
        return [DomainEvent("lesson.recurred", "lesson", self.id, payload, (evidence,))]

    def change(self, changes: LessonChanges, *, based_on: int | None, why: TextField | None) -> list[DomainEvent]:
        self._require_active("change")
        next_version = require_version(self.version, based_on)
        updates: dict[str, Any] = {}
        if not isinstance(changes.title, Unset):
            updates["title"] = bounded_text(changes.title, pointer="/title", minimum=1, maximum=200)
        if not isinstance(changes.severity, Unset):
            updates["severity"] = parse_enum(Severity, changes.severity, "/severity")
        if not isinstance(changes.status, Unset):
            status = parse_enum(LessonStatus, changes.status, "/status")
            if status is LessonStatus.RETIRED:
                raise ValidationFailed(
                    "Retire a lesson with its retire action and a reason.", errors=[("/status", "retired")]
                )
            updates["status"] = status
        for name in _TEXTS:
            value = getattr(changes, name)
            if not isinstance(value, Unset):
                updates[name] = value
        if not isinstance(changes.prevention_kind, Unset):
            updates["prevention_kind"] = bounded_text(
                changes.prevention_kind, pointer="/prevention_kind", minimum=1, maximum=40
            )
        if not isinstance(changes.prevention_ref, Unset):
            updates["prevention_ref"] = bounded_text(
                changes.prevention_ref, pointer="/prevention_ref", minimum=1, maximum=300
            )
        if not isinstance(changes.anchors, Unset):
            updates["anchors"] = changes.anchors
        changed = sorted(name for name, value in updates.items() if getattr(self, name) != value)
        before = self.status
        for name in changed:
            setattr(self, name, updates[name])
        self.version = next_version
        texts = [updates[name] for name in changed if name in _TEXTS and updates[name] is not None]
        if why is not None:
            texts.append(why)
        events = [
            DomainEvent(
                "lesson.changed", "lesson", self.id, {"version": self.version, "changed": changed}, tuple(texts)
            )
        ]
        if self.status is not before:
            events.append(
                DomainEvent("lesson.status_changed", "lesson", self.id, {"from": before.value, "to": self.status.value})
            )
        return events

    def take_imported(
        self, state: ImportedLesson, *, texts: dict[str, TextField | None], why: TextField | None
    ) -> list[DomainEvent]:
        """A later import of the lesson takes the source's state as it stands, a retirement or a return included,
        and journals the fields that changed; ``texts`` holds only the texts that differ."""
        updates = self._imported_fields(state, texts)
        changed = sorted(name for name, value in updates.items() if getattr(self, name) != value)
        if not changed:
            return []
        before = self.status
        for name in changed:
            setattr(self, name, updates[name])
        self.version += 1
        written = [updates[name] for name in changed if name in _TEXTS and updates[name] is not None]
        if why is not None:
            written.append(why)
        events = [
            DomainEvent(
                "lesson.changed", "lesson", self.id, {"version": self.version, "changed": changed}, tuple(written)
            )
        ]
        if self.status is not before:
            events.append(
                DomainEvent("lesson.status_changed", "lesson", self.id, {"from": before.value, "to": self.status.value})
            )
        return events

    def _imported_fields(self, state: ImportedLesson, texts: dict[str, TextField | None]) -> dict[str, Any]:
        if state.occurrences < 1:
            raise ValidationFailed("A lesson happened at least once.", errors=[("/occurrences", "at least 1")])
        updates: dict[str, Any] = {
            "title": bounded_text(state.title, pointer="/title", minimum=1, maximum=200),
            "kind": bounded_text(state.kind, pointer="/kind", minimum=1, maximum=40),
            "severity": parse_enum(Severity, state.severity, "/severity"),
            "status": parse_enum(LessonStatus, state.status, "/status"),
            "occurrences": state.occurrences,
            "prevention_kind": bounded_text(state.prevention_kind, pointer="/prevention", minimum=1, maximum=40)
            if state.prevention_kind
            else None,
            "prevention_ref": bounded_text(state.prevention_ref, pointer="/prevention_ref", minimum=1, maximum=300)
            if state.prevention_ref
            else None,
            "anchors": state.anchors,
            "first_seen": state.first_seen,
            "last_seen": state.last_seen,
        }
        for name in _TEXTS:
            if name in texts:
                updates[name] = texts[name]
        _require_prevention(updates.get("prevention", self.prevention), updates["prevention_kind"])
        return updates

    def retire(self, reason: TextField) -> list[DomainEvent]:
        self._require_active("retire")
        require_reason(reason)
        before = self.status
        self.status = LessonStatus.RETIRED
        self.version += 1
        payload = {"from": before.value, "to": LessonStatus.RETIRED.value}
        return [DomainEvent("lesson.status_changed", "lesson", self.id, payload, (reason,))]

    def supersede(self, *, by: uuid.UUID, reason: TextField) -> list[DomainEvent]:
        return self._end("lesson.superseded", by, reason)

    def merge_into(self, *, keep: uuid.UUID, reason: TextField) -> list[DomainEvent]:
        return self._end("lesson.merged", keep, reason)

    def _end(self, event_type: str, by: uuid.UUID, reason: TextField) -> list[DomainEvent]:
        self._require_active(event_type.split(".")[1])
        if by == self.id:
            raise ValidationFailed("A lesson cannot replace itself.", errors=[("/by", "the same lesson")])
        require_reason(reason)
        self.status = LessonStatus.RETIRED
        if event_type == "lesson.superseded":
            self.superseded_by_lesson_id = by
        else:
            self.merged_into_lesson_id = by
        self.version += 1
        return [DomainEvent(event_type, "lesson", self.id, {"by": str(by)}, (reason,))]


def _require_prevention(text: TextField | None, kind: str | None) -> None:
    """A lesson states its prevention: as a text, or, for an imported one, as a kind (D223, D228)."""
    if text is None and not kind:
        raise ValidationFailed("A lesson states its prevention.", errors=[("/prevention", "required")])
