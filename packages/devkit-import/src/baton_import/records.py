"""Import records: what the importer sends to ``POST /v1/imports/{id}/batches`` (``ImportRecord`` in
contracts/openapi.yaml).

``source_id`` is stable across runs (a devkit id, a project key, an initiative slug, a digest of an immutable
line), and ``source_version`` grows when the source changes (devkit's own version where the record has one, else
the time of the last commit that changed it), so a second import of the same repository applies nothing (R32.5).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from baton_import.changelog import Entry

KINDS = (
    "project",
    "note",
    "initiative",
    "item",
    "plan",
    "session_line",
    "lesson",
    "delivery_policy",
    "audit_record",
    "operation",
)
# The order a batch is applied in: a project before its note, items, plans and lessons; an initiative after the
# projects it joins; records of one source in version order.
APPLY_ORDER = {kind: index for index, kind in enumerate(KINDS)}
MAX_CHANGELOG = 2000


@dataclass(frozen=True, slots=True)
class ImportRecord:
    kind: str
    source_id: str
    source_version: int
    source_file: str
    payload: dict[str, Any]
    changelog: tuple[Entry, ...] = ()
    source_commit: str | None = None
    identities: frozenset[str] = field(default=frozenset[str]())

    def wire(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "kind": self.kind,
            "source_id": self.source_id,
            "source_version": self.source_version,
            "source_file": self.source_file,
            "payload": self.payload,
        }
        if self.source_commit:
            out["source_commit"] = self.source_commit
        if self.changelog:
            out["changelog"] = [entry.wire() for entry in self.changelog[-MAX_CHANGELOG:]]
        return out


def sort_key(record: ImportRecord) -> tuple[int, str, int]:
    """Apply order; audit records in chain order, because the server checks each link against the record before."""
    if record.kind == "audit_record":
        return APPLY_ORDER[record.kind], str(record.payload["chain"]), int(record.payload["position"])
    return APPLY_ORDER[record.kind], record.source_id, record.source_version


@dataclass(frozen=True, slots=True)
class Skipped:
    """A file the importer read and does not import, with the reason."""

    file: str
    reason: str


@dataclass(frozen=True, slots=True)
class Problem:
    """A file the importer could not read as what its place says it is."""

    file: str
    message: str
