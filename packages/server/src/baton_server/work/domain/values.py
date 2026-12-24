"""Small values the work aggregates share: the absent-field marker, reasons, enumerations from text."""

from __future__ import annotations

import unicodedata
from enum import StrEnum
from typing import Final

from baton_protocol.problems import ProblemType
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.events import TextField

SCOPE_REASON_MINIMUM: Final = 10


class Unset:
    """A field a change leaves as it is (``None`` means "clear it")."""

    _instance: Unset | None = None

    def __new__(cls) -> Unset:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self) -> str:
        return "UNSET"

    def __bool__(self) -> bool:
        return False


UNSET: Final = Unset()


def require_reason(
    reason: TextField | None,
    *,
    minimum: int = SCOPE_REASON_MINIMUM,
    pointer: str = "/reason",
    change: str = "This change",
) -> TextField:
    """A change of scope needs a reason of at least ``minimum`` characters (R23.3, R8.2, R30.1); the refusal names
    the ``change``."""
    if reason is None or len(reason.text.strip()) < minimum:
        raise ValidationFailed(
            f"{change} needs a reason of at least {minimum} characters.",
            errors=[(pointer, f"at least {minimum} characters")],
            slug=ProblemType.REASON_REQUIRED,
        )
    return reason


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


def bounded_words(values: list[str], *, pointer: str, maximum_items: int, maximum_length: int) -> list[str]:
    """A list of short labels (tags, stack): each 1 to ``maximum_length`` characters, duplicates dropped in order."""
    if len(values) > maximum_items:
        raise ValidationFailed(f"At most {maximum_items} values.", errors=[(pointer, "too many")])
    kept: list[str] = []
    for index, value in enumerate(values):
        text = bounded_text(value, pointer=f"{pointer}/{index}", minimum=1, maximum=maximum_length)
        if text not in kept:
            kept.append(text)
    return kept
