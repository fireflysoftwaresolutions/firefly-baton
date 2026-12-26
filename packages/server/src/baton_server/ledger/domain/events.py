"""Facts the ledger raises for other contexts (layout.md rule 3: published with ``domain.events``).

They are ``pyfly.domain.DomainEvent`` values raised on the aggregate; pyfly's domain event publisher hands them to
the application's listeners inside the unit of work that saves the aggregate, so a reaction commits or rolls back
with its cause. Journal entries are separate: each transition returns its entry drafts.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from pyfly.domain import DomainEvent


@dataclass(frozen=True, kw_only=True)
class ResultRejected(DomainEvent):
    """An approver rejected a result; the inbox tells its producer (the verification table: "Producer notified")."""

    org_id: uuid.UUID
    result_id: uuid.UUID
    approval_id: uuid.UUID
    producer_member_id: uuid.UUID | None
    rejected_by_member_id: uuid.UUID
    project_id: uuid.UUID | None
    kind: str
