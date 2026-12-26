"""Chain verification and checkpoints (contracts/events.md, "Checkpoints" and "Verification"; C-BE-26)."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import AsyncIterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from baton_protocol.canonical import checkpoint_digest, format_time
from baton_server.journal.domain.entries import ChainHead, recompute_hash
from baton_server.shared.kernel.events import ChainKind

CHECKPOINT_VERSION = 1
CHECKPOINT_EVERY_ENTRIES = 10_000


class CheckpointReason(StrEnum):
    HOURLY = "hourly"
    COUNT = "count"
    RETENTION = "retention"
    EXPORT = "export"
    IMPORT = "import"


@dataclass(frozen=True, slots=True)
class Checkpoint:
    org_id: uuid.UUID
    id: uuid.UUID
    chain_id: uuid.UUID
    chain_kind: ChainKind
    reason: CheckpointReason
    first_seq: int
    first_prev_hash: str
    last_seq: int
    last_hash: str
    issued_at: dt.datetime
    prev_checkpoint: str | None

    def body(self) -> dict[str, Any]:
        return {
            "v": CHECKPOINT_VERSION,
            "org": str(self.org_id),
            "chain": str(self.chain_id),
            "chain_kind": self.chain_kind.value,
            "first_seq": self.first_seq,
            "first_prev_hash": self.first_prev_hash,
            "last_seq": self.last_seq,
            "last_hash": self.last_hash,
            "issued_at": format_time(self.issued_at),
            "reason": self.reason.value,
            "prev_checkpoint": self.prev_checkpoint,
        }

    @property
    def digest(self) -> str:
        return checkpoint_digest(self.body())

    @property
    def sink_name(self) -> str:
        """``<chain>/<last_seq>-<digest>.json`` in the external sink."""
        return f"{self.chain_id}/{self.last_seq}-{self.digest}.json"


def checkpoint_from_body(body: Mapping[str, Any], *, checkpoint_id: uuid.UUID) -> Checkpoint:
    from baton_protocol.canonical import parse_time

    return Checkpoint(
        org_id=uuid.UUID(str(body["org"])),
        id=checkpoint_id,
        chain_id=uuid.UUID(str(body["chain"])),
        chain_kind=ChainKind(str(body["chain_kind"])),
        reason=CheckpointReason(str(body["reason"])),
        first_seq=int(body["first_seq"]),
        first_prev_hash=str(body["first_prev_hash"]),
        last_seq=int(body["last_seq"]),
        last_hash=str(body["last_hash"]),
        issued_at=parse_time(str(body["issued_at"])),
        prev_checkpoint=None if body["prev_checkpoint"] is None else str(body["prev_checkpoint"]),
    )


def checkpoint_due(*, head_seq: int, last_checkpoint_seq: int, changed_since_hour: bool) -> CheckpointReason | None:
    """Every 10,000 entries, and every hour for a chain that changed."""
    if head_seq - last_checkpoint_seq >= CHECKPOINT_EVERY_ENTRIES:
        return CheckpointReason.COUNT
    if changed_since_hour and head_seq > last_checkpoint_seq:
        return CheckpointReason.HOURLY
    return None


class Failure(StrEnum):
    ALTERED = "altered"
    MISSING = "missing"
    REORDERED = "reordered"
    HEAD_MISMATCH = "head_mismatch"
    CHECKPOINT_MISMATCH = "checkpoint_mismatch"
    CHECKPOINT_CHAIN_BROKEN = "checkpoint_chain_broken"
    SINK_UNREADABLE = "sink_unreadable"


@dataclass(frozen=True, slots=True)
class StoredEntryForVerification:
    seq: int
    content: Mapping[str, Any]
    prev_hash: str
    hash: str


@dataclass(frozen=True, slots=True)
class VerificationResult:
    verified: bool
    entries: int
    last_seq: int
    last_hash: str
    first_seq: int = 1
    anchored_by: uuid.UUID | None = None
    checkpoints_checked: int = 0
    failure: Failure | None = None
    at_seq: int | None = None
    at_checkpoint: uuid.UUID | None = None


def sink_unreadable(head: ChainHead) -> VerificationResult:
    """A sink that cannot be read fails the verification; it never falls back to the database copy."""
    return VerificationResult(
        False, 0, head.seq, head.hash, first_seq=head.first_retained_seq, failure=Failure.SINK_UNREADABLE
    )


async def verify_chain(
    head: ChainHead,
    entries: AsyncIterable[StoredEntryForVerification],
    external_checkpoints: Sequence[Checkpoint],
    *,
    through_seq: int | None = None,
) -> VerificationResult:
    """Walk ``first_retained_seq … head.seq``; then check every external checkpoint since the last retention one.

    ``external_checkpoints`` are read from the sink, not from the database copy (C-BE-26), in any order.
    ``through_seq`` below the head verifies the prefix up to it: the walk must reach that entry, and only the
    checkpoints at or below it are checked (their links included); the head itself is not compared.
    """
    end = head.seq if through_seq is None else min(through_seq, head.seq)
    first_seq = head.first_retained_seq
    expected_seq = first_seq
    prev = head.retained_prev_hash
    count = 0
    hashes_at: dict[int, str] = {}
    since = _since_last_retention(external_checkpoints)
    # A whole-chain walk checks every checkpoint, those past the head included (a cut tail); a prefix only its own.
    checked = list(since) if end == head.seq else [checkpoint for checkpoint in since if checkpoint.last_seq <= end]
    wanted = {checkpoint.last_seq for checkpoint in checked}
    last_seq, last_hash = first_seq - 1, head.retained_prev_hash

    def failed(failure: Failure, at_seq: int | None, at_checkpoint: uuid.UUID | None = None) -> VerificationResult:
        return VerificationResult(
            False,
            count,
            last_seq,
            last_hash,
            first_seq=first_seq,
            checkpoints_checked=len(checked),
            failure=failure,
            at_seq=at_seq,
            at_checkpoint=at_checkpoint,
        )

    async for entry in entries:
        if entry.seq > end:
            break
        if entry.seq < expected_seq:
            return failed(Failure.REORDERED, entry.seq)
        if entry.seq > expected_seq:
            return failed(Failure.MISSING, expected_seq)
        if entry.prev_hash != prev or entry.content.get("seq") != entry.seq:
            return failed(Failure.ALTERED, entry.seq)
        if recompute_hash(entry.content, entry.prev_hash) != entry.hash:
            return failed(Failure.ALTERED, entry.seq)
        if entry.seq in wanted:
            hashes_at[entry.seq] = entry.hash
        prev = entry.hash
        last_seq, last_hash = entry.seq, entry.hash
        expected_seq += 1
        count += 1
    if end < head.seq:
        if last_seq != end:
            return failed(Failure.MISSING, last_seq + 1)
    elif last_seq != head.seq or last_hash != head.hash:
        return failed(Failure.HEAD_MISMATCH, last_seq + 1)
    anchored_by: uuid.UUID | None = None
    previous_digest: str | None = None
    for index, checkpoint in enumerate(checked):
        if index > 0 and checkpoint.prev_checkpoint != previous_digest:
            return failed(Failure.CHECKPOINT_CHAIN_BROKEN, checkpoint.last_seq, checkpoint.id)
        if checkpoint.last_seq > head.seq:
            return failed(Failure.CHECKPOINT_MISMATCH, checkpoint.last_seq, checkpoint.id)
        if checkpoint.last_seq >= first_seq and hashes_at.get(checkpoint.last_seq) != checkpoint.last_hash:
            return failed(Failure.CHECKPOINT_MISMATCH, checkpoint.last_seq, checkpoint.id)
        if checkpoint.last_seq == first_seq - 1 and checkpoint.last_hash != head.retained_prev_hash:
            return failed(Failure.CHECKPOINT_MISMATCH, checkpoint.last_seq, checkpoint.id)
        previous_digest = checkpoint.digest
        anchored_by = checkpoint.id
    return VerificationResult(
        True, count, last_seq, last_hash, first_seq=first_seq, anchored_by=anchored_by, checkpoints_checked=len(checked)
    )


def _since_last_retention(checkpoints: Sequence[Checkpoint]) -> Sequence[Checkpoint]:
    ordered = sorted(checkpoints, key=lambda checkpoint: (checkpoint.last_seq, checkpoint.issued_at))
    start = 0
    for index, checkpoint in enumerate(ordered):
        if checkpoint.reason is CheckpointReason.RETENTION:
            start = index
    return ordered[start:]
