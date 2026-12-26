"""The server's check of devkit's audit chain, from the records an import sends (C-MG-01, AB-65, D339).

The importer verified each machine's month with devkit's algorithm and sends the records before the first break,
each with what links it: ``seal`` (``prev == sha256(after + tail)``, or ``after`` when nothing lies between),
``held`` (``prev`` equals the link a held day's record names; a ``seal`` marked ``after_held`` names the head a held
day's record names, which no import sends) or ``unchecked`` (devkit cannot check that link either, and the sealed
tail it sends shows why). The server trusts none of those claims; it checks what it can and says what it could not:

- **The hash** is always computed again. A record that does not match it is refused, unless the record carries
  devkit's own ``cleaned`` mark (publishing cleaned it, and its hash covers its machine's copy): then it is kept with
  ``hash_checked`` false, never as verified.
- **The link** is checked only when it ties the record to something baton holds: a ``seal`` whose ``after`` is the
  hash of its chain's record before it (the one this import sent, or the organization's head the import's chain
  starts from, C-MG-04), or the first record of a chain the organization does not hold, sealed to the empty head. A
  ``held`` link, a ``seal`` after a held day, and a ``seal`` with no record before it check only the arithmetic, and
  keep ``link_checked`` false (D349). An ``unchecked`` link is accepted only when its
  tail shows the reason: a cleaned v1 stand-in line, or lines after a held day (``after_held``, in a day file); a
  tail that hides a v2 record, or shows no reason, refuses its batch.
- **Order**: each chain's records arrive in position order, from the head the organization already holds (the
  service starts each chain's head from the records earlier imports applied, C-MG-04). A record at or behind its
  chain's head is accepted, and counted unchanged, only when the organization already applied its source id
  ``audit:<hash>``; its hash covers its ``prev``, so that is the record the chain holds there (D350). Any other
  record behind the head, such as another record at a position the organization holds, refuses its batch.

A record that fails refuses its batch (``import-chain-broken``): a modified importer gets nothing in unverified
without saying so.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
from collections.abc import Collection, Mapping, MutableMapping
from dataclasses import dataclass
from typing import Any

from baton_protocol.problems import ProblemType
from baton_server.shared.kernel.errors import Conflict

# The day file a record after a held day lies in: ``audit/<user>@<machine>/YYYY-MM/YYYY-MM-DD.jsonl``.
DAY_FILE = re.compile(r"audit/[^/]{1,200}/[0-9]{4}-[0-9]{2}/[0-9]{4}-[0-9]{2}-[0-9]{2}\.jsonl")


def canonical(record: Mapping[str, Any]) -> bytes:
    body = {key: value for key, value in record.items() if key != "hash"}
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8", "surrogatepass")


def digest(record: Mapping[str, Any]) -> str:
    return hashlib.sha256(canonical(record)).hexdigest()


def seal(last_hash: str, tail: bytes) -> str:
    return hashlib.sha256(last_hash.encode() + tail).hexdigest() if tail else last_hash


@dataclass(frozen=True, slots=True)
class Verified:
    chain: str
    position: int
    hash: str
    prev: str
    hash_checked: bool
    link_checked: bool = True
    behind: bool = False  # at or behind its chain's head, and already applied: nothing to import

    @property
    def verified(self) -> bool:
        return self.hash_checked and self.link_checked


def _broken(source_id: str, chain: str, position: int, why: str) -> Conflict:
    return Conflict(
        ProblemType.IMPORT_CHAIN_BROKEN,
        f"An audit record does not verify: {why}.",
        extensions={"source_id": source_id, "chain": chain, "position": position},
    )


def _tail(link: Mapping[str, Any], fail: Any) -> bytes:
    try:
        return base64.b64decode(str(link.get("tail_b64") or ""), validate=True)
    except (binascii.Error, ValueError) as error:
        raise fail("the lines sealed into its link are not base64") from error


def _lines(tail: bytes) -> list[Any]:
    values: list[Any] = []
    for raw in tail.splitlines():
        try:
            values.append(json.loads(raw) if raw.strip() else None)
        except (ValueError, RecursionError):
            values.append(None)
    return values


def _stand_in(value: Any) -> bool:
    """A line devkit published in place of a v1 line or of a line no reader can read: its link cannot be sealed."""
    return (
        isinstance(value, dict)
        and value.get("v") == 1
        and value.get("cleaned") is True
        and str(value.get("id") or "").startswith("V1")
    )


def _unchecked_reason(link: Mapping[str, Any], source_file: str, fail: Any) -> None:
    """Refuse an ``unchecked`` link unless its own tail shows why devkit could not check it."""
    tail = _tail(link, fail)
    if not tail:
        raise fail("its link is unchecked and carries no sealed lines that show why")
    values = _lines(tail)
    if any(isinstance(value, dict) and value.get("v") == 2 for value in values):
        raise fail("the lines sealed into its unchecked link hold an audit record")
    if any(_stand_in(value) for value in values):
        return
    if link.get("after_held") is True and DAY_FILE.fullmatch(source_file):
        return
    raise fail("its link is unchecked and its sealed lines do not show why")


def verify(
    source_id: str,
    payload: Mapping[str, Any],
    heads: MutableMapping[str, list[Any]],
    *,
    source_file: str = "",
    applied: Collection[str] = (),
) -> Verified:
    """Check one ``audit_record`` payload; ``heads`` (chain -> [position, hash]) carries each chain's last checked
    record, from the organization's head of the chain, across the import's batches and is updated. ``applied``
    holds the audit source ids the organization already applied, which a record behind its chain's head must be one
    of."""
    record = payload.get("record")
    link = payload.get("link")
    chain = payload.get("chain")
    position = payload.get("position")
    if not isinstance(record, Mapping) or not isinstance(link, Mapping) or not isinstance(chain, str):
        raise _broken(source_id, str(chain), 0, "the record, its chain or its link is missing")
    if not isinstance(position, int) or isinstance(position, bool) or position < 1:
        raise _broken(source_id, chain, 0, "its position is not a positive number")
    record = dict(record)
    stated = record.get("hash")
    if record.get("v") != 2 or not isinstance(stated, str) or source_id != f"audit:{stated}":
        raise _broken(source_id, chain, position, "it is not a devkit v2 record under its own hash")

    def fail(why: str) -> Conflict:
        return _broken(source_id, chain, position, why)

    hash_checked = digest(record) == stated
    if not hash_checked and record.get("cleaned") is not True:
        raise fail("it does not match its hash")
    before = heads.get(chain)
    prev = str(record.get("prev") or "")
    if before is not None and position <= before[0]:
        if source_id in applied:
            return Verified(chain, position, stated, prev, hash_checked, link_checked=True, behind=True)
        raise fail("its chain already holds another record at its position, or its records arrived out of order")
    if before is not None and position > before[0] + 1:
        raise fail("a record before it in its chain is missing")
    kind = link.get("kind")
    if kind == "seal":
        after = link.get("after")
        if not isinstance(after, str):
            raise fail("its link names no record before it")
        if prev != seal(after, _tail(link, fail)):
            raise fail("it does not link to the record before it")
        resumes = link.get("after_held") is True  # after a held day: ``after`` is the head its record names
        sent = before[1] if before is not None and before[0] == position - 1 else None  # the record before it
        if sent is not None and sent != after and not resumes:
            raise fail("the record before it is not the one its chain holds")
        starts = before is None and position == 1 and after == ""
        link_checked = not resumes and (starts or sent == after)
    elif kind == "held":
        if prev != str(link.get("held") or ""):
            raise fail("it does not link to the held day before it")
        link_checked = False
    elif kind == "unchecked":
        _unchecked_reason(link, source_file, fail)
        link_checked = False
    else:
        raise fail("its link kind is unknown")
    heads[chain] = [position, stated]
    return Verified(chain, position, stated, prev, hash_checked, link_checked)
