"""The import's own journal entries, on the organization chain (contracts/events.md, "imports"): ``import.started``
with the SHA-256 of the identity map the admin approved (C-MG-02), ``import.map_changed`` with the digest of the map
that replaced it and its counts (D748), ``import.completed`` or ``import.abandoned`` with
the counts and the audit records baton could not verify (D337, D339), and one ``imported.audit_record`` per devkit
audit record imported: its original id, hash, previous hash, action, time, whether baton checked its hash and its
link, and the member or placeholder its machine identity maps to, never the identity text (G-2). Each is attributed
to the importing member with trust ``imported``.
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

    async def map_changed(
        self,
        principal: Principal,
        import_id: uuid.UUID,
        *,
        dry_run: bool,
        map_sha256: str,
        added: int,
        removed: int,
        remapped: int,
    ) -> None:
        payload = {
            "dry_run": dry_run,
            "identity_map_sha256": map_sha256,
            "added": added,
            "removed": removed,
            "remapped": remapped,
        }
        await self._record(principal, [EntryDraft("import.map_changed", "import", import_id, payload)])

    async def ended(
        self,
        principal: Principal,
        import_id: uuid.UUID,
        *,
        state: str,
        dry_run: bool,
        counts: Mapping[str, int],
        unverified: int,
    ) -> None:
        payload = {
            "source_system": "devkit",
            "dry_run": dry_run,
            "counts": dict(sorted(counts.items())),
            "unverified_audit_records": unverified,
        }
        await self._record(principal, [EntryDraft(f"import.{state}", "import", import_id, payload)])

    async def audit_records(
        self, principal: Principal, import_id: uuid.UUID, payloads: Sequence[Mapping[str, Any]]
    ) -> list[uuid.UUID]:
        drafts = [EntryDraft("imported.audit_record", "import", import_id, dict(payload)) for payload in payloads]
        return await self._record(principal, drafts) if drafts else []
