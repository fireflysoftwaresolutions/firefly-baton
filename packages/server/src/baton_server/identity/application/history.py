"""The history access reason (D51, ADR 0025, R16.11, D81), for the contexts that answer history queries.

Execution (``listSessions``, ``getSession``) and the journal (``listJournalEntries``) call
``HistoryAccess.permit`` before they read, when a filter names another member, that member's agent, device or
session. It checks the reader's role and reason and appends ``access.member_history_read`` in a unit of its own
(``REQUIRES_NEW``), committed before the read answers: a query that fails afterwards still leaves the record, and a
read-only query unit is never turned into a writing one.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from pyfly.container import service
from pyfly.data.transaction import Isolation, Propagation, TransactionTemplate

from baton_server.identity.domain.history import HistoryOperation, HistoryRead, permit_history_read
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.events import ChainRef
from baton_server.shared.kernel.principal import Principal


@service
class HistoryAccess:
    def __init__(self, journal: Journal) -> None:
        self._journal = journal

    async def permit(
        self,
        principal: Principal,
        *,
        subject_member_id: uuid.UUID,
        operation: HistoryOperation,
        filters: Sequence[str],
        reason_header: str | None,
    ) -> HistoryRead | None:
        """None when the subject is the caller (no reason needed); else the recorded read, or a refusal: 403
        ``forbidden`` for a reader who is neither admin nor auditor, 422 ``reason-required`` without a reason."""
        if principal.member_id is not None and principal.member_id == subject_member_id:
            return None
        read = permit_history_read(
            reader_role=principal.org_role,
            reader_member_id=principal.member_id,
            subject_member_id=subject_member_id,
            operation=operation,
            filters=filters,
            reason_header=reason_header,
        )

        async def append() -> None:
            await self._journal.record(
                principal.org_id, ChainRef.organization(principal.org_id), [read.entry()], principal.attribution()
            )

        await TransactionTemplate(isolation=Isolation.READ_COMMITTED, propagation=Propagation.REQUIRES_NEW).execute(
            append
        )
        return read
