"""Claims: resources, modes, holders, leases and the claim state machine (docs/architecture/claims.md, ADR 0005).

A claim is one holder's hold on one resource (1 to 100 patterns of one source, a document or one of its parts, a
dataset, a named resource, a work item or an activity) in one mode. It is a pyfly aggregate root: its state changes
only through its transitions, inside an open claim scope, and a terminal claim never changes again. Fencing tokens
are drawn by the caller (one global sequence) and passed in.

Every transition returns the journal entry draft of the fact it produced, carrying ``after``: the verified fields
of the claim after the change (claims.md "Verified fields", ADR 0035), so ``baton verify state`` can fold them.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Any
from urllib.parse import unquote, urlsplit

from pyfly.domain import AggregateRoot

from baton_protocol.canonical import format_time
from baton_protocol.ids import encode
from baton_protocol.paths import SEGMENT_WILDCARD, Pattern, documents_overlap, keys_overlap
from baton_protocol.paths.text import fold, nfc
from baton_server.coordination.domain.resources import (
    DatasetRef,
    Overlap,
    PartScheme,
    PartSelector,
    datasets_overlap,
    parts_overlap,
)
from baton_server.shared.kernel.errors import TransitionNotAllowed
from baton_server.shared.kernel.events import EntryDraft, TextField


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


class LockCause(StrEnum):
    """What renewed a work item lock (``claim.renewed.lock_cause``, D149 as changed): a live session of the holder
    running an activity in the item, running a step of the item's run, holding a claim linked to the item, or, for
    code only, working on the linked branch; or an action of the holder on the item, or a save ``baton watch``
    recorded in a source part linked to it."""

    ACTIVITY = "activity"
    STEP = "step"
    CLAIM = "claim"
    BRANCH = "branch"
    ACTION = "action"
    WATCH = "watch"


class LeaseClass(StrEnum):
    """``session``: follows its session's lease; ``member``: a work item lock with its own lease; ``parked``: held
    by the receiver of an accepted handoff with no session until adopted or lapsed (ADR 0029); ``connector``: a
    non-file claim of a connector session with its own lease, renewed by the session's calls (ADR 0040)."""

    SESSION = "session"
    MEMBER = "member"
    PARKED = "parked"
    CONNECTOR = "connector"


class ResourceKind(StrEnum):
    PATH = "path"
    DOC = "doc"
    DOC_PART = "doc_part"
    DATASET = "dataset"
    NAMED = "named"
    ITEM = "item"
    ACTIVITY = "activity"


class ClaimEnforcement(StrEnum):
    """``advisory`` for documents, parts, datasets and folder paths (D90): granted and fenced like files, but no hook
    can stop an edit made outside baton, so enforce mode never turns their warnings into denials."""

    ENFORCED = "enforced"
    ADVISORY = "advisory"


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
    """A session (with its member and lane) for session-bound and connector claims, the member for a work item lock
    or a parked claim (no session)."""

    session_id: uuid.UUID | None
    member_id: uuid.UUID | None
    service_account_id: uuid.UUID | None = None
    lane_id: uuid.UUID | None = None


@dataclass(eq=False)
class Claim(AggregateRoot[uuid.UUID]):
    """The claim aggregate. Its fields are the claim row's, so pyfly's ``Mapper`` builds it from the entity model;
    ``session_lease_end``, ``session_live``, ``session_state`` and ``carried_until`` are loaded with it from the
    holder's session and the carrying handoff. ``stored`` is false until the claim's row is inserted."""

    org_id: uuid.UUID
    id: uuid.UUID  # pyright: ignore[reportIncompatibleVariableOverride] - the entity's id, always set for a claim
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
    doc_display_uri: str | None = None
    """A document claim's address with its path's case as the person sent it, when its library compares documents
    under a casefolded key (``doc_uri``) that differs from it; None otherwise. People read it; nothing compares it."""
    part_scheme: str | None = None
    part_value: str | None = None
    part_label: str | None = None
    dataset_namespace: str | None = None
    dataset_name: str | None = None
    partition: tuple[tuple[str, str], ...] = ()
    named_key: str | None = None
    item_id: uuid.UUID | None = None
    activity_id: uuid.UUID | None = None
    reason: TextField | None = None
    auto: bool = False
    created_via: str = "api"
    enforcement: ClaimEnforcement = ClaimEnforcement.ENFORCED
    fencing_token: int | None = None
    queued_at: dt.datetime | None = None
    wait_until: dt.datetime | None = None
    granted_at: dt.datetime | None = None
    hold_until: dt.datetime | None = None
    lease_end: dt.datetime | None = None
    last_renewed_at: dt.datetime | None = None
    """A member lock's latest renewal: the time its lease end counted from; None until the first renewal."""
    linked_branch: str | None = None
    carried_by_handoff_id: uuid.UUID | None = None
    parked_from_handoff_id: uuid.UUID | None = None
    ended_at: dt.datetime | None = None
    ended_reason: str | None = None
    predecessor_claim_id: uuid.UUID | None = None
    successor_claim_id: uuid.UUID | None = None
    version: int = 1
    # Loaded with the claim, not stored on it: the holder session's lease end and state, a carrying handoff's expiry.
    session_lease_end: dt.datetime | None = None
    session_live: bool = True
    session_state: str | None = None
    carried_until: dt.datetime | None = None
    library_key: str | None = field(default=None, compare=False)
    """A document claim's URI key in its library, read for a document named by its provider id, so it compares with
    the paths of a folder that syncs the library (D75); not stored."""
    changed: bool = field(default=False, compare=False)
    stored: bool = field(default=True, compare=False)

    # -- the resource ----------------------------------------------------------------------------------------------
    @property
    def is_git_path(self) -> bool:
        """A path claim in a git source; every other claim is a non-file claim (D93, ADR 0040)."""
        return self.kind is ResourceKind.PATH and self.enforcement is ClaimEnforcement.ENFORCED

    @property
    def synced_library(self) -> str | None:
        """A path claim in a folder that syncs a library: the library's key (stored in ``doc_uri``), under which its
        patterns stand for document URIs (D75); None for any other claim."""
        return self.doc_uri if self.kind is ResourceKind.PATH else None

    @property
    def part(self) -> PartSelector | None:
        if self.part_scheme is None or self.part_value is None:
            return None
        return PartSelector(PartScheme(self.part_scheme), self.part_value, self.part_label)

    @property
    def dataset(self) -> DatasetRef | None:
        if self.dataset_namespace is None or self.dataset_name is None:
            return None
        return DatasetRef(self.dataset_namespace, self.dataset_name, self.partition)

    # -- leases ----------------------------------------------------------------------------------------------------
    def effective_end(self) -> dt.datetime | None:
        """claims.md "Leases and effective expiry"."""
        if self.carried_by_handoff_id is not None:
            return self.carried_until
        if self.lease_class in (LeaseClass.MEMBER, LeaseClass.PARKED):
            return self.lease_end
        own = self.lease_end if self.lease_class is LeaseClass.CONNECTOR else self.session_lease_end
        if own is None:
            return self.hold_until
        if self.hold_until is None:
            return own
        return min(own, self.hold_until)

    def live(self, now: dt.datetime) -> bool:
        end = self.effective_end()
        return self.state is ClaimState.GRANTED and end is not None and end > now

    def due_reason(self, now: dt.datetime) -> str | None:
        """Why a granted or waiting claim is due at ``now`` (P7), or None."""
        if self.state is ClaimState.GRANTED:
            if self.live(now):
                return None
            if self.carried_by_handoff_id is not None or self.lease_class is LeaseClass.PARKED:
                return "handoff_window"
            if self.lease_class is LeaseClass.MEMBER:
                return "lease"
            own = self.lease_end if self.lease_class is LeaseClass.CONNECTOR else self.session_lease_end
            if self.hold_until is not None and self.hold_until <= now and (own is None or self.hold_until <= own):
                return "max_hold"
            return "lease"
        if self.state is ClaimState.WAITING:
            if self.wait_until is not None and self.wait_until <= now:
                return "wait_time"
            # A stale connector session keeps its requests until it ends (R7.3, R38.7).
            kept = self.lease_class is LeaseClass.CONNECTOR and self.session_state == "stale"
            if not self.session_live and not kept:
                return "session_stale"
        return None

    def seconds_remaining(self, now: dt.datetime) -> int:
        end = self.effective_end()
        return max(0, int((end - now).total_seconds())) if end is not None else 0

    # -- relations -------------------------------------------------------------------------------------------------
    def same_holder(self, holder: Holder) -> bool:
        """Claims of the same session never conflict (lanes included); a member-bound lock covers every session of
        its member; claims of another session of the same member do conflict (R5.2); a parked claim is held by no
        session, so it conflicts with every session, its receiver's included (ADR 0029). A lock a service account took
        with its own token, which names no member, covers every session of that service account."""
        if self.lease_class is LeaseClass.PARKED:
            return False
        if self.lease_class is LeaseClass.MEMBER:
            if self.holder.member_id is None:
                account = self.holder.service_account_id
                return account is not None and holder.member_id is None and holder.service_account_id == account
            return holder.member_id == self.holder.member_id
        return holder.session_id is not None and holder.session_id == self.holder.session_id

    def overlap_with(self, other: Claim) -> Overlap:
        """Whether some resource is covered by both claims of one scope: certainly, possibly (parts named by different
        schemes, listed but never a conflict) or not at all."""
        across = library_overlap(self, other)
        if across is not None:
            return across
        if self.kind in (ResourceKind.DOC, ResourceKind.DOC_PART) and other.kind in (
            ResourceKind.DOC,
            ResourceKind.DOC_PART,
        ):
            if self.doc_uri is None or other.doc_uri is None:
                return Overlap.NONE
            if self.doc_uri != other.doc_uri:
                # A folder or a document overlaps what lies under it; parts only compare within one document.
                if self.part is None and other.part is None and documents_overlap(self.doc_uri, other.doc_uri):
                    return Overlap.CERTAIN
                if self.part is None and self.doc_uri.endswith("/") and other.doc_uri.startswith(self.doc_uri):
                    return Overlap.CERTAIN
                if other.part is None and other.doc_uri.endswith("/") and self.doc_uri.startswith(other.doc_uri):
                    return Overlap.CERTAIN
                return Overlap.NONE
            return parts_overlap(self.part, other.part)
        if self.kind is not other.kind:
            return Overlap.NONE
        if self.kind is ResourceKind.PATH:
            if self.source_id != other.source_id:
                return Overlap.NONE
            if (
                self.branch_scope is not None
                and other.branch_scope is not None
                and not keys_overlap(self.branch_scope.key, other.branch_scope.key)
            ):
                return Overlap.NONE
            found = any(patterns_overlap(a, b) for a in self.patterns for b in other.patterns)
            return Overlap.CERTAIN if found else Overlap.NONE
        if self.kind is ResourceKind.DATASET:
            mine, theirs = self.dataset, other.dataset
            found = mine is not None and theirs is not None and datasets_overlap(mine, theirs)
            return Overlap.CERTAIN if found else Overlap.NONE
        return Overlap.CERTAIN if self.resource_value() == other.resource_value() else Overlap.NONE

    def overlap_key(self) -> tuple[object, ...]:
        """Everything :meth:`overlap_with` reads of this claim: two claims with equal keys overlap the same claims, so a
        queue of identical waiters is tested once. Holder, mode, state and times are not in it."""
        return (
            self.kind,
            self.source_id,
            self.branch_scope,
            self.patterns,
            self.doc_uri,
            self.library_key,
            self.part_scheme,
            self.part_value,
            self.part_label,
            self.dataset_namespace,
            self.dataset_name,
            self.partition,
            self.named_key,
            self.item_id,
            self.activity_id,
        )

    def overlaps(self, other: Claim) -> bool:
        """Two claims of one scope certainly overlap (some resource is covered by both)."""
        return self.overlap_with(other) is Overlap.CERTAIN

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
        if self.kind is ResourceKind.DOC_PART:
            part = self.part
            return f"{self.doc_uri}#{part.scheme.value}:{part.value}" if part is not None else self.doc_uri or ""
        if self.kind is ResourceKind.DATASET:
            dataset = self.dataset
            return dataset.key() if dataset is not None else ""
        return "\n".join(pattern.pattern.pattern_key for pattern in self.patterns)

    def same_resource(self, other: Claim) -> bool:
        """Identical keys, mode-independent: the same patterns (as keys), branch scope, document, part, dataset,
        name or item."""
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
        connector_lease: dt.timedelta | None = None,
        hold_until: dt.datetime | None = None,
    ) -> EntryDraft:
        """Grant a waiting claim with a new token. ``hold_until`` overrides the maximum hold counted from now (an
        adopted claim keeps the end set at the acceptance, D68)."""
        self._require("grant", ClaimState.WAITING)
        self.state = ClaimState.GRANTED
        self.fencing_token = token
        self.granted_at = now
        self.wait_until = None
        if self.lease_class is LeaseClass.MEMBER:
            self.lease_end = now + (lock_time or dt.timedelta(hours=8))
        else:
            if hold_until is not None:
                self.hold_until = hold_until
            else:
                self.hold_until = now + max_hold if max_hold is not None else None
            if self.lease_class is LeaseClass.CONNECTOR:
                self.lease_end = now + (connector_lease or dt.timedelta(minutes=60))
        self.changed = True
        payload: dict[str, Any] = {
            "resource_key": self.resource_key(),
            "kind": self.kind.value,
            "patterns": [pattern.text for pattern in self.patterns],
            "branch_scope": self.branch_scope.pattern if self.branch_scope else "**",
            "mode": self.mode.value,
            "fencing_token": token,
            "lease_class": self.lease_class.value,
            "enforcement": self.enforcement.value,
            "hold_until": self.hold_until,
            "lease_end": self.lease_end,
            "via": via,
            "auto": self.auto,
            "listed": list(listed),
        }
        if self.part is not None:
            payload["part"] = {"scheme": self.part.scheme.value, "value": self.part.value}
        if self.dataset is not None:
            payload["dataset"] = {
                "namespace": self.dataset.namespace,
                "name": self.dataset.name,
                "partition": [list(pair) for pair in self.dataset.partition],
            }
        return self.event(
            "claim.granted", payload, texts=(self.reason,) if self.reason is not None and via == "request" else ()
        )

    def park(self, *, token: int, now: dt.datetime, lease_end: dt.datetime, handoff_id: uuid.UUID) -> EntryDraft:
        """Grant a carried claim's successor to the receiver member with no session (claims.md P10, ADR 0029)."""
        self._require("park", ClaimState.WAITING)
        if self.lease_class is not LeaseClass.PARKED or self.holder.session_id is not None:
            raise TransitionNotAllowed("claim", self.state.value, "park", _ALLOWED[self.state])
        self.state = ClaimState.GRANTED
        self.fencing_token = token
        self.granted_at = now
        self.hold_until = None
        self.lease_end = lease_end
        self.parked_from_handoff_id = handoff_id
        self.changed = True
        return self.event(
            "claim.parked",
            {
                "resource_key": self.resource_key(),
                "kind": self.kind.value,
                "patterns": [pattern.text for pattern in self.patterns],
                "branch_scope": self.branch_scope.pattern if self.branch_scope else "**",
                "mode": self.mode.value,
                "fencing_token": token,
                "for_member": self.holder.member_id,
                "handoff": handoff_id,
                "lease_end": lease_end,
            },
        )

    def queue(
        self, *, now: dt.datetime, wait_until: dt.datetime, position: int, blocked_by: list[uuid.UUID]
    ) -> EntryDraft:
        self._require("queue", ClaimState.WAITING)
        self.queued_at = now
        self.wait_until = wait_until
        self.changed = True
        return self.event(
            "claim.queued",
            {"position": position, "blocked_by": blocked_by, "wait_until": wait_until},
            texts=(self.reason,) if self.reason is not None else (),
        )

    def deny(self, *, now: dt.datetime, reason: str, conflicts: list[uuid.UUID]) -> EntryDraft:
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

    def release(
        self,
        *,
        now: dt.datetime,
        reason: str = "released",
        device: uuid.UUID | None = None,
        token: uuid.UUID | None = None,
        handoff: uuid.UUID | None = None,
    ) -> EntryDraft:
        """``device``: the revoked device whose session held it (``device_lost``); ``token``: the one revoked token
        that session used (``token_revoked``); ``handoff``: the pending handoff that carried it (events.md
        ``claim.released``, D323)."""
        self._require("release", ClaimState.GRANTED)
        self.end(now=now, state=ClaimState.RELEASED, reason=reason)
        payload: dict[str, Any] = {"reason": reason}
        if device is not None:
            payload["device"] = device
        if token is not None:
            payload["token"] = token
        if handoff is not None:
            payload["handoff"] = handoff
        return self.event("claim.released", payload)

    def withdraw(self, *, now: dt.datetime, reason: str = "withdrawn") -> EntryDraft:
        self._require("withdraw", ClaimState.WAITING)
        self.end(now=now, state=ClaimState.RELEASED, reason=reason)
        return self.event("claim.withdrawn", {})

    def expire(self, *, now: dt.datetime, reason: str) -> EntryDraft:
        self._require("expire", ClaimState.GRANTED, ClaimState.WAITING)
        self.end(now=now, state=ClaimState.EXPIRED, reason=reason)
        return self.event("claim.expired", {"reason": reason})

    def break_(self, *, now: dt.datetime, by: uuid.UUID, holder_was_active: bool, reason: TextField) -> EntryDraft:
        self._require("break", ClaimState.GRANTED)
        self.end(now=now, state=ClaimState.BROKEN, reason="broken")
        return self.event("claim.broken", {"by": by, "holder_was_active": holder_was_active}, texts=(reason,))

    def transfer(
        self,
        *,
        now: dt.datetime,
        to_claim: uuid.UUID,
        handoff: uuid.UUID | None,
        ended_reason: str = "transferred",
        why: str | None = None,
    ) -> EntryDraft:
        """End the claim ``transferred`` to its successor; ``why`` is the journal's reason (``adopted``,
        ``member_removed``; none reads as accepted)."""
        self._require("transfer", ClaimState.GRANTED)
        self.successor_claim_id = to_claim
        self.end(now=now, state=ClaimState.TRANSFERRED, reason=ended_reason)
        payload: dict[str, Any] = {"to_claim": to_claim, "handoff": handoff}
        if why is not None:
            payload["reason"] = why
        return self.event("claim.transferred", payload)

    def upgrade(self, *, token: int) -> EntryDraft:
        self._require("upgrade", ClaimState.GRANTED)
        if self.mode is not Mode.SHARED:
            raise TransitionNotAllowed("claim", self.state.value, "upgrade", _ALLOWED[self.state])
        self.mode = Mode.EXCLUSIVE
        self.fencing_token = token
        self.changed = True
        return self.event("claim.upgraded", {"from": "shared", "to": "exclusive", "fencing_token": token})

    def extend(self, *, pattern: ClaimPattern, moved_from: str) -> EntryDraft:
        self._require("extend", ClaimState.GRANTED)
        self.patterns = (*self.patterns, pattern)
        self.changed = True
        return self.event("claim.extended", {"added_pattern": pattern.text, "from": moved_from})

    def renew_lock(self, *, now: dt.datetime, lock_time: dt.timedelta, cause: LockCause | None = None) -> EntryDraft:
        """A member-bound lock renewed by work on the item or an action of its holder, ``claim.renewed`` naming the
        cause (``lock_cause``); an explicit renewal of the claim names none. Never revives a due lock (P4)."""
        self._require("renew", ClaimState.GRANTED)
        if self.lease_class is not LeaseClass.MEMBER or not self.live(now):
            raise TransitionNotAllowed("claim", self.state.value, "renew", _ALLOWED[self.state])
        self.lease_end = now + lock_time
        self.last_renewed_at = now
        self.changed = True
        payload: dict[str, Any] = {"lease_end": self.lease_end, "via": "lock_work"}
        if cause is not None:
            payload["lock_cause"] = cause.value
        return self.event("claim.renewed", payload)

    def renew_connector(self, *, now: dt.datetime, lease: dt.timedelta) -> EntryDraft | None:
        """A call of the holding connector session renews the claim when less than half its lease is left, to
        ``GREATEST(lease_end, now + lease)``, never past the maximum hold and never reviving it (ADR 0040)."""
        if self.lease_class is not LeaseClass.CONNECTOR or not self.live(now) or self.lease_end is None:
            return None
        if self.lease_end - now >= lease / 2:
            return None
        self.lease_end = max(self.lease_end, now + lease)
        self.changed = True
        return self.event("claim.renewed", {"lease_end": self.effective_end(), "via": "connector_call"})

    def carry(self, handoff_id: uuid.UUID, until: dt.datetime) -> EntryDraft:
        """A pending handoff carries the claim: its lease follows the handoff's expiry ``until`` (R35.5), and the
        entry journals its ``after``, since ``carried_by`` and the version move (D420)."""
        self._require("carry", ClaimState.GRANTED)
        self.carried_by_handoff_id = handoff_id
        self.carried_until = until
        self.changed = True
        return self.event("claim.carried", {"handoff": handoff_id, "until": until})

    def successor_for(self, *, claim_id: uuid.UUID, holder: Holder, lease_class: LeaseClass, now: dt.datetime) -> Claim:
        """A new waiting claim for another holder with the same resource, mode and reason (handoff accept, return,
        parking and adoption); ``grant`` or ``park`` gives it its token."""
        return replace(
            self,
            id=claim_id,
            holder=holder,
            lease_class=lease_class,
            state=ClaimState.WAITING,
            requested_at=now,
            created_via="handoff",
            fencing_token=None,
            queued_at=None,
            wait_until=None,
            granted_at=None,
            hold_until=None,
            lease_end=None,
            carried_by_handoff_id=None,
            parked_from_handoff_id=None,
            carried_until=None,
            ended_at=None,
            ended_reason=None,
            predecessor_claim_id=self.id,
            successor_claim_id=None,
            version=1,
            session_lease_end=None,
            session_live=True,
            session_state=None,
            changed=True,
            stored=False,
        )

    # -- facts -----------------------------------------------------------------------------------------------------
    def resource_text(self) -> str:
        """The resource as people read it (D380): the first pattern of a path claim; a document by its name (a URL's
        last segment, decoded) with its part, ``report.md §Findings``; a dataset by its name with its partition,
        ``sales/2026-q4 (region=eu)``; a named resource by its name; else its key (an item or an activity, whose
        readable names other contexts hold). Whoever places it in a text cleans it there."""
        if self.kind is ResourceKind.PATH and self.patterns:
            return self.patterns[0].text
        if self.kind in (ResourceKind.DOC, ResourceKind.DOC_PART) and self.doc_uri:
            document = _document_name(self.doc_display_uri or self.doc_uri)
            part = self.part if self.kind is ResourceKind.DOC_PART else None
            return f"{document} §{_part_name(part)}" if part is not None else document
        dataset = self.dataset if self.kind is ResourceKind.DATASET else None
        if dataset is not None:
            pairs = ", ".join(f"{key}={value}" for key, value in dataset.partition)
            return f"{dataset.name} ({pairs})" if pairs else dataset.name
        if self.kind is ResourceKind.NAMED and self.named_key:
            return self.named_key
        return self.resource_key()

    def resource_key(self) -> str:
        """The text key of claims.md, with the first pattern for path claims."""
        if self.kind is ResourceKind.PATH and self.source_id is not None:
            branch = self.branch_scope.pattern if self.branch_scope else "**"
            first = self.patterns[0].text if self.patterns else ""
            return f"path:{encode('src', self.source_id)}@{branch}:{first}"
        if self.kind in (ResourceKind.DOC, ResourceKind.DOC_PART):
            part = self.part
            return f"doc:{self.doc_uri}" + (f"#{part.scheme.value}:{part.value}" if part is not None else "")
        if self.kind is ResourceKind.DATASET:
            dataset = self.dataset
            return dataset.key() if dataset is not None else "dataset:"
        if self.kind is ResourceKind.NAMED:
            return f"named:{self.named_key}"
        if self.kind is ResourceKind.ACTIVITY and self.activity_id is not None:
            return f"activity:{encode('act', self.activity_id)}"
        return f"item:{self.item_id}"

    def verified(self, *, version: int) -> dict[str, Any]:
        """The claim's verified fields (claims.md "Verified fields") at ``version``."""
        return {
            "state": self.state.value,
            "mode": self.mode.value,
            "lease_class": self.lease_class.value,
            "holder_session": self.holder.session_id,
            "holder_member": self.holder.member_id,
            "fencing_token": self.fencing_token,
            "resource_key": self.resource_key(),
            "carried_by": self.carried_by_handoff_id,
            "parked_from_handoff": self.parked_from_handoff_id,
            "ended_reason": self.ended_reason,
            "successor": self.successor_claim_id,
            "version": version,
        }

    def event(
        self, type_: str, payload: dict[str, Any], *, texts: tuple[TextField, ...] = (), writes: bool = True
    ) -> EntryDraft:
        """The entry draft of a fact about this claim, with ``after``: the version the row has once the change is
        written (1 for a claim not stored yet; the current one for a fact that writes nothing)."""
        version = (self.version + 1 if self.stored else self.version) if writes else self.version
        return EntryDraft(type_, "claim", self.id, {**payload, "after": self.verified(version=version)}, texts)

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
    ClaimState.WAITING: ["grant", "park", "queue", "deny", "withdraw", "expire"],
    ClaimState.GRANTED: ["release", "renew", "expire", "break", "transfer", "upgrade", "extend", "carry"],
    ClaimState.RELEASED: [],
    ClaimState.EXPIRED: [],
    ClaimState.TRANSFERRED: [],
    ClaimState.BROKEN: [],
    ClaimState.DENIED: [],
}


def _library_path(key: str) -> tuple[str, ...] | None:
    """A document key as the segments a synced folder's paths compare with: its authority, then each path segment
    decoded and folded (case is folded on both sides, which never misses an overlap, ADR 0006); None for a provider
    id, which has no path."""
    parts = urlsplit(key)
    if not parts.scheme or not parts.netloc:
        return None
    segments = tuple(fold(nfc(unquote(segment))) for segment in parts.path.split("/") if segment)
    return (f"{parts.scheme.lower()}://{parts.netloc.lower()}", *segments)


def _synced_keys(claim: Claim) -> list[tuple[str, ...]] | None:
    """A synced folder's path claim as keys in its library: the library's segments, then each pattern's key."""
    library = claim.synced_library
    base = _library_path(library) if library is not None else None
    if base is None:
        return None
    return [(*base, *(fold(segment) for segment in pattern.pattern.key)) for pattern in claim.patterns]


def _document_key(claim: Claim) -> tuple[str, ...] | None:
    """A document or part claim's segments in its library, a folder document covering what lies under it."""
    key = claim.library_key or claim.doc_uri
    path = _library_path(key) if key is not None else None
    if path is None:
        return None
    return (*path, SEGMENT_WILDCARD) if key is not None and key.endswith("/") else path


def library_overlap(a: Claim, b: Claim) -> Overlap | None:
    """D75: a synced folder's path claim against a document or part claim of its library, or against a path claim
    of another folder syncing the same library, compared in the library's key space; None when neither claim is a
    synced path claim and the usual rules decide."""
    for path, other in ((a, b), (b, a)):
        keys = _synced_keys(path)
        if keys is None:
            continue
        if other.kind in (ResourceKind.DOC, ResourceKind.DOC_PART):
            document = _document_key(other)
            if document is None:
                return Overlap.NONE
            found = any(keys_overlap(key, document) for key in keys)
            return Overlap.CERTAIN if found else Overlap.NONE
        if other.kind is ResourceKind.PATH and other.source_id != path.source_id:
            theirs = _synced_keys(other)
            if theirs is None:
                return Overlap.NONE
            found = any(keys_overlap(mine, their) for mine in keys for their in theirs)
            return Overlap.CERTAIN if found else Overlap.NONE
        return None
    return None


def _document_name(uri: str) -> str:
    """A document as people name it: a URL by its last path segment, decoded (a folder keeps its slash), else the
    document as the claim gives it."""
    if "://" not in uri:
        return uri
    address = urlsplit(uri)
    segments = [segment for segment in address.path.split("/") if segment]
    if not segments:
        return address.netloc or uri
    return unquote(segments[-1]) + ("/" if address.path.endswith("/") else "")


def _part_name(part: PartSelector) -> str:
    """A part by its label, else its canonical value without the scheme's field name (``path=``, ``id=``, a heading
    path with its escaped slashes read back)."""
    if part.label:
        return part.label
    field_name, equals, value = part.value.partition("=")
    if not equals or not field_name.isalpha():
        return part.value
    return value.replace("%2F", "/") if field_name == "path" else value
