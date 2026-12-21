"""Claims: resources, modes, holders, leases and the claim state machine (docs/architecture/claims.md, ADR 0005).

A claim is one holder's hold on one resource (1 to 100 patterns of one source, a document, a named resource, a work
item or an activity) in one mode. Its state changes only inside an open claim scope; a terminal claim never changes
again. Fencing tokens are drawn by the caller (one global sequence) and passed in.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Any

from baton_protocol.canonical import format_time
from baton_protocol.paths import Pattern, documents_overlap, keys_overlap
from baton_server.shared.kernel.errors import TransitionNotAllowed
from baton_server.shared.kernel.events import DomainEvent, TextField


class Mode(StrEnum):
    EXCLUSIVE = "exclusive"
    SHARED = "shared"
    INTENT = "intent"

    @property
    def strength(self) -> int:
        return {Mode.EXCLUSIVE: 2, Mode.SHARED: 1, Mode.INTENT: 0}[self]


def compatible(requested: Mode, held: Mode) -> bool:
    """The compatibility table of claims.md: only exclusive against exclusive or shared, and shared against
    exclusive, conflict; anything with intent is compatible (and listed)."""
    if Mode.INTENT in (requested, held):
        return True
    return requested is Mode.SHARED and held is Mode.SHARED


class ClaimState(StrEnum):
    WAITING = "waiting"
    GRANTED = "granted"
    RELEASED = "released"
    EXPIRED = "expired"
    TRANSFERRED = "transferred"
    BROKEN = "broken"
    DENIED = "denied"

    @property
    def terminal(self) -> bool:
        return self not in (ClaimState.WAITING, ClaimState.GRANTED)


class LeaseClass(StrEnum):
    SESSION = "session"
    MEMBER = "member"


class ResourceKind(StrEnum):
    PATH = "path"
    DOC = "doc"
    NAMED = "named"
    ITEM = "item"
    ACTIVITY = "activity"


@dataclass(frozen=True, slots=True)
class ClaimPattern:
    """A stored pattern: the validated pattern, its keys, and whether it is an exact claim on an exempt path."""

    pattern: Pattern
    exempt_exact: bool = False

    @property
    def text(self) -> str:
        return self.pattern.pattern

    @property
    def key(self) -> tuple[str, ...]:
        return self.pattern.key


def patterns_overlap(a: ClaimPattern, b: ClaimPattern) -> bool:
    """Exact exempt claims conflict only with exact claims on the same key; otherwise exemptions are ignored
    (a conservative over-approximation, ADR 0006)."""
    if a.exempt_exact or b.exempt_exact:
        return a.pattern.is_literal and b.pattern.is_literal and a.pattern.pattern_key == b.pattern.pattern_key
    return keys_overlap(a.key, b.key)


@dataclass(frozen=True, slots=True)
class Holder:
    """A session (with its member and lane) for session-bound claims, or the member for a work item lock."""

    session_id: uuid.UUID | None
    member_id: uuid.UUID | None
    service_account_id: uuid.UUID | None = None
    lane_id: uuid.UUID | None = None


@dataclass(slots=True)
class Claim:
    org_id: uuid.UUID
    id: uuid.UUID
    kind: ResourceKind
    scope: str
    lease_class: LeaseClass
    holder: Holder
    mode: Mode
    state: ClaimState
    requested_at: dt.datetime
    project_id: uuid.UUID | None = None
    source_id: uuid.UUID | None = None
    branch_scope: Pattern | None = None
    patterns: tuple[ClaimPattern, ...] = ()
    doc_uri: str | None = None
    named_key: str | None = None
    item_id: uuid.UUID | None = None
    activity_id: uuid.UUID | None = None
    reason: TextField | None = None
    auto: bool = False
    created_via: str = "api"
    fencing_token: int | None = None
    queued_at: dt.datetime | None = None
    wait_until: dt.datetime | None = None
    granted_at: dt.datetime | None = None
    hold_until: dt.datetime | None = None
    lease_end: dt.datetime | None = None
    linked_branch: str | None = None
    carried_by_handoff_id: uuid.UUID | None = None
    ended_at: dt.datetime | None = None
    ended_reason: str | None = None
    predecessor_claim_id: uuid.UUID | None = None
    successor_claim_id: uuid.UUID | None = None
    version: int = 1
    # Loaded with the claim, not stored on it: the holder session's lease end and state, a carrying handoff's expiry.
    session_lease_end: dt.datetime | None = None
    session_live: bool = True
    carried_until: dt.datetime | None = None
    changed: bool = field(default=False, compare=False)

    # -- leases ----------------------------------------------------------------------------------------------------
    def effective_end(self) -> dt.datetime | None:
        """claims.md "Leases and effective expiry"."""
        if self.carried_by_handoff_id is not None:
            return self.carried_until
        if self.lease_class is LeaseClass.MEMBER:
            return self.lease_end
        if self.session_lease_end is None:
            return self.hold_until
        if self.hold_until is None:
            return self.session_lease_end
        return min(self.session_lease_end, self.hold_until)

    def live(self, now: dt.datetime) -> bool:
        end = self.effective_end()
        return self.state is ClaimState.GRANTED and end is not None and end > now

    def due_reason(self, now: dt.datetime) -> str | None:
        """Why a granted or waiting claim is due at ``now`` (P7), or None."""
        if self.state is ClaimState.GRANTED:
            if self.live(now):
                return None
            if self.carried_by_handoff_id is not None:
                return "handoff_window"
            if self.lease_class is LeaseClass.MEMBER:
                return "lease"
            if (
                self.hold_until is not None
                and self.hold_until <= now
                and (self.session_lease_end is None or self.hold_until <= self.session_lease_end)
            ):
                return "max_hold"
            return "lease"
        if self.state is ClaimState.WAITING:
            if self.wait_until is not None and self.wait_until <= now:
                return "wait_time"
            if not self.session_live:
                return "session_stale"
        return None

    def seconds_remaining(self, now: dt.datetime) -> int:
        end = self.effective_end()
        return max(0, int((end - now).total_seconds())) if end is not None else 0

    # -- relations -------------------------------------------------------------------------------------------------
    def same_holder(self, holder: Holder) -> bool:
        """Claims of the same session never conflict (lanes included); a member-bound lock covers every session of
        its member; claims of another session of the same member do conflict (R5.2)."""
        if self.lease_class is LeaseClass.MEMBER:
            return holder.member_id is not None and holder.member_id == self.holder.member_id
        return holder.session_id is not None and holder.session_id == self.holder.session_id

    def overlaps(self, other: Claim) -> bool:
        """Two claims of one scope overlap when some resource is covered by both."""
        if self.kind is not other.kind:
            return False
        if self.kind is ResourceKind.PATH:
            if self.source_id != other.source_id:
                return False
            if (
                self.branch_scope is not None
                and other.branch_scope is not None
                and not keys_overlap(self.branch_scope.key, other.branch_scope.key)
            ):
                return False
            return any(patterns_overlap(a, b) for a in self.patterns for b in other.patterns)
        if self.kind is ResourceKind.DOC:
            return (
                self.doc_uri is not None
                and other.doc_uri is not None
                and documents_overlap(self.doc_uri, other.doc_uri)
            )
        return self.resource_value() == other.resource_value()

    def conflicts_with(self, other: Claim) -> bool:
        """Overlapping, of another holder, and incompatible in mode."""
        return not other.same_holder(self.holder) and self.overlaps(other) and not compatible(self.mode, other.mode)

    def resource_value(self) -> str:
        if self.kind is ResourceKind.NAMED:
            return self.named_key or ""
        if self.kind is ResourceKind.ITEM:
            return str(self.item_id)
        if self.kind is ResourceKind.ACTIVITY:
            return str(self.activity_id)
        if self.kind is ResourceKind.DOC:
            return self.doc_uri or ""
        return "\n".join(pattern.pattern.pattern_key for pattern in self.patterns)

    def same_resource(self, other: Claim) -> bool:
        """Identical keys, mode-independent: the same patterns (as keys), branch scope, document, name or item."""
        if self.kind is not other.kind:
            return False
        if self.kind is ResourceKind.PATH:
            mine = sorted(pattern.pattern.pattern_key for pattern in self.patterns)
            theirs = sorted(pattern.pattern.pattern_key for pattern in other.patterns)
            same_branch = (self.branch_scope.pattern_key if self.branch_scope else "**") == (
                other.branch_scope.pattern_key if other.branch_scope else "**"
            )
            return self.source_id == other.source_id and mine == theirs and same_branch
        return self.resource_value() == other.resource_value()

    def covers_claim(self, other: Claim) -> bool:
        """Every pattern of ``other`` is covered by one of mine, on a branch scope that contains its own (P1 4b)."""
        if self.kind is not other.kind:
            return False
        if self.kind is not ResourceKind.PATH:
            return self.resource_value() == other.resource_value()
        if self.source_id != other.source_id:
            return False
        mine_branch = self.branch_scope.pattern_key if self.branch_scope else "**"
        their_branch = other.branch_scope.pattern_key if other.branch_scope else "**"
        if mine_branch not in ("**", their_branch):
            return False
        return all(any(_pattern_contains(mine, theirs) for mine in self.patterns) for theirs in other.patterns)

    # -- transitions -----------------------------------------------------------------------------------------------
    def _require(self, event: str, *states: ClaimState) -> None:
        if self.state not in states:
            raise TransitionNotAllowed("claim", self.state.value, event, _ALLOWED[self.state])

    def grant(
        self,
        *,
        token: int,
        now: dt.datetime,
        max_hold: dt.timedelta | None,
        lock_time: dt.timedelta | None,
        via: str,
        listed: tuple[uuid.UUID, ...] = (),
    ) -> DomainEvent:
        self._require("grant", ClaimState.WAITING, ClaimState.GRANTED)
        if self.state is ClaimState.GRANTED and self.fencing_token is not None:
            raise TransitionNotAllowed("claim", self.state.value, "grant", _ALLOWED[self.state])
        self.state = ClaimState.GRANTED
        self.fencing_token = token
        self.granted_at = now
        self.wait_until = None
        if self.lease_class is LeaseClass.SESSION:
            self.hold_until = now + max_hold if max_hold is not None else None
        else:
            self.lease_end = now + (lock_time or dt.timedelta(hours=8))
        self.changed = True
        return self.event(
            "claim.granted",
            {
                "resource_key": self.resource_key(),
                "kind": self.kind.value,
                "patterns": [pattern.text for pattern in self.patterns],
                "branch_scope": self.branch_scope.pattern if self.branch_scope else "**",
                "mode": self.mode.value,
                "fencing_token": token,
                "lease_class": self.lease_class.value,
                "hold_until": self.hold_until,
                "lease_end": self.lease_end,
                "via": via,
                "auto": self.auto,
                "listed": list(listed),
            },
            texts=(self.reason,) if self.reason is not None and via == "request" else (),
        )

    def queue(
        self, *, now: dt.datetime, wait_until: dt.datetime, position: int, blocked_by: list[uuid.UUID]
    ) -> DomainEvent:
        self._require("queue", ClaimState.WAITING)
        self.queued_at = now
        self.wait_until = wait_until
        self.changed = True
        return self.event(
            "claim.queued",
            {"position": position, "blocked_by": blocked_by, "wait_until": wait_until},
            texts=(self.reason,) if self.reason is not None else (),
        )

    def deny(self, *, now: dt.datetime, reason: str, conflicts: list[uuid.UUID]) -> DomainEvent:
        self._require("deny", ClaimState.WAITING)
        self.state = ClaimState.DENIED
        self.ended_at = now
        self.ended_reason = "queue_full" if reason == "queue_full" else "denied"
        self.changed = True
        return self.event("claim.denied", {"reason": reason, "conflicts": conflicts})

    def end(self, *, now: dt.datetime, state: ClaimState, reason: str) -> None:
        self.state = state
        self.ended_at = now
        self.ended_reason = reason
        self.carried_by_handoff_id = None if state is not ClaimState.TRANSFERRED else self.carried_by_handoff_id
        self.changed = True

    def release(self, *, now: dt.datetime, reason: str = "released") -> DomainEvent:
        self._require("release", ClaimState.GRANTED)
        self.end(now=now, state=ClaimState.RELEASED, reason=reason)
        return self.event("claim.released", {"reason": reason})

    def withdraw(self, *, now: dt.datetime) -> DomainEvent:
        self._require("withdraw", ClaimState.WAITING)
        self.end(now=now, state=ClaimState.RELEASED, reason="withdrawn")
        return self.event("claim.withdrawn", {})

    def expire(self, *, now: dt.datetime, reason: str) -> DomainEvent:
        self._require("expire", ClaimState.GRANTED, ClaimState.WAITING)
        self.end(now=now, state=ClaimState.EXPIRED, reason=reason)
        return self.event("claim.expired", {"reason": reason})

    def break_(self, *, now: dt.datetime, by: uuid.UUID, holder_was_active: bool, reason: TextField) -> DomainEvent:
        self._require("break", ClaimState.GRANTED)
        self.end(now=now, state=ClaimState.BROKEN, reason="broken")
        return self.event("claim.broken", {"by": by, "holder_was_active": holder_was_active}, texts=(reason,))

    def transfer(
        self, *, now: dt.datetime, to_claim: uuid.UUID, handoff: uuid.UUID, reason: str = "transferred"
    ) -> DomainEvent:
        self._require("transfer", ClaimState.GRANTED)
        self.successor_claim_id = to_claim
        self.end(now=now, state=ClaimState.TRANSFERRED, reason=reason)
        return self.event("claim.transferred", {"to_claim": to_claim, "handoff": handoff})

    def upgrade(self, *, token: int) -> DomainEvent:
        self._require("upgrade", ClaimState.GRANTED)
        if self.mode is not Mode.SHARED:
            raise TransitionNotAllowed("claim", self.state.value, "upgrade", _ALLOWED[self.state])
        self.mode = Mode.EXCLUSIVE
        self.fencing_token = token
        self.changed = True
        return self.event("claim.upgraded", {"from": "shared", "to": "exclusive", "fencing_token": token})

    def extend(self, *, pattern: ClaimPattern, moved_from: str) -> DomainEvent:
        self._require("extend", ClaimState.GRANTED)
        self.patterns = (*self.patterns, pattern)
        self.changed = True
        return self.event("claim.extended", {"added_pattern": pattern.text, "from": moved_from})

    def renew_lock(self, *, now: dt.datetime, lock_time: dt.timedelta) -> DomainEvent:
        """A member-bound lock renewed by work on its branch; never revives a due lock (P4)."""
        self._require("renew", ClaimState.GRANTED)
        if self.lease_class is not LeaseClass.MEMBER or not self.live(now):
            raise TransitionNotAllowed("claim", self.state.value, "renew", _ALLOWED[self.state])
        self.lease_end = now + lock_time
        self.changed = True
        return self.event("claim.renewed", {"lease_end": self.lease_end})

    def carry(self, handoff_id: uuid.UUID, until: dt.datetime) -> None:
        self._require("carry", ClaimState.GRANTED)
        self.carried_by_handoff_id = handoff_id
        self.carried_until = until
        self.changed = True

    def successor_for(self, *, claim_id: uuid.UUID, holder: Holder, lease_class: LeaseClass, now: dt.datetime) -> Claim:
        """A new waiting claim for another holder with the same resource and mode (handoff accept or return)."""
        return replace(
            self,
            id=claim_id,
            holder=holder,
            lease_class=lease_class,
            state=ClaimState.WAITING,
            requested_at=now,
            fencing_token=None,
            queued_at=None,
            wait_until=None,
            granted_at=None,
            hold_until=None,
            lease_end=None,
            carried_by_handoff_id=None,
            carried_until=None,
            ended_at=None,
            ended_reason=None,
            predecessor_claim_id=self.id,
            successor_claim_id=None,
            version=1,
            session_lease_end=None,
            session_live=True,
            changed=True,
        )

    # -- facts -----------------------------------------------------------------------------------------------------
    def resource_key(self) -> str:
        """The text key of claims.md, with the first pattern for path claims."""
        from baton_protocol.ids import encode

        if self.kind is ResourceKind.PATH and self.source_id is not None:
            branch = self.branch_scope.pattern if self.branch_scope else "**"
            first = self.patterns[0].text if self.patterns else ""
            return f"path:{encode('src', self.source_id)}@{branch}:{first}"
        if self.kind is ResourceKind.DOC:
            return f"doc:{self.doc_uri}"
        if self.kind is ResourceKind.NAMED:
            return f"named:{self.named_key}"
        if self.kind is ResourceKind.ACTIVITY and self.activity_id is not None:
            return f"activity:{encode('act', self.activity_id)}"
        return f"item:{self.item_id}"

    def event(self, type_: str, payload: dict[str, Any], *, texts: tuple[TextField, ...] = ()) -> DomainEvent:
        return DomainEvent(type_, "claim", self.id, payload, texts)

    def summary(self, now: dt.datetime) -> dict[str, Any]:
        end = self.effective_end()
        return {
            "id": str(self.id),
            "state": self.state.value,
            "mode": self.mode.value,
            "granted_at": format_time(self.granted_at) if self.granted_at else None,
            "effective_end": format_time(end) if end else None,
            "seconds_remaining": self.seconds_remaining(now),
        }


def _pattern_contains(outer: ClaimPattern, inner: ClaimPattern) -> bool:
    """A sufficient test that ``outer`` covers everything ``inner`` covers: equal keys, or a literal ``outer`` prefix
    (with its closure) that is a segment prefix of ``inner``'s literal prefix."""
    if outer.pattern.pattern_key == inner.pattern.pattern_key:
        return True
    outer_key = outer.pattern.key
    if outer_key[-1] != "**" or any("*" in segment for segment in outer_key[:-1]):
        return False
    prefix = outer_key[:-1]
    return inner.pattern.key[: len(prefix)] == prefix


_ALLOWED: dict[ClaimState, list[str]] = {
    ClaimState.WAITING: ["grant", "queue", "deny", "withdraw", "expire"],
    ClaimState.GRANTED: ["release", "renew", "expire", "break", "transfer", "upgrade", "extend", "carry"],
    ClaimState.RELEASED: [],
    ClaimState.EXPIRED: [],
    ClaimState.TRANSFERRED: [],
    ClaimState.BROKEN: [],
    ClaimState.DENIED: [],
}
