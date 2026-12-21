"""Character rules shared by wire paths and patterns."""

from __future__ import annotations

import re
import unicodedata

MAX_LENGTH = 4096
MAX_SEGMENTS = 128
MAX_SEGMENT_LENGTH = 255

DRIVE = re.compile(r"^[A-Za-z]:")

# Characters a glob may not hold (claims.md, the gchar rule): the separator, the wildcard, the backslash and the
# syntax refused in v1 (OQ-20). Control characters are refused separately.
GLOB_FORBIDDEN = frozenset("/*\\?[]{}")


def is_control(character: str) -> bool:
    """True for C0 and C1 controls, DEL, and code points that cannot be encoded (lone surrogates)."""
    category = unicodedata.category(character)
    return category in ("Cc", "Cs")


def has_control(text: str) -> bool:
    return any(is_control(character) for character in text)


def nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def fold(text: str) -> str:
    """The case-insensitive comparison form: canonical caseless matching, kept in NFC.

    ``casefold`` is applied to the canonical decomposition and the result is recomposed, so that text equal under
    Unicode's canonical caseless match gets one key whatever form it arrived in (``ß`` and ``SS``, NFC and NFD,
    combining marks such as U+0345 that fold to a spacing letter).
    """
    return unicodedata.normalize("NFC", unicodedata.normalize("NFD", text).casefold())
