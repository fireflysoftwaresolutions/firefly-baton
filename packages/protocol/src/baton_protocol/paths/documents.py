"""Document URIs: normalization and overlap (claims.md "Documents", OQ-17)."""

from __future__ import annotations

import re
from urllib.parse import urlsplit, urlunsplit

from baton_protocol.paths.errors import InvalidResourceError
from baton_protocol.paths.text import has_control, nfc

MAX_URI_LENGTH = 2048
_DEFAULT_PORTS = {"http": 80, "https": 443}
_PERCENT = re.compile(r"%([0-9A-Fa-f]{2})")
_UNRESERVED = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")


def _normalize_percent(text: str) -> str:
    def replace(match: re.Match[str]) -> str:
        character = chr(int(match.group(1), 16))
        return character if character in _UNRESERVED else "%" + match.group(1).upper()

    return _PERCENT.sub(replace, text)


def normalize_document_uri(uri: str) -> str:
    """Lowercase scheme and host, default port removed, percent-encoding normalized, fragment removed, NFC.

    The query is kept and the case of the path is kept (URIs are case sensitive). Raises
    ``InvalidResourceError`` for a value that is not an absolute URI with a host.
    """
    text = nfc(uri.strip())
    if not text or len(text) > MAX_URI_LENGTH or has_control(text) or " " in text:
        raise InvalidResourceError("uri", "the document URI is empty, too long or holds spaces or controls")
    parts = urlsplit(text)
    if not parts.scheme or not parts.netloc or parts.hostname is None:
        raise InvalidResourceError("uri", "the document URI needs a scheme and a host")
    scheme = parts.scheme.lower()
    host = parts.hostname.lower()
    try:
        port = parts.port
    except ValueError as error:
        raise InvalidResourceError("uri", "the document URI has an invalid port") from error
    if ":" in host:
        host = f"[{host}]"
    netloc = host if port is None or _DEFAULT_PORTS.get(scheme) == port else f"{host}:{port}"
    if parts.username is not None:
        raise InvalidResourceError("uri", "the document URI may not carry credentials")
    path = _normalize_percent(parts.path) or "/"
    query = _normalize_percent(parts.query)
    return urlunsplit((scheme, netloc, path, query, ""))


def document_authority(normalized_uri: str) -> str:
    """The claim scope of a document: ``<scheme>://<host>`` of a normalized URI."""
    parts = urlsplit(normalized_uri)
    return f"{parts.scheme}://{parts.netloc}"


def documents_overlap(a: str, b: str) -> bool:
    """Normalized URIs: equal ones overlap; a folder (ending in ``/``) overlaps every URI that starts with it."""
    if a == b:
        return True
    return (a.endswith("/") and b.startswith(a)) or (b.endswith("/") and a.startswith(b))
