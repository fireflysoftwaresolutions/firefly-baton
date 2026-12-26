"""The project's handoff note (R21.2, R21.3, D130): the four named sections and up to 30 of kind other, each
versioned on its own; and an initiative's sections, written by the same rules (D131).

A section exists once it was first written; a write names the version it was based on, so two people can change
two sections at once and nobody overwrites a section they did not read. A section of kind other has the key
``other-<slug>``, chosen at its first write and never renamed, and a title of its own that a later write may change;
the four named kinds have no title. The generated part of the note (R21.4) is computed from records when the note is
read and is never stored.
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from collections.abc import Collection
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from pyfly.domain import ValueObject

from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.errors import StaleVersion, ValidationFailed
from baton_server.shared.kernel.events import DomainEvent, TextField
from baton_server.shared.kernel.versions import require_version

SECTION_LIMIT: Final = 50_000
TITLE_LIMIT: Final = 120
MAX_OTHER_SECTIONS: Final = 30
SLUG_LIMIT: Final = 60
_OTHER: Final = re.compile(r"^other-(?P<slug>[a-z0-9][a-z0-9-]{0,59})$")
_CONTROL: Final = re.compile(r"[\x00-\x1f\x7f]")


class SectionName(StrEnum):
    PURPOSE = "purpose"
    CURRENT_STATE = "current_state"
    DECISIONS_GOTCHAS = "decisions_gotchas"
    LINKS = "links"


@dataclass(frozen=True, slots=True)
class OtherSection(ValueObject):
    """A section of kind other, by its slug; ``value`` is its key ``other-<slug>``, as ``SectionName.value`` is."""

    slug: str

    @property
    def value(self) -> str:
        return f"other-{self.slug}"

    def __str__(self) -> str:
        return self.value


type SectionKey = SectionName | OtherSection


def section_key(text: str, pointer: str = "/section") -> SectionKey:
    """One of the four named kinds, or ``other-<slug>``; 422 ``validation`` otherwise."""
    try:
        return SectionName(text)
    except ValueError:
        pass
    match = _OTHER.match(text)
    if match is None:
        raise ValidationFailed(
            "A note section is purpose, current_state, decisions_gotchas, links or other-<slug>.",
            errors=[(pointer, "not a note section")],
        )
    return OtherSection(match["slug"])


INITIATIVE_SECTIONS: Final = (SectionName.DECISIONS_GOTCHAS, SectionName.LINKS)
"""The named kinds an initiative's sections take; its goal, scope and current state are its own fields."""


def initiative_section_key(text: str, pointer: str = "/section") -> SectionKey:
    """``decisions_gotchas``, ``links`` or ``other-<slug>``; 422 ``validation`` otherwise."""
    if text in {name.value for name in INITIATIVE_SECTIONS}:
        return SectionName(text)
    match = _OTHER.match(text)
    if match is None:
        raise ValidationFailed(
            "An initiative section is decisions_gotchas, links or other-<slug>; its goal, scope and current state "
            "are its own fields.",
            errors=[(pointer, "not an initiative section")],
        )
    return OtherSection(match["slug"])


def other_key(title: str, taken: Collection[str]) -> OtherSection:
    """The key of a new section of kind other with this title: the title lowercased, every run of other characters
    a hyphen, at most 60 characters, and ``-2``, ``-3`` … when another section of the note has that key."""
    slug = re.sub(r"[^a-z0-9]+", "-", title.casefold()).strip("-")[:SLUG_LIMIT].strip("-") or "section"
    candidate, number = slug, 1
    while f"other-{candidate}" in taken:
        number += 1
        suffix = f"-{number}"
        candidate = slug[: SLUG_LIMIT - len(suffix)].rstrip("-") + suffix
    return OtherSection(candidate)


def _title(section: SectionKey, title: str | None, *, first: bool) -> str | None:
    if isinstance(section, SectionName):
        if title is not None:
            raise ValidationFailed(
                f"The {section.value} section has a fixed heading; only a section of kind other has a title.",
                errors=[("/title", "not for this section")],
            )
        return None
    if title is None:
        if first:
            raise ValidationFailed("A section of kind other needs a title.", errors=[("/title", "required")])
        return None
    title = title.strip()
    if not 1 <= len(title) <= TITLE_LIMIT or _CONTROL.search(title):
        raise ValidationFailed(
            f"A title is one line of 1 to {TITLE_LIMIT} characters.", errors=[("/title", "not a title")]
        )
    return title


@dataclass(slots=True)
class NoteSection:
    org_id: uuid.UUID
    project_id: uuid.UUID
    section: SectionKey
    text: TextField
    version: int
    updated_at: dt.datetime
    updated_by: Attribution | None = None
    """Who wrote the current text, whole (data-model.md, "Attribution columns")."""
    title: str | None = None
    """A section of kind other's heading; None for the four named kinds."""

    @property
    def updated_by_member_id(self) -> uuid.UUID | None:
        if self.updated_by is not None:
            return self.updated_by.member_id or self.updated_by.on_behalf_of
        return self.text.author_member_id

    @classmethod
    def write(
        cls,
        org_id: uuid.UUID,
        project_id: uuid.UUID,
        section: SectionKey,
        text: TextField,
        based_on: int | None,
        now: dt.datetime,
        reason: TextField | None = None,
        *,
        by: Attribution | None = None,
        title: str | None = None,
    ) -> tuple[NoteSection, list[DomainEvent]]:
        """The first write of a section; a base version means the writer read a section that is not there. A
        section of kind other is written with its title."""
        if based_on is not None:
            raise StaleVersion(0)
        note = cls(org_id, project_id, section, text, 1, now, by, _title(section, title, first=True))
        return note, [note._event(reason, note.title)]

    def revise(
        self,
        text: TextField,
        *,
        based_on: int | None,
        now: dt.datetime,
        reason: TextField | None = None,
        by: Attribution | None = None,
        title: str | None = None,
    ) -> list[DomainEvent]:
        """A new text; a section of kind other may also get a new title, which its entry names."""
        renamed = _title(self.section, title, first=False)
        self.version = require_version(self.version, based_on, representation=self.representation())
        self.text = text
        self.updated_at = now
        self.updated_by = by
        changed_title = renamed if renamed is not None and renamed != self.title else None
        if changed_title is not None:
            self.title = changed_title
        return [self._event(reason, changed_title)]

    def representation(self) -> dict[str, object]:
        """The current section, which a stale write answers with (R21.3)."""
        found: dict[str, object] = {"section": self.section.value, "text": self.text.text, "version": self.version}
        if self.title is not None:
            found["title"] = self.title
        return found

    def _event(self, reason: TextField | None, title: str | None) -> DomainEvent:
        texts = (self.text,) if reason is None else (self.text, reason)
        return DomainEvent(
            "note.section_changed",
            "note",
            self.project_id,
            {"section": self.section.value, "version": self.version, "title": title},
            texts=texts,
        )


@dataclass(slots=True)
class InitiativeSection:
    """One authored section of an initiative its fields do not hold: decisions and gotchas, links, or one of kind
    other with its title; written and revised against the version read, as a note's section is (D131)."""

    org_id: uuid.UUID
    initiative_id: uuid.UUID
    section: SectionKey
    text: TextField
    version: int
    updated_at: dt.datetime
    updated_by: Attribution | None = None
    """Who wrote the current text, whole (data-model.md, "Attribution columns")."""
    title: str | None = None
    """A section of kind other's heading; None for decisions and gotchas, and links."""

    @property
    def updated_by_member_id(self) -> uuid.UUID | None:
        if self.updated_by is not None:
            return self.updated_by.member_id or self.updated_by.on_behalf_of
        return self.text.author_member_id

    @classmethod
    def write(
        cls,
        org_id: uuid.UUID,
        initiative_id: uuid.UUID,
        section: SectionKey,
        text: TextField,
        based_on: int | None,
        now: dt.datetime,
        reason: TextField | None = None,
        *,
        by: Attribution | None = None,
        title: str | None = None,
    ) -> tuple[InitiativeSection, list[DomainEvent]]:
        """The first write of a section (its key from ``initiative_section_key``); a base version means the writer
        read a section that is not there."""
        if based_on is not None:
            raise StaleVersion(0)
        found = cls(org_id, initiative_id, section, text, 1, now, by, _title(section, title, first=True))
        return found, [found._event(reason, found.title)]

    def revise(
        self,
        text: TextField,
        *,
        based_on: int | None,
        now: dt.datetime,
        reason: TextField | None = None,
        by: Attribution | None = None,
        title: str | None = None,
    ) -> list[DomainEvent]:
        """A new text; a section of kind other may also get a new title, which its entry names."""
        renamed = _title(self.section, title, first=False)
        self.version = require_version(self.version, based_on, representation=self.representation())
        self.text = text
        self.updated_at = now
        self.updated_by = by
        changed_title = renamed if renamed is not None and renamed != self.title else None
        if changed_title is not None:
            self.title = changed_title
        return [self._event(reason, changed_title)]

    def representation(self) -> dict[str, object]:
        """The current section, which a stale write answers with."""
        found: dict[str, object] = {"section": self.section.value, "text": self.text.text, "version": self.version}
        if self.title is not None:
            found["title"] = self.title
        return found

    def _event(self, reason: TextField | None, title: str | None) -> DomainEvent:
        texts = (self.text,) if reason is None else (self.text, reason)
        return DomainEvent(
            "initiative.section_changed",
            "initiative",
            self.initiative_id,
            {"section": self.section.value, "version": self.version, "title": title},
            texts=texts,
        )
