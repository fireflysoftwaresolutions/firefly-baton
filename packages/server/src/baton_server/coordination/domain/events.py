"""Coordination facts other contexts react to, dispatched in process inside the transaction that raised them."""

from __future__ import annotations

import uuid
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ItemLockExpired:
    """A member-bound work item lock ran out: work moves an in-progress item back to ready (R24.3)."""

    org_id: uuid.UUID
    item_id: uuid.UUID
    claim_id: uuid.UUID
    holder_member_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class HolderNotice:
    """Something happened to a holder's claim that its session hears about once, in its next answer (ADR 0007)."""

    org_id: uuid.UUID
    session_id: uuid.UUID | None
    member_id: uuid.UUID | None
    claim_id: uuid.UUID
    kind: str
    project_id: uuid.UUID | None = None


CoordinationFact = ItemLockExpired | HolderNotice
