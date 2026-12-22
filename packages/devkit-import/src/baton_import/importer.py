"""Read a handoff repository into a local plan, and send it to the import API.

``plan_import(root)`` reads everything and touches no server: what would be sent, what is skipped and why, the
audit chain breaks, the secrets redacted and the identities to map. ``run_import(client, root, …)`` opens an import
(``createImport``, with the chain breaks it found; ``getImport`` tells a new or resumed import from a completed
one), sends the records in batches of at most 500 (``importBatch``, each with an idempotency key made of the import
and the batch's records, so a retried batch applies once), and closes it (``completeImport``), returning the
server's report. A dry run sends the same records to a dry-run import, which applies every batch as an import
would, then undoes it, and keeps only its report (R32.7).
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from baton_import.audit import ChainBreak
from baton_import.parsers import READERS, Context
from baton_import.records import ImportRecord, Problem, Skipped, sort_key
from baton_import.repository import HandoffRepository
from baton_import.secrets import Redactor

BATCH_SIZE = 500
# The server's limit for one batch body (C-BE-25); a batch stops short of it.
BATCH_BYTES = 7 * 1024 * 1024
# The audit files ``ImportCreate.chain_breaks`` names, and how many breaks it takes.
SENT_BREAK_FILE = re.compile(r"audit/[^/]{1,200}/[0-9]{4}-[0-9]{2}\.jsonl")
MAX_CHAIN_BREAKS = 2000


@dataclass(frozen=True, slots=True)
class LocalPlan:
    source_ref: str
    source_commit: str | None
    records: tuple[ImportRecord, ...]
    skipped: tuple[Skipped, ...]
    problems: tuple[Problem, ...]
    chain_breaks: tuple[ChainBreak, ...]
    secrets: Mapping[str, int]
    identities: frozenset[str]

    def counts(self) -> dict[str, int]:
        return dict(sorted(Counter(record.kind for record in self.records).items()))

    def sent_chain_breaks(self) -> list[dict[str, Any]]:
        """The breaks ``ImportCreate.chain_breaks`` can name: those of an audit month file. A break in a day file or
        a held day stays in the local summary; the importer sends no record after it either way."""
        return [
            {"file": b.file, "first_bad_line": b.first_bad_line, "kind": b.kind}
            for b in self.chain_breaks
            if SENT_BREAK_FILE.fullmatch(b.file)
        ][:MAX_CHAIN_BREAKS]

    def summary(self) -> dict[str, Any]:
        """The local part of the dry-run report: what the files hold, before the server says what it would do."""
        return {
            "records": self.counts(),
            "skipped": [{"file": s.file, "reason": s.reason} for s in self.skipped],
            "problems": [{"file": p.file, "message": p.message} for p in self.problems],
            "chain_breaks": [
                {"file": b.file, "first_bad_line": b.first_bad_line, "kind": b.kind} for b in self.chain_breaks
            ],
            "secrets_redacted": sum(self.secrets.values()),
            "identities": sorted(self.identities),
        }


def plan_import(root: Path) -> LocalPlan:
    repo = HandoffRepository(root)
    ctx = Context(repo, Redactor())
    for reader in READERS:
        reader(ctx)
    identities: set[str] = set()
    for record in ctx.records:
        identities |= record.identities
    return LocalPlan(
        source_ref=repo.fingerprint(),
        source_commit=repo.head,
        records=tuple(sorted(ctx.records, key=sort_key)),
        skipped=tuple(ctx.skipped),
        problems=tuple(ctx.problems),
        chain_breaks=tuple(ctx.chain_breaks),
        secrets=dict(ctx.redactor.found),
        identities=frozenset(identities),
    )


def batches(
    records: Sequence[ImportRecord], size: int = BATCH_SIZE, max_bytes: int = BATCH_BYTES
) -> list[list[ImportRecord]]:
    """Consecutive batches of at most ``size`` records and about ``max_bytes`` of JSON each, in apply order."""
    out: list[list[ImportRecord]] = []
    current: list[ImportRecord] = []
    weight = 0
    for record in records:
        cost = len(repr(record.wire()).encode())
        if current and (len(current) >= size or weight + cost > max_bytes):
            out.append(current)
            current, weight = [], 0
        current.append(record)
        weight += cost
    if current:
        out.append(current)
    return out


class ImportApi(Protocol):
    """The part of ``baton_sdk.BatonClient`` the importer uses."""

    def request(self, method: str, path: str, *, json: object = None, idempotency_key: str | None = None) -> Any: ...


@dataclass
class ImportOutcome:
    import_id: str
    dry_run: bool
    report: dict[str, Any]
    local: dict[str, Any]
    batches: int = 0
    state: str = "open"
    replies: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])


def _key(*parts: str) -> str:
    return "devkit-import-" + hashlib.sha256("\n".join(parts).encode()).hexdigest()[:40]


def _json(response: Any) -> dict[str, Any]:
    body = response.json() if hasattr(response, "json") else response
    if not isinstance(body, dict):
        raise ValueError("the import API answered with something other than a JSON object")
    return body


MAX_REOPENS = 1000


def _open(client: ImportApi, create: Mapping[str, Any], key: str) -> dict[str, Any]:
    """Open the import, or resume the one an earlier run of the same repository opened and did not complete.

    The key is the same for every run of the same repository, so a run that stopped resumes its import and a
    retried batch applies once. A run after a completed import would replay that import's answers instead of
    importing: when the import the key answers is no longer open, the next key is made of it, and a new import
    opens. Each key still answers one import, so every call stays safe to retry."""
    for _ in range(MAX_REOPENS):
        opened = _json(client.request("POST", "/v1/imports", json=create, idempotency_key=key))
        current = _json(client.request("GET", f"/v1/imports/{opened['id']}"))
        if current.get("state") == "open":
            return opened
        key = _key(key, str(opened["id"]))
    raise RuntimeError(f"no import opened after {MAX_REOPENS} completed imports of this repository")


def run_import(
    client: ImportApi,
    root: Path,
    *,
    dry_run: bool,
    identity_map: Mapping[str, Mapping[str, str]] | None = None,
    progress: Callable[[str], None] | None = None,
    plan: LocalPlan | None = None,
) -> ImportOutcome:
    say = progress or (lambda _message: None)
    plan = plan or plan_import(root)
    say(f"read {len(plan.records)} records from the handoff repository")
    create: dict[str, Any] = {
        "source_system": "devkit",
        "source_ref": plan.source_ref,
        "dry_run": dry_run,
        "identity_map": {k: dict(v) for k, v in (identity_map or {}).items()},
    }
    if plan.source_commit:
        create["source_commit"] = plan.source_commit
    if sent := plan.sent_chain_breaks():
        create["chain_breaks"] = sent
    key = _key(
        plan.source_ref,
        plan.source_commit or "",
        str(dry_run),
        repr(sorted(create["identity_map"].items())),
        repr(sent),
    )
    opened = _open(client, create, key)
    import_id = str(opened["id"])
    outcome = ImportOutcome(import_id, dry_run, dict(opened.get("report") or {}), plan.summary())
    groups = batches(plan.records)
    for number, group in enumerate(groups, 1):
        body = {"records": [record.wire() for record in group]}
        key = _key(import_id, *(f"{r.source_id}:{r.source_version}" for r in group))
        reply = _json(client.request("POST", f"/v1/imports/{import_id}/batches", json=body, idempotency_key=key))
        outcome.replies.append(reply)
        outcome.batches = number
        say(f"batch {number} of {len(groups)}: {len(group)} records")
    closed = _json(
        client.request("POST", f"/v1/imports/{import_id}:complete", idempotency_key=_key(import_id, "complete"))
    )
    outcome.report = dict(closed.get("report") or {})
    outcome.state = str(closed.get("state") or "completed")
    return outcome
