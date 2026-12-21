"""Human ids as devkit writes them (ADR 0020): ``<letter>-<6 base36 time characters><6 random base36>``.

The time part is ``TIME_BASE`` plus the seconds since 2026-01-01T00:00:00Z, so every id sorts after the 5-character
ids devkit wrote before 2026-12-16 and keeps 6 characters until 2060. Items take their type's letter, plans ``P``
and lessons ``L``.
"""

from __future__ import annotations

import datetime as dt
import re
import secrets
from enum import StrEnum
from typing import Final

EPOCH: Final = 1_767_225_600  # 2026-01-01T00:00:00Z
TIME_BASE: Final = 18 * 36**5
ALPHABET: Final = "0123456789abcdefghijklmnopqrstuvwxyz"
_ITEM_LETTERS: Final = {"task": "T", "feature": "F", "bug": "B", "spike": "S"}
# Ids devkit wrote have 11 characters after the prefix, baton's 12 or 13 (ADR 0015, ADR 0033).
_ITEM_ID: Final = re.compile(r"^(?P<prefix>[A-Z]{1,3})-[0-9a-z]{11,13}$")
_PLAN_ID: Final = re.compile(r"^P-[0-9a-z]{11,13}$")


def is_item_id(text: str) -> bool:
    """A work item's human id: its type's prefix of 1 to 3 capital letters (never a plan's or a lesson's) and 11
    to 13 base36 characters."""
    match = _ITEM_ID.match(text)
    return match is not None and match["prefix"] not in ("P", "L")


def is_plan_id(text: str) -> bool:
    return _PLAN_ID.match(text) is not None


def _base36(number: int) -> str:
    digits = ""
    while True:
        number, remainder = divmod(number, 36)
        digits = ALPHABET[remainder] + digits
        if not number:
            return digits


_PREFIX: Final = re.compile(r"^[A-Z]{1,3}$")


def new_human_id(
    kind: StrEnum | str, at: dt.datetime, *, random_part: str | None = None, prefix: str | None = None
) -> str:
    """A new id for an item type (``task`` → ``T-``, or the type's registry ``prefix``: ``RS-``), a plan
    (``plan``) or a lesson (``lesson``)."""
    value = str(kind.value) if isinstance(kind, StrEnum) else str(kind)
    if prefix is not None and not _PREFIX.match(prefix):
        raise ValueError("a prefix is 1 to 3 capital letters")
    letter = prefix or {"plan": "P", "lesson": "L"}.get(value) or _ITEM_LETTERS[value]
    seconds = max(0, int(at.timestamp()) - EPOCH)
    tail = random_part if random_part is not None else "".join(secrets.choice(ALPHABET) for _ in range(6))
    if len(tail) != 6 or any(character not in ALPHABET for character in tail):
        raise ValueError("the random part is 6 base36 characters")
    return f"{letter}-{_base36(TIME_BASE + seconds)}{tail}"
