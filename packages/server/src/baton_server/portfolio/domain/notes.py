"""The project's handoff note (R21.2, R21.3): four sections, each versioned on its own.

A section exists once it was first written; a write names the version it was based on, so two people can change
two sections at once and nobody overwrites a section they did not read. The generated part of the note (R21.4) is
computed from records when the note is read and is never stored.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.errors import StaleVersion
from baton_server.shared.kernel.events import DomainEvent, TextField
from baton_server.shared.kernel.versions import require_version

SECTION_LIMIT: Final = 50_000


class SectionName(StrEnum):
    PURPOSE = "purpose"
    CURRENT_STATE = "current_state"
    DECISIONS_GOTCHAS = "decisions_gotchas"
    LINKS = "links"


@dataclass(slots=True)
class NoteSection:
    org_id: uuid.UUID
    project_id: uuid.UUID
    section: SectionName
    text: TextField
    version: int
    updated_at: dt.datetime
    updated_by: Attribution | None = None
    """Who wrote the current text, whole (data-model.md, "Attribution columns")."""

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
        section: SectionName,
        text: TextField,
        based_on: int | None,
        now: dt.datetime,
        reason: TextField | None = None,
        *,
        by: Attribution | None = None,
    ) -> tuple[NoteSection, list[DomainEvent]]:
        """The first write of a section; a base version means the writer read a section that is not there."""
        if based_on is not None:
            raise StaleVersion(0)
        note = cls(org_id, project_id, section, text, 1, now, by)
        return note, [note._event(reason)]

    def revise(
        self,
        text: TextField,
        *,
        based_on: int | None,
        now: dt.datetime,
        reason: TextField | None = None,
        by: Attribution | None = None,
    ) -> list[DomainEvent]:
        self.version = require_version(self.version, based_on, representation=self.representation())
        self.text = text
        self.updated_at = now
        self.updated_by = by
        return [self._event(reason)]

    def representation(self) -> dict[str, object]:
        """The current section, which a stale write answers with (R21.3)."""
        return {"section": self.section.value, "text": self.text.text, "version": self.version}

    def _event(self, reason: TextField | None) -> DomainEvent:
        texts = (self.text,) if reason is None else (self.text, reason)
        return DomainEvent(
            "note.section_changed",
            "note",
            self.project_id,
            {"section": self.section.value, "version": self.version},
            texts=texts,
        )
