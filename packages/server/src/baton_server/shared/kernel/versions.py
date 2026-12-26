"""Optimistic concurrency: every versioned write names the version it was based on (ADR 0014)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from baton_server.shared.kernel.errors import PreconditionRequired, StaleVersion


def require_version(current: int, based_on: int | None, *, representation: Mapping[str, Any] | None = None) -> int:
    """Return the next version, or raise: 428 without a base version, 412 when it is not the current one."""
    if based_on is None:
        raise PreconditionRequired
    if based_on != current:
        raise StaleVersion(current, representation)
    return current + 1


def etag(version: int) -> str:
    return f'"{version}"'


def parse_if_match(header: str | None) -> int | None:
    """The version of an ``If-Match`` header (``"3"``, ``W/"3"`` or ``3``); None when absent or not a version."""
    if header is None:
        return None
    value = header.strip()
    if value.startswith("W/"):
        value = value[2:]
    value = value.strip('"')
    return int(value) if value.isdigit() else None
