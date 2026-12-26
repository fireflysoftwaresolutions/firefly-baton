"""TypeID-style ids of platform records and devkit's human ids (ADR 0020).

A TypeID is ``<prefix>_<26 lowercase Crockford base32 characters>`` encoding the 128 bits of a UUID (two leading
zero bits pad it to 130), so the first character is ``0`` to ``7``.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Collection

ALPHABET = "0123456789abcdefghjkmnpqrstvwxyz"
_DECODE = {character: value for value, character in enumerate(ALPHABET)}

# Record kinds and their prefixes (ADR 0020 and contracts/openapi.yaml).
PREFIXES: frozenset[str] = frozenset(
    {
        "org", "team", "mbr", "sva", "agt", "dev", "tok", "dlg", "ses", "lan", "act", "run", "stp", "dec", "msg",
        "clm", "hof", "req", "inb", "res", "chk", "apr", "jre", "chn", "ckp", "txt", "prj", "src", "bnd", "ini",
        "lbl", "cmt", "imp", "dsr", "lve", "inv", "rne", "rsk", "icn", "tre", "sts", "sll", "pln", "ntc", "lsn",
        "itm", "cpe", "dal", "cit", "scp", "mst", "awy", "dst", "pcf",
        "idp", "ipt", "gmp", "dom", "idn", "lnk",
    }
)  # fmt: skip

_TYPEID = re.compile(r"^([a-z]{2,8})_([0-7][0-9a-hjkmnp-tv-z]{25})$")
_HUMAN_ID = re.compile(r"^([A-Z]{1,3})-[0-9a-z]{11,13}$")
# Prefixes that never name a work item: plans and lessons.
_NOT_ITEMS = frozenset({"P", "L"})


class InvalidTypeIdError(ValueError):
    """A value that is not a TypeID of the expected prefix. The server answers 404 for a wrong prefix."""


def encode(prefix: str, value: uuid.UUID) -> str:
    """``prj`` and a UUID → ``prj_01jfb0q4z6x8n2m4k6h8g0f2d4``."""
    if prefix not in PREFIXES:
        raise InvalidTypeIdError(f"unknown TypeID prefix {prefix!r}")
    number = value.int
    characters = [ALPHABET[(number >> shift) & 0x1F] for shift in range(125, -1, -5)]
    return f"{prefix}_{''.join(characters)}"


def decode(text: str, prefix: str) -> uuid.UUID:
    """The UUID of a TypeID with the given prefix; raises ``InvalidTypeIdError`` otherwise."""
    match = _TYPEID.match(text)
    if match is None or match.group(1) != prefix:
        raise InvalidTypeIdError(f"not a {prefix}_ id")
    number = 0
    for character in match.group(2):
        number = (number << 5) | _DECODE[character]
    return uuid.UUID(int=number)


def is_typeid(text: str, prefix: str) -> bool:
    """True when ``text`` is a well-formed TypeID with ``prefix``."""
    match = _TYPEID.match(text)
    return match is not None and match.group(1) == prefix


def prefix_of(text: str) -> str | None:
    """The prefix of a well-formed TypeID, or None."""
    match = _TYPEID.match(text)
    return match.group(1) if match is not None and match.group(1) in PREFIXES else None


def is_human_id(text: str, kinds: str | Collection[str] | None = None) -> bool:
    """True for human ids such as ``DOC-ihu5cyodam7`` or ``T-ihu5cyodam75``: a prefix of 1 to 3 capital letters and
    11 to 13 base36 characters (devkit writes 11, baton 12 or 13; ADR 0015, ADR 0033).

    ``kinds`` names the prefixes accepted: a string of single letters (``"TFBS"``, ``"P"`` for plans, ``"L"`` for
    lessons) or a collection of prefixes (``("DOC", "RS")``). None accepts any work item, whatever its type's
    prefix, and never a plan's ``P`` or a lesson's ``L``.
    """
    match = _HUMAN_ID.match(text)
    if match is None:
        return False
    prefix = match.group(1)
    if kinds is None:
        return prefix not in _NOT_ITEMS
    return prefix in (frozenset(kinds) if isinstance(kinds, str) else kinds)


__all__ = [
    "ALPHABET",
    "PREFIXES",
    "InvalidTypeIdError",
    "decode",
    "encode",
    "is_human_id",
    "is_typeid",
    "prefix_of",
]
