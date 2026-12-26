"""Canonical JSON and the journal hash chain (ADR 0004, contracts/events.md).

The canonical form is RFC 8785 (JCS) over a restricted value domain: ASCII keys, integers in the safe range, NFC
strings, no floats. On that domain JCS equals Python's ``json.dumps`` with sorted keys, compact separators and
``ensure_ascii=False``, encoded in UTF-8, so an auditor can recompute every hash offline in any language.

Request bodies take the whole of RFC 8785 over I-JSON (``jcs`` and ``jcs_loads``, ADR 0055): any member name, and
numbers written as ECMAScript writes a double, so ``1.0`` and ``1`` hash alike. On the restricted domain both forms
give the same bytes.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import re
import unicodedata
from collections.abc import Mapping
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


MAX_DEPTH = 64
"""The most containers ``jcs`` and ``jcs_loads`` nest (ADR 0055)."""


def _number(value: float) -> str:
    """A finite double as ECMAScript's Number.prototype.toString writes it (RFC 8785 section 3.2.2.3)."""
    if math.isnan(value) or math.isinf(value):
        raise CanonicalValueError("NaN and infinities are not JSON numbers")
    if value == 0:
        return "0"
    sign = "-" if value < 0 else ""
    mantissa, _, exponent = repr(abs(value)).partition("e")
    whole, _, fraction = mantissa.partition(".")
    digits = (whole + fraction).lstrip("0")
    point = len(whole.lstrip("0")) if whole.strip("0") else -(len(fraction) - len(fraction.lstrip("0")))
    n = point + (int(exponent) if exponent else 0)  # value = 0.digits * 10^n
    digits = digits.rstrip("0")
    k = len(digits)
    if k <= n <= 21:
        return sign + digits + "0" * (n - k)
    if 0 < n <= 21:
        return sign + digits[:n] + "." + digits[n:]
    if -6 < n <= 0:
        return sign + "0." + "0" * -n + digits
    e = n - 1
    tail = "." + digits[1:] if k > 1 else ""
    return f"{sign}{digits[0]}{tail}e{'+' if e > 0 else '-'}{abs(e)}"


def _string(text: str) -> str:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError as error:
        raise CanonicalValueError("a string holds a lone surrogate, which is not Unicode text") from error
    return json.dumps(text, ensure_ascii=False)


def _encode(value: object, out: list[str], depth: int) -> None:
    if value is None:
        out.append("null")
    elif value is True:
        out.append("true")
    elif value is False:
        out.append("false")
    elif isinstance(value, int):
        if not -MAX_SAFE_INTEGER <= value <= MAX_SAFE_INTEGER:
            raise CanonicalValueError("an integer outside -(2^53-1) to 2^53-1")
        out.append(str(value))
    elif isinstance(value, float):
        out.append(_number(value))
    elif isinstance(value, str):
        out.append(_string(value))
    elif isinstance(value, Mapping | list | tuple):
        if depth >= MAX_DEPTH:
            raise CanonicalValueError(f"nesting deeper than {MAX_DEPTH} containers")
        if isinstance(value, Mapping):
            members = cast("Mapping[object, object]", value)
            if not all(isinstance(key, str) for key in members):
                raise CanonicalValueError("object member names are strings")
            names = sorted(cast("list[str]", list(members)), key=lambda name: name.encode("utf-16-be", "surrogatepass"))
            out.append("{")
            for index, name in enumerate(names):
                out.append("," if index else "")
                out.append(_string(name))
                out.append(":")
                _encode(members[name], out, depth + 1)
            out.append("}")
        else:
            out.append("[")
            for index, item in enumerate(cast("list[object]", value)):
                out.append("," if index else "")
                _encode(item, out, depth + 1)
            out.append("]")
    else:
        raise CanonicalValueError(f"{type(value).__name__} is not a JSON value")


def jcs(value: object) -> bytes:
    """The RFC 8785 bytes of ``value`` over I-JSON (ADR 0055): members sorted by the UTF-16 code units of their names,
    JSON's minimal string escapes, numbers as ECMAScript writes the double (``1.0`` and ``1`` are both ``1``).
    Raises ``CanonicalValueError`` for an integer outside -(2^53-1) to 2^53-1, a number that is not finite, a lone
    surrogate, a member name that is not a string, nesting deeper than ``MAX_DEPTH`` or any other type."""
    out: list[str] = []
    _encode(value, out, 0)
    return "".join(out).encode("utf-8")


def _members(pairs: list[tuple[str, object]]) -> dict[str, object]:
    found = dict(pairs)
    if len(found) != len(pairs):
        raise CanonicalValueError("an object repeats a member name")
    return found


def _constant(name: str) -> object:
    raise CanonicalValueError(f"{name} is not a JSON number")


def jcs_loads(data: bytes | str) -> object:
    """JSON text parsed for ``jcs``: UTF-8, no duplicate member name at any depth, no ``NaN`` or ``Infinity``
    literal, and the limits of ``jcs``; ``CanonicalValueError`` otherwise, never a ``RecursionError``."""
    return jcs_parse(data)[0]


def jcs_parse(data: bytes | str) -> tuple[object, bytes]:
    """What ``jcs_loads`` parses, and its RFC 8785 bytes, written once: a reader of both (a request body's digest)
    writes the form once instead of again after the check that it can be written."""
    try:
        text = data.decode("utf-8") if isinstance(data, bytes) else data
        value: object = json.loads(text, object_pairs_hook=_members, parse_constant=_constant)
    except (RecursionError, UnicodeDecodeError, ValueError) as error:
        if isinstance(error, CanonicalValueError):
            raise
        raise CanonicalValueError(f"not JSON that RFC 8785 can write: {type(error).__name__}") from error
    return value, jcs(value)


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
    "MAX_DEPTH",
    "MAX_SAFE_INTEGER",
    "ZERO_HASH",
    "CanonicalValueError",
    "canonical_json",
    "checkpoint_digest",
    "entry_hash",
    "format_time",
    "jcs",
    "jcs_loads",
    "jcs_parse",
    "parse_time",
]
