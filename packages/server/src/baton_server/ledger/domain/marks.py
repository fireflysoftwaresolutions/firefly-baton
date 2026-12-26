"""Marks on results, computed when they are read and never stored (R44.4, R44.5, ADR 0032 decision 6).

``source_changed`` and ``source_missing`` come from the latest independent fact check of each citation of a finding;
``input_changed`` from a newer version of a dataset an analysis read. A result derived from marked results (a report
built on a finding, an analysis on an analysis) shows their marks too: the reader walks the trace for them.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

from pyfly.domain import ValueObject

from baton_protocol.ids import encode
from baton_server.ledger.domain.findings import Citation, CitationOutcome
from baton_server.ledger.domain.results import DatasetRef
from baton_server.ledger.domain.titles import ResultLabel


class MarkKind(StrEnum):
    INPUT_CHANGED = "input_changed"
    SOURCE_CHANGED = "source_changed"
    SOURCE_MISSING = "source_missing"


@dataclass(frozen=True, slots=True)
class Mark(ValueObject):
    """``ResultMark``: what is marked, because of which newer dataset version (``res_``) or citation (``cit_``), since
    when, and on which record: the finding or the analysis whose own mark it is, which a result derived from it
    names."""

    kind: MarkKind
    because: str
    since: dt.datetime
    on: ResultLabel


_CITATION_MARKS = {
    CitationOutcome.CHANGED: MarkKind.SOURCE_CHANGED,
    CitationOutcome.GONE: MarkKind.SOURCE_MISSING,
    CitationOutcome.UNREACHABLE: MarkKind.SOURCE_MISSING,
}


def citation_marks(citations: Iterable[Citation], on: ResultLabel) -> list[Mark]:
    """The marks of the finding ``on``: each citation whose latest fact check found it changed, gone or unreachable,
    in order."""
    marks: list[Mark] = []
    for citation in sorted(citations, key=lambda c: c.ordinal):
        kind = _CITATION_MARKS.get(citation.latest_outcome) if citation.latest_outcome is not None else None
        if kind is not None and citation.latest_checked_at is not None:
            marks.append(Mark(kind, encode("cit", citation.id), citation.latest_checked_at, on))
    return marks


def input_marks(
    inputs: Sequence[tuple[uuid.UUID, DatasetRef, dt.datetime]],
    newest: Mapping[DatasetRef, tuple[uuid.UUID, dt.datetime]],
    on: ResultLabel,
) -> list[Mark]:
    """The marks of the analysis ``on``: each dataset version it read (id, dataset, recorded time) whose dataset has a
    version recorded after it, named with that newest version and its time (R44.5)."""
    marks: list[Mark] = []
    for used, dataset, recorded_at in inputs:
        latest = newest.get(dataset)
        if latest is not None and latest[0] != used and latest[1] > recorded_at:
            marks.append(Mark(MarkKind.INPUT_CHANGED, encode("res", latest[0]), latest[1], on))
    return marks


def merged(*groups: Iterable[Mark]) -> list[Mark]:
    """Marks of a result and of what it was derived from, each once per kind, cause and record, oldest first, then by
    kind, cause and record: two analyses of one older dataset version each keep their mark."""
    seen: dict[tuple[MarkKind, str, uuid.UUID], Mark] = {}
    for group in groups:
        for mark in group:
            seen.setdefault((mark.kind, mark.because, mark.on.id), mark)
    return sorted(seen.values(), key=lambda m: (m.since, m.kind.value, m.because, m.on.id))
