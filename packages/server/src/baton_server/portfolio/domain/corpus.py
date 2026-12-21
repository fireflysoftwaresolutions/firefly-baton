"""Research corpora (R42.4): a named, versioned list of entries, each a URI or a document version.

An entry is never deleted, only ended: adding or removing one moves the corpus to its next version, and the entries
of version v are those added at or before v and not removed by v, so a finding that cites version v keeps reading
the list it was made from. The time a client says it retrieved an entry is information only (R50.1).
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass
from typing import Any, Final

from pyfly.domain import AggregateRoot

from baton_protocol.problems import ProblemType
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.errors import Conflict, TransitionNotAllowed, ValidationFailed
from baton_server.shared.kernel.events import DomainEvent

TITLE_LIMIT: Final = 300
URI_LIMIT: Final = 2_048


@dataclass(slots=True, eq=False)
class CorpusEntry(AggregateRoot[uuid.UUID]):
    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - a stored entry has its id
    org_id: uuid.UUID
    source_id: uuid.UUID
    title: str
    retrieved_at: dt.datetime
    added_in_version: int
    added_by: Attribution
    added_at: dt.datetime
    uri: str | None = None
    result_id: uuid.UUID | None = None
    removed_in_version: int | None = None

    @classmethod
    def add(
        cls,
        *,
        id: uuid.UUID,
        org_id: uuid.UUID,
        source_id: uuid.UUID,
        version: int,
        uri: str | None,
        result_id: uuid.UUID | None,
        title: str,
        retrieved_at: dt.datetime,
        by: Attribution,
        now: dt.datetime,
    ) -> tuple[CorpusEntry, list[DomainEvent]]:
        """An entry added in corpus ``version`` (the version the addition moves the corpus to)."""
        if (uri is None) == (result_id is None):
            raise ValidationFailed(
                "A corpus entry is a URI or a document version.", errors=[("/uri", "exactly one of uri and result")]
            )
        if uri is not None and not 3 <= len(uri.strip()) <= URI_LIMIT:
            raise ValidationFailed(f"A URI is 3 to {URI_LIMIT} characters.", errors=[("/uri", "length")])
        title = title.strip()
        if not 1 <= len(title) <= TITLE_LIMIT:
            raise ValidationFailed(f"A title is 1 to {TITLE_LIMIT} characters.", errors=[("/title", "length")])
        entry = cls(
            id=id,
            org_id=org_id,
            source_id=source_id,
            title=title,
            retrieved_at=retrieved_at,
            added_in_version=version,
            added_by=by,
            added_at=now,
            uri=uri.strip() if uri is not None else None,
            result_id=result_id,
        )
        return entry, [entry._event("corpus.entry_added", version)]

    @property
    def live(self) -> bool:
        return self.removed_in_version is None

    def in_version(self, version: int) -> bool:
        """The entry belongs to the list of corpus ``version``."""
        return self.added_in_version <= version and (
            self.removed_in_version is None or self.removed_in_version > version
        )

    def remove(self, *, version: int) -> list[DomainEvent]:
        """End the entry in corpus ``version`` (the version the removal moves the corpus to)."""
        if self.removed_in_version is not None:
            raise TransitionNotAllowed("corpus entry", "removed", "remove", [])
        if version <= self.added_in_version:
            raise ValueError("an entry is removed in a version after the one it was added in")
        self.removed_in_version = version
        return [self._event("corpus.entry_removed", version)]

    def _event(self, entry_type: str, version: int) -> DomainEvent:
        payload: dict[str, Any] = {
            "entry": str(self.id),
            "corpus_version": version,
            "uri": self.uri,
            "result": str(self.result_id) if self.result_id is not None else None,
        }
        return DomainEvent(entry_type, "source", self.source_id, payload)


class AliasConflict(Conflict):
    """A pairing that contradicts a known one: the URI already names another provider id in this source."""

    def __init__(self) -> None:
        super().__init__(
            ProblemType.ALIAS_CONFLICT,
            "The URI already names another document of this source; report the pairing the provider gives now.",
        )


@dataclass(frozen=True, slots=True)
class DocumentAlias:
    """A URI and a provider id that name one document of a library (ADR 0031, decision 2): claims under either are
    compared as one document from then on."""

    id: uuid.UUID
    org_id: uuid.UUID
    source_id: uuid.UUID
    uri_key: str
    provider_id: str
    reported_by: Attribution
    created_at: dt.datetime

    def learned(self) -> DomainEvent:
        return DomainEvent(
            "document.alias_learned",
            "source",
            self.source_id,
            {"uri_key": self.uri_key, "provider_id": self.provider_id},
        )
