"""Coordination facts other contexts react to, dispatched in process inside the transaction that raised them."""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass

from baton_protocol.paths import covers
from baton_server.coordination.domain.scope import branch_key_of
from baton_server.shared.kernel.attribution import Attribution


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
    ``ends_at``: when the claim runs out, for the warnings ahead of its maximum hold or its connector lease.
    ``reason`` and ``by_member_id``: of a ``broken`` claim (claims.md P9), the breaker's reason as they wrote it and
    who broke it; the reason is a person's text, never placed in baton's own words (D258). ``resource``: the resource
    as a person reads it, of a ``broken`` claim and of one ``granted_from_queue`` (AC-51). Whoever places the name
    or the resource in a text cleans them there."""

    org_id: uuid.UUID
    session_id: uuid.UUID | None
    member_id: uuid.UUID | None
    claim_id: uuid.UUID
    kind: str
    project_id: uuid.UUID | None = None
    ends_at: dt.datetime | None = None
    reason: str | None = None
    by_member_id: uuid.UUID | None = None
    resource: str | None = None


EVERY_BRANCH_KEY: tuple[str, ...] = ("**",)
"""The branch key of a claim on every branch (a ``**`` branch scope, or a source with no branches)."""


@dataclass(frozen=True, slots=True)
class ClaimGranted:
    """A member's claim on a source entered the granted state, at once or from the queue: execution tells every
    other member's session live on its place, once, in the grant's unit (R10.3, AC-140). Never raised for a
    renewal, a change of mode or a handoff transfer, nor for a claim with no source (work item locks, named
    resources) or with no member. ``scope``: the claim's resource as a person reads it (``Claim.resource_text``),
    which whoever places it in a text cleans there; ``branch_key``: its branch scope's key."""

    org_id: uuid.UUID
    claim_id: uuid.UUID
    project_id: uuid.UUID
    source_id: uuid.UUID
    holder_member_id: uuid.UUID
    scope: str
    branch_key: tuple[str, ...] = EVERY_BRANCH_KEY

    @property
    def every_branch(self) -> bool:
        return self.branch_key == EVERY_BRANCH_KEY

    def covers_branch(self, branch: str | None) -> bool:
        """Whether a session on ``branch`` works where the claim is, as its briefing lists the claims of its source:
        a session with no branch, on every branch."""
        return branch is None or covers(self.branch_key, branch_key_of(branch))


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
    records the cause on the item, and the inbox closes the holder's warnings of the old end, in the same
    transaction."""

    org_id: uuid.UUID
    item_id: uuid.UUID
    claim_id: uuid.UUID
    cause: str
    holder_member_id: uuid.UUID | None


@dataclass(frozen=True, slots=True)
class ItemLockChanged:
    """A work item lock ended or moved, raised in the unit that changed it, so work journals ``item.lock_changed``
    in the same transaction (ADR 0051, D329). ``cause``: ``expired``, ``broken``, ``released`` or ``transferred``;
    ``successor_claim_id``: the lock's new claim when transferred (a handoff accepted, a member removed, a handoff
    giving the lock back). An expiry also raises ``ItemLockExpired``, which moves the item back to ready."""

    org_id: uuid.UUID
    item_id: uuid.UUID
    claim_id: uuid.UUID
    cause: str
    holder_member_id: uuid.UUID | None
    successor_claim_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None
    attribution: Attribution | None = None
    """Who ended or moved the lock, as its claim entry records it (ADR 0051 decision 5): set when published."""


@dataclass(frozen=True, slots=True)
class CarriedClaimsReleased:
    """Claims a pending handoff carried ended without it, released because the sending session's device or token
    was revoked (D323, ADR 0052 decision 1): the handoff loses them and journals it, and its receivers hear which and
    why, once, so nobody accepts a handoff that silently lost them (D340). Published once per handoff, after the
    revocation's last batch, while every scope of the session is still locked (claims.md P13). ``resources``: each
    claim's resource, as its text names it; ``reason``: the claims' ``ended_reason`` (``device_lost`` with
    ``device_id``, ``token_revoked`` with ``token_id`` when one token was revoked); ``lost``: the device was reported
    lost rather than revoked."""

    org_id: uuid.UUID
    handoff_id: uuid.UUID
    claim_ids: tuple[uuid.UUID, ...]
    resources: tuple[str, ...]
    reason: str
    project_id: uuid.UUID | None = None
    device_id: uuid.UUID | None = None
    lost: bool = False
    token_id: uuid.UUID | None = None
