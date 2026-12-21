"""The import's own journal entries, on the organization chain (contracts/events.md, "imports"): ``import.started``
with the SHA-256 of the identity map the admin approved (C-MG-02), ``import.completed`` with the counts, and one
``imported.audit_record`` per verified devkit audit record: its original id, hash, previous hash, action, time and
the member or placeholder its machine identity maps to, never the identity text (G-2). Each is attributed to the
importing member with trust ``imported``.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from pyfly.container import component

from baton_server.integration.devkit.ports import ImportJournal
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.events import ChainRef, EntryDraft
from baton_server.shared.kernel.principal import Principal


@component
class JournalImports(ImportJournal):
    def __init__(self, journal: Journal) -> None:
        self._journal = journal

    async def _record(self, principal: Principal, drafts: Sequence[EntryDraft]) -> list[uuid.UUID]:
        attribution = principal.attribution().with_trust(TrustLevel.IMPORTED)
        entries = await self._journal.record(
            principal.org_id, ChainRef.organization(principal.org_id), drafts, attribution
        )
        return [entry.id for entry in entries]

    async def started(self, principal: Principal, import_id: uuid.UUID, *, dry_run: bool, map_sha256: str) -> None:
        payload = {"source_system": "devkit", "dry_run": dry_run, "identity_map_sha256": map_sha256}
        await self._record(principal, [EntryDraft("import.started", "import", import_id, payload)])

    async def completed(
        self, principal: Principal, import_id: uuid.UUID, *, dry_run: bool, counts: Mapping[str, int]
    ) -> None:
        payload = {"source_system": "devkit", "dry_run": dry_run, "counts": dict(sorted(counts.items()))}
        await self._record(principal, [EntryDraft("import.completed", "import", import_id, payload)])

    async def audit_records(
        self, principal: Principal, import_id: uuid.UUID, payloads: Sequence[Mapping[str, Any]]
    ) -> list[uuid.UUID]:
        drafts = [EntryDraft("imported.audit_record", "import", import_id, dict(payload)) for payload in payloads]
        return await self._record(principal, drafts) if drafts else []
