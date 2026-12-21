"""Mentions (R37.4, D26): ``@member-handle`` and ``@team-name`` in comments, notes, plans and handoff context.

Handles are folded the way the identity context folds them (NFC, casefold); code spans and fenced code are not
searched, and an ``@`` inside a word (an email address) is not a mention.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Final

MAX_MENTIONS: Final = 50
_FENCE: Final = re.compile(r"^\s{0,3}(```|~~~).*?^\s{0,3}\1", re.M | re.S)
_CODE_SPAN: Final = re.compile(r"`[^`\n]*`")
_MENTION: Final = re.compile(r"(?<![\w@./])@([a-z0-9][a-z0-9._-]{0,79})", re.I)


def mention_handles(text: str) -> list[str]:
    """The handles mentioned, folded, in order of first appearance, at most 50."""
    plain = _CODE_SPAN.sub(" ", _FENCE.sub(" ", unicodedata.normalize("NFC", text)))
    handles: list[str] = []
    for match in _MENTION.finditer(plain):
        handle = match.group(1).rstrip("._-").casefold()
        if handle and handle not in handles:
            handles.append(handle)
        if len(handles) == MAX_MENTIONS:
            break
    return handles
