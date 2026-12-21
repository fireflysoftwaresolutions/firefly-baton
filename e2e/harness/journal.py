"""An auditor's offline check of a journal export, written from contracts/events.md and nothing else.

The scenarios ask the server to verify its chain (``verifyJournal``) and also recompute every hash of the export
here, from the contract's rules: ``hash = SHA-256("baton-journal-v1\\n" || JCS(entry) || "\\n" || hex(prev_hash))``,
32 zero bytes before the first entry, ``seq`` from 1 with no gaps. Two independent implementations must agree, so a
server whose verifier and appender share a bug still fails (UC-14, step 3).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

GENESIS = bytes(32)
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
