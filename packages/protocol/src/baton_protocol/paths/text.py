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


_CONTROL = re.compile("[\x00-\x1f\x7f-\x9f\ud800-\udfff]")
"""The code points ``is_control`` refuses: the C0 and C1 controls with DEL (general category Cc) and the surrogates
(Cs). Unicode never adds a code point to either category, so one search answers what a test per character does."""


def has_control(text: str) -> bool:
    return _CONTROL.search(text) is not None


def nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def fold(text: str) -> str:
    """The case-insensitive comparison form: canonical caseless matching, kept in NFC.

    ``casefold`` is applied to the canonical decomposition and the result is recomposed, so that text equal under
    Unicode's canonical caseless match gets one key whatever form it arrived in (``ß`` and ``SS``, NFC and NFD,
    combining marks such as U+0345 that fold to a spacing letter).
    """
    if text.isascii():
        return text.lower()  # ASCII is its own NFD and NFC, and its case folding is its lower case
    return unicodedata.normalize("NFC", unicodedata.normalize("NFD", text).casefold())
