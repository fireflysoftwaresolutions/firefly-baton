"""Canonical JSON and the journal hash chain (ADR 0004, contracts/events.md).

The canonical form is RFC 8785 (JCS) over a restricted value domain: ASCII keys, integers in the safe range, NFC
strings, no floats. On that domain JCS equals Python's ``json.dumps`` with sorted keys, compact separators and
``ensure_ascii=False``, encoded in UTF-8, so an auditor can recompute every hash offline in any language.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import unicodedata
from typing import cast

MAX_SAFE_INTEGER = 2**53 - 1
ZERO_HASH = "0" * 64
JOURNAL_DOMAIN = b"baton-journal-v1\n"
CHECKPOINT_DOMAIN = b"baton-checkpoint-v1\n"

_KEY = re.compile(r"^[a-z0-9_]+$")
_TIME = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$")


class CanonicalValueError(ValueError):
    """A value outside the restricted domain of the canonical form."""


def _check(value: object, where: str) -> None:
    if value is None or isinstance(value, bool):
        return
    if isinstance(value, int):
        if not -MAX_SAFE_INTEGER <= value <= MAX_SAFE_INTEGER:
            raise CanonicalValueError(f"{where}: integer outside the safe range")
        return
    if isinstance(value, str):
        try:
            value.encode("utf-8")
        except UnicodeEncodeError as error:
            raise CanonicalValueError(f"{where}: string cannot be encoded as UTF-8") from error
        if unicodedata.normalize("NFC", value) != value:
            raise CanonicalValueError(f"{where}: string is not NFC")
        return
    if isinstance(value, list):
        for index, item in enumerate(cast("list[object]", value)):
            _check(item, f"{where}[{index}]")
        return
    if isinstance(value, dict):
        for key, item in cast("dict[object, object]", value).items():
            if not isinstance(key, str) or not _KEY.match(key):
                raise CanonicalValueError(f"{where}: keys are ASCII snake_case strings")
            _check(item, f"{where}.{key}")
        return
    raise CanonicalValueError(f"{where}: {type(value).__name__} is not a canonical value")


def canonical_json(value: object) -> bytes:
    """The canonical bytes of a value of the restricted domain; raises ``CanonicalValueError`` otherwise."""
    _check(value, "$")
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def entry_hash(canonical: bytes, prev_hash: str) -> str:
    """``SHA-256("baton-journal-v1\\n" || canonical || "\\n" || lowercase_hex(prev_hash))`` as lowercase hex."""
    if len(prev_hash) != 64 or prev_hash != prev_hash.lower():
        raise CanonicalValueError("the previous hash is 64 lowercase hex characters")
    return hashlib.sha256(JOURNAL_DOMAIN + canonical + b"\n" + prev_hash.encode("ascii")).hexdigest()


def checkpoint_digest(body: object) -> str:
    """``SHA-256("baton-checkpoint-v1\\n" || JCS(body))`` as lowercase hex."""
    return hashlib.sha256(CHECKPOINT_DOMAIN + canonical_json(body)).hexdigest()


def format_time(moment: dt.datetime) -> str:
    """UTC RFC 3339 with exactly six fractional digits and ``Z``; naive times are refused."""
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise CanonicalValueError("times must carry a time zone")
    return moment.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def parse_time(text: str) -> dt.datetime:
    """The inverse of ``format_time``."""
    if not _TIME.match(text):
        raise CanonicalValueError("a canonical time is YYYY-MM-DDTHH:MM:SS.ffffffZ")
    return dt.datetime.strptime(text, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=dt.UTC)


__all__ = [
    "CHECKPOINT_DOMAIN",
    "JOURNAL_DOMAIN",
    "MAX_SAFE_INTEGER",
    "ZERO_HASH",
    "CanonicalValueError",
    "canonical_json",
    "checkpoint_digest",
    "entry_hash",
    "format_time",
    "parse_time",
]
