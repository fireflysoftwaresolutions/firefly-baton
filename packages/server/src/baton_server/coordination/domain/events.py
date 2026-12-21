"""Coordination facts other contexts react to, dispatched in process inside the transaction that raised them."""

from __future__ import annotations

import datetime as dt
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
    """Something happened to a holder's claim that its session hears about once, in its next answer (ADR 0007).
    ``ends_at``: when the claim runs out, for the warnings ahead of its maximum hold or its connector lease."""

    org_id: uuid.UUID
    session_id: uuid.UUID | None
    member_id: uuid.UUID | None
    claim_id: uuid.UUID
    kind: str
    project_id: uuid.UUID | None = None
    ends_at: dt.datetime | None = None


@dataclass(frozen=True, slots=True)
class ItemLockExpiring:
    """A member-bound work item lock runs out in an hour: its holder gets one inbox notice of kind
    ``lock_expiring`` with the renew action (claims.md P4, ADR 0044 decision 10)."""

    org_id: uuid.UUID
    item_id: uuid.UUID
    claim_id: uuid.UUID
    holder_member_id: uuid.UUID
    lease_end: dt.datetime
    project_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class ItemLockRenewed:
    """A work item lock was renewed, and what renewed it (``work_items.lock_renewed_by``, D149 as changed): work
    records the cause on the item in the same transaction."""

    org_id: uuid.UUID
    item_id: uuid.UUID
    claim_id: uuid.UUID
    cause: str


CoordinationFact = ItemLockExpired | HolderNotice | ItemLockExpiring | ItemLockRenewed
