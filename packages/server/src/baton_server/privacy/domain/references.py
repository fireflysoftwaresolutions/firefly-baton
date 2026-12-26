"""The one-time download reference of an export (D55): 256 random bits, shown once as base64url without padding (43
characters), stored only as the SHA-256 of its 32 bytes (``data_requests.artifact_ref_hash``)."""

from __future__ import annotations

import base64
import hashlib
import re
import secrets
from dataclasses import dataclass
from typing import Final

from pyfly.domain import ValueObject

REFERENCE_BYTES: Final = 32
_TEXT: Final = re.compile(r"^[0-9A-Za-z_-]{43}$")


@dataclass(frozen=True, slots=True)
class DownloadReference(ValueObject):
    text: str
    digest: bytes

    @classmethod
    def issue(cls) -> DownloadReference:
        raw = secrets.token_bytes(REFERENCE_BYTES)
        text = base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")
        return cls(text, hashlib.sha256(raw).digest())


def digest_of(text: str | None) -> bytes | None:
    """The stored form of a presented reference; None for anything that is not one (the download answers 404)."""
    if text is None or not _TEXT.match(text):
        return None
    raw = base64.urlsafe_b64decode(text + "=")  # the pattern leaves only base64url's alphabet
    if base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii") != text:  # 43 characters hold 32 bytes
        return None
    return hashlib.sha256(raw).digest()
