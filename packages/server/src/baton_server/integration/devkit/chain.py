"""The server's check of devkit's audit chain, from the records an import sends (C-MG-01, AB-65).

The importer verified each machine's month with devkit's algorithm and sends the records before the first break,
each with what links it: ``seal`` (``prev == sha256(after + tail)``, or ``after`` when nothing lies between),
``held`` (``prev`` equals the link a held day's record names; a ``seal`` marked ``after_held`` names the head a held
day's record names, which no import sends) or ``unchecked`` (devkit cannot check that link
either). The server checks each record's hash again (a record devkit marked ``cleaned`` when it published it
keeps the hash of its machine's copy) and its link, and that ``after`` is the hash of the record before it in the
same chain whenever the import already sent that one. A record that fails refuses its batch
(``import-chain-broken``): a modified importer gets nothing in.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
from collections.abc import Mapping, MutableMapping
from dataclasses import dataclass
from typing import Any

from baton_protocol.problems import ProblemType
from baton_server.shared.kernel.errors import Conflict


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


def _broken(source_id: str, chain: str, position: int, why: str) -> Conflict:
    return Conflict(
        ProblemType.IMPORT_CHAIN_BROKEN,
        f"An audit record does not verify: {why}.",
        extensions={"source_id": source_id, "chain": chain, "position": position},
    )


def verify(source_id: str, payload: Mapping[str, Any], heads: MutableMapping[str, list[Any]]) -> Verified:
    """Check one ``audit_record`` payload; ``heads`` (chain -> [position, hash]) carries each chain's last checked
    record across the import's batches and is updated."""
    record = payload.get("record")
    link = payload.get("link")
    chain = payload.get("chain")
    position = payload.get("position")
    if not isinstance(record, Mapping) or not isinstance(link, Mapping) or not isinstance(chain, str):
        raise _broken(source_id, str(chain), 0, "the record, its chain or its link is missing")
    if not isinstance(position, int) or position < 1:
        raise _broken(source_id, chain, 0, "its position is not a positive number")
    record = dict(record)
    stated = record.get("hash")
    if record.get("v") != 2 or not isinstance(stated, str) or source_id != f"audit:{stated}":
        raise _broken(source_id, chain, position, "it is not a devkit v2 record under its own hash")
    cleaned = record.get("cleaned") is True
    checked = digest(record) == stated
    if not checked and not cleaned:
        raise _broken(source_id, chain, position, "it does not match its hash")
    prev = str(record.get("prev") or "")
    kind = link.get("kind")
    if kind == "seal":
        after = link.get("after")
        if not isinstance(after, str):
            raise _broken(source_id, chain, position, "its link names no record before it")
        try:
            tail = base64.b64decode(str(link.get("tail_b64") or ""), validate=True)
        except (binascii.Error, ValueError) as error:
            raise _broken(source_id, chain, position, "the lines sealed into its link are not base64") from error
        if prev != seal(after, tail):
            raise _broken(source_id, chain, position, "it does not link to the record before it")
        before = heads.get(chain)
        resumes = link.get("after_held") is True  # after a held day: ``after`` is the head its record names
        if before is not None and before[0] == position - 1 and before[1] != after and not resumes:
            raise _broken(source_id, chain, position, "the record before it is not the one the import sent")
    elif kind == "held":
        if prev != str(link.get("held") or ""):
            raise _broken(source_id, chain, position, "it does not link to the held day before it")
    elif kind != "unchecked":
        raise _broken(source_id, chain, position, "its link kind is unknown")
    before = heads.get(chain)
    if before is not None and position < before[0]:
        raise _broken(source_id, chain, position, "its chain's records arrived out of order")
    if before is not None and position > before[0] + 1:
        raise _broken(source_id, chain, position, "a record before it in its chain is missing")
    heads[chain] = [position, stated]
    return Verified(chain, position, stated, prev, checked)
