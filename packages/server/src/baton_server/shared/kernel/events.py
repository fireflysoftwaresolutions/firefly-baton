"""Domain events: what an aggregate transition raises, and what the journal records (one entry per event).

Every transition method returns the events it raised; the application service appends one journal entry per event
in the same transaction (overview, "State machines on the aggregates"). Payloads hold metadata only (R9.7): ids as
UUID strings, paths, hashes, tool names, outcomes, counts, states. Free text travels as ``TextField`` values that
the journal stores as salted commitments, never inside the payload.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class ChainKind(StrEnum):
    ORGANIZATION = "organization"
    PROJECT = "project"
    INITIATIVE = "initiative"


@dataclass(frozen=True, slots=True)
class ChainRef:
    """The chain an entry belongs to: the organization's, a project's or an initiative's (R9.11)."""

    kind: ChainKind
    owner_id: uuid.UUID

    @classmethod
    def organization(cls, org_id: uuid.UUID) -> ChainRef:
        return cls(ChainKind.ORGANIZATION, org_id)

    @classmethod
    def project(cls, project_id: uuid.UUID) -> ChainRef:
        return cls(ChainKind.PROJECT, project_id)

    @classmethod
    def initiative(cls, initiative_id: uuid.UUID) -> ChainRef:
        return cls(ChainKind.INITIATIVE, initiative_id)


@dataclass(frozen=True, slots=True)
class TextField:
    """A free text attached to an event (a reason, a note, a context), stored outside the hashed content.

    ``text_id`` and ``commitment`` are set when the text is already stored (``Journal.store_text``), so a record
    and its journal entry reference one ``texts`` row.
    """

    field: str
    text: str
    author_member_id: uuid.UUID | None = None
    text_id: uuid.UUID | None = None
    commitment: bytes | None = None


@dataclass(frozen=True, slots=True)
class PathMention:
    """A path a fact names (edited, claimed, committed, moved, checked), indexed for queries by path."""

    source_id: uuid.UUID
    path: str
    path_key: str
    role: str


@dataclass(frozen=True, slots=True)
class DomainEvent:
    """One fact. ``type`` is the catalog type of contracts/events.md (``claim.granted``)."""

    type: str
    subject_type: str
    subject_id: uuid.UUID
    payload: Mapping[str, Any] = field(default_factory=dict[str, Any])
    texts: tuple[TextField, ...] = ()
    type_version: int = 1
    paths: tuple[PathMention, ...] = ()

    def with_payload(self, **values: Any) -> DomainEvent:
        merged = dict(self.payload)
        merged.update(values)
        return DomainEvent(
            self.type, self.subject_type, self.subject_id, merged, self.texts, self.type_version, self.paths
        )
