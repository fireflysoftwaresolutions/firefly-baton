"""Sources and their bindings to projects (R2.2, R2.3, R2.5, OQ-16).

A git source is its normalized remote URL; a document source is its normalized base URI. A binding ties a source,
or a path prefix of it, to one project; the prefixes of one source are pairwise disjoint, which the database's
exclusion constraint enforces (the persistence adapter answers a violation with ``BindingOverlap``).
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from pyfly.domain import AggregateRoot

from baton_protocol.paths import (
    InvalidPathError,
    InvalidResourceError,
    normalize_document_uri,
    normalize_remote,
    path_key,
    validate_wire_path,
)
from baton_protocol.problems import ProblemType
from baton_server.shared.kernel.errors import Conflict, TransitionNotAllowed, ValidationFailed
from baton_server.shared.kernel.events import DomainEvent


class SourceKind(StrEnum):
    GIT = "git"
    DOCUMENTS = "documents"


class BindingOverlap(Conflict):
    """A binding whose prefix overlaps a live binding of the same source (R2.3)."""

    def __init__(self) -> None:
        super().__init__(
            ProblemType.BINDING_OVERLAP,
            "The source already has a binding whose path prefix overlaps this one; "
            "prefixes of one source are disjoint.",
        )


def normalize_source_url(kind: SourceKind | str, url: str) -> str:
    """The key that identifies a source in the organization (one source per normalized URL)."""
    try:
        if SourceKind(kind) is SourceKind.GIT:
            return normalize_remote(url)
        return normalize_document_uri(url)
    except (InvalidResourceError, ValueError) as error:
        raise ValidationFailed(
            "The URL is not a remote repository or a document base URI.", errors=[("/url", str(error))]
        ) from error


def normalize_path_prefix(prefix: str, *, case_sensitive: bool = False) -> str:
    """A prefix in its key form: no leading or trailing ``/``, segments casefolded; ``''`` binds the whole source."""
    trimmed = prefix.strip("/")
    if trimmed == "":
        return ""
    try:
        validate_wire_path(trimmed)
    except InvalidPathError as error:
        raise ValidationFailed(
            "The path prefix is not a repository path.", errors=[("/path_prefix", str(error))]
        ) from error
    return "/".join(path_key(trimmed, case_sensitive=case_sensitive))


def _segments(prefix: str) -> tuple[str, ...]:
    return tuple(prefix.split("/")) if prefix else ()


def prefix_covers(prefix: str, key: tuple[str, ...]) -> bool:
    segments = _segments(prefix)
    return key[: len(segments)] == segments


def prefixes_overlap(a: str, b: str) -> bool:
    """Two prefixes overlap when one is a whole-segment prefix of the other (``''`` overlaps everything)."""
    left, right = _segments(a), _segments(b)
    shorter = min(len(left), len(right))
    return left[:shorter] == right[:shorter]


@dataclass(frozen=True, slots=True)
class Source:
    id: uuid.UUID
    org_id: uuid.UUID
    kind: SourceKind
    normalized_url: str
    display_url: str
    created_at: dt.datetime


@dataclass(slots=True, eq=False)
class Binding(AggregateRoot[uuid.UUID]):
    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored aggregate has its id
    org_id: uuid.UUID
    project_id: uuid.UUID
    source_id: uuid.UUID
    path_prefix: str
    created_at: dt.datetime
    normalized_url: str = ""
    unbound_at: dt.datetime | None = None

    @classmethod
    def bind(
        cls,
        *,
        id: uuid.UUID,
        org_id: uuid.UUID,
        project_id: uuid.UUID,
        source_id: uuid.UUID,
        normalized_url: str,
        path_prefix: str,
        now: dt.datetime,
    ) -> tuple[Binding, list[DomainEvent]]:
        binding = cls(id, org_id, project_id, source_id, path_prefix, now, normalized_url)
        return binding, [binding._event("source.bound")]

    @property
    def live(self) -> bool:
        return self.unbound_at is None

    def unbind(self, now: dt.datetime) -> list[DomainEvent]:
        if not self.live:
            raise TransitionNotAllowed("binding", "unbound", "unbind", [])
        self.unbound_at = now
        return [self._event("source.unbound")]

    def _event(self, event_type: str) -> DomainEvent:
        payload = {
            "source": str(self.source_id),
            "normalized_url": self.normalized_url,
            "path_prefix": self.path_prefix,
        }
        return DomainEvent(event_type, "binding", self.id, payload)


def overlapping(bindings: Iterable[Binding], source_id: uuid.UUID, prefix: str) -> Binding | None:
    """The live binding of the source that overlaps ``prefix``, if any (the check before the constraint)."""
    for binding in bindings:
        if binding.live and binding.source_id == source_id and prefixes_overlap(binding.path_prefix, prefix):
            return binding
    return None


def binding_for_path(bindings: Iterable[Binding], path: str | None, *, case_sensitive: bool = False) -> Binding | None:
    """The live binding that covers ``path``; with no path, the source's whole-source binding only."""
    live = [binding for binding in bindings if binding.live]
    if path is None:
        return next((binding for binding in live if binding.path_prefix == ""), None)
    trimmed = path.strip("/")
    try:
        key = path_key(validate_wire_path(trimmed), case_sensitive=case_sensitive) if trimmed else ()
    except InvalidPathError:
        return None
    covering = [binding for binding in live if prefix_covers(binding.path_prefix, key)]
    return max(covering, key=lambda binding: len(_segments(binding.path_prefix)), default=None)
