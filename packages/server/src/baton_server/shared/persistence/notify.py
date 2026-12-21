"""NOTIFY on the five channels of data-model.md, "LISTEN and NOTIFY".

Payloads carry ids only (an organization, then the id of what changed), never data or personal information:
readers re-read the rows. PostgreSQL delivers a notification only when its transaction commits.
"""

from __future__ import annotations

import enum
import re

from sqlalchemy import text

from baton_server.shared.persistence.session import ambient_session


class Channel(enum.StrEnum):
    LIVE = "baton_live"  # <org uuid>:<live event id>
    TOKEN_REVOKED = "baton_token_revoked"  # noqa: S105 - a channel name; payload <org uuid>:<token uuid>
    POLICY_CHANGED = "baton_policy_changed"  # <org uuid>:<project uuid or org>
    LESSONS_CHANGED = "baton_lessons_changed"  # <org uuid>
    CONSOLE_SESSION_ENDED = "baton_console_session_ended"  # <org uuid>:<console session uuid>


_PAYLOAD = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}(:[0-9a-z-]{1,36})?$")
_NOTIFY = text("SELECT pg_notify(:channel, :payload)")


async def notify(channel: Channel, payload: str) -> None:
    """Queue a notification on ``channel`` in the ambient transaction; it is sent when the transaction commits."""
    if not isinstance(channel, Channel):
        raise ValueError(f"unknown NOTIFY channel {channel!r}")
    if not _PAYLOAD.match(payload):
        raise ValueError("a NOTIFY payload is an organization id, optionally ':' and one id: no data")
    await ambient_session().execute(_NOTIFY, {"channel": channel.value, "payload": payload})
