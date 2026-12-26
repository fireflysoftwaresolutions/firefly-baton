"""Small values the ledger shares: enumerations from text, bounded texts and the reason a rejection needs."""

from __future__ import annotations

import unicodedata
from enum import StrEnum
from typing import Final

from baton_protocol.problems import ProblemType
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.events import TextField

REASON_LIMIT: Final = 2_000


def parse_enum[E: StrEnum](enum: type[E], value: str | E, pointer: str) -> E:
    if isinstance(value, enum):
        return value
    try:
        return enum(value)
    except ValueError as error:
        allowed = ", ".join(member.value for member in enum)
        raise ValidationFailed(
            f"{pointer.rsplit('/', 1)[-1]} is one of {allowed}.", errors=[(pointer, "unknown value")]
        ) from error


def bounded_text(value: str, *, pointer: str, minimum: int, maximum: int) -> str:
    """NFC text of ``minimum`` to ``maximum`` characters, without control characters."""
    text = unicodedata.normalize("NFC", value)
    if not minimum <= len(text) <= maximum or any(unicodedata.category(c) == "Cc" for c in text):
        raise ValidationFailed(
            f"{pointer.rsplit('/', 1)[-1]} is {minimum} to {maximum} characters without control characters.",
            errors=[(pointer, "length or characters")],
        )
    return text


def require_reason(reason: TextField | None, *, pointer: str = "/reason") -> TextField:
    """A rejection names its reason (the result verification table: "Reject with reason")."""
    if reason is None or not reason.text.strip():
        raise ValidationFailed(
            "A rejection needs a reason.", errors=[(pointer, "required")], slug=ProblemType.REASON_REQUIRED
        )
    return reason
