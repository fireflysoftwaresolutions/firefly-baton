"""An auditor's offline check of a journal export, written from contracts/events.md and nothing else.

The scenarios ask the server to verify its chain (``verifyJournal``) and also recompute every hash of the export
here, from the contract's rules: ``hash = SHA-256("baton-journal-v1\\n" || JCS(entry) || "\\n" || hex(prev_hash))``,
32 zero bytes before the first entry, ``seq`` from 1 with no gaps. Two independent implementations must agree, so a
server whose verifier and appender share a bug still fails (UC-14, step 3).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, TypeVar

GENESIS = bytes(32)
E = TypeVar("E", bound=Mapping[str, Any])
Failure = Literal["altered", "missing", "reordered"]


def canonical(entry: Mapping[str, Any]) -> bytes:
    """JCS over the journal's restricted domain (ASCII keys, integers, NFC strings) equals sorted compact JSON."""
    return json.dumps(entry, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def entry_hash(entry: Mapping[str, Any], prev_hash: bytes) -> bytes:
    return hashlib.sha256(b"baton-journal-v1\n" + canonical(entry) + b"\n" + prev_hash.hex().encode("ascii")).digest()


@dataclass(frozen=True)
class Verdict:
    verified: bool
    entries: int
    failure: Failure | None = None
    at_seq: int | None = None
    last_hash: str | None = None


def verify(lines: Sequence[Mapping[str, Any]]) -> Verdict:
    """Verify an export (``exportJournal``: a header line, then ``{"entry", "prev_hash", "hash"}`` lines)."""
    header = lines[0]
    if header.get("format") != "baton-journal-export":
        raise ValueError("the first line of an export is its header")
    rows = [line for line in lines[1:] if "entry" in line]
    expected_seq = int(header.get("from_seq") or 1)
    # A partial export starts at its first entry's link; a whole chain starts at the genesis value.
    previous = GENESIS
    if expected_seq > 1 and rows:
        previous = bytes.fromhex(str(rows[0]["prev_hash"]))
    last: str | None = None
    for row in rows:
        entry: Mapping[str, Any] = row["entry"]
        seq = int(entry["seq"])
        if seq != expected_seq:
            failure: Failure = "reordered" if seq < expected_seq else "missing"
            return Verdict(False, seq, failure, expected_seq, last)
        if bytes.fromhex(str(row["prev_hash"])) != previous:
            return Verdict(False, seq, "altered", seq, last)
        recomputed = entry_hash(entry, previous)
        if recomputed.hex() != str(row["hash"]):
            return Verdict(False, seq, "altered", seq, last)
        previous, last, expected_seq = recomputed, recomputed.hex(), seq + 1
    return Verdict(True, len(rows), last_hash=last)


@dataclass(frozen=True)
class ScenarioStart:
    """Where one scenario's part of the shared world's journal begins.

    The scenarios share one organization (the demo world), so an unfiltered read also returns what earlier scenarios
    recorded, and a scenario that takes "the first claim.granted" can take another scenario's entry. ``since`` is the
    server's clock at the scenario's start, to the second (its ``Date`` header); ``earlier`` holds the entries the
    server had already recorded within that second. A read asks the server for entries ``from`` ``since`` and keeps
    only those not in ``earlier``; an entry older than ``since`` fails the read, because it means the filter did not
    hold and the scenario would read another one's entry.
    """

    since: dt.datetime
    earlier: frozenset[str]

    def query(self) -> dict[str, str]:
        return {"from": self.since.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")}

    def own(self, entries: Sequence[E]) -> list[E]:
        older = [
            str(entry["id"]) for entry in entries if dt.datetime.fromisoformat(str(entry["recorded_at"])) < self.since
        ]
        if older:
            raise AssertionError(f"the journal answered entries from before this scenario started: {older}")
        return [entry for entry in entries if str(entry["id"]) not in self.earlier]
