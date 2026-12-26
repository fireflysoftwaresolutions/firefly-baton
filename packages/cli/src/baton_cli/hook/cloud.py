"""The cloud session a cloud environment's setup script starts (contracts/hooks.md "Cloud sessions").

A Codex cloud task runs no hook of baton's: its setup script runs ``baton session start --host codex`` with the
member's connector token in ``BATON_TOKEN``, and the server makes that session a cloud session. A cloud has no
credential store, so the CLI keeps the session's id, its host and the session token the start returned in the data
folder, user-only, one per server. The CLI's commands then send that token instead of the connector token, and the
git hooks send it and name the session, so both act as the cloud session on the member's cloud device.

Standard library only: the git hooks import it.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import cast

from baton_cli.hook.files import read_json, write_json

CLOUD_SESSIONS = "cloud-session.json"
"""``{origin: {"session": "ses_…", "host_kind": "codex", "token": "…"}}`` in the data folder."""
CLOUD_TRUST = "cloud_reported"
"""The trust of a session the server started as a cloud session: the only kind whose token is kept here."""


@dataclass(frozen=True)
class CloudSession:
    session: str
    host_kind: str
    token: str


def kept(data: Path, origin: str) -> CloudSession | None:
    """The cloud session kept for ``origin``, or None."""
    entry = (read_json(data / CLOUD_SESSIONS) or {}).get(origin)
    if not isinstance(entry, dict):
        return None
    fields = cast(dict[str, object], entry)
    session, host_kind, token = fields.get("session"), fields.get("host_kind"), fields.get("token")
    if not (isinstance(session, str) and session and isinstance(host_kind, str) and host_kind):
        return None
    if not (isinstance(token, str) and token):
        return None
    return CloudSession(session, host_kind, token)


def keep(data: Path, origin: str, session: CloudSession) -> None:
    """Keep ``session`` for ``origin`` in place of the one kept before, user-only."""
    stored = read_json(data / CLOUD_SESSIONS) or {}
    stored[origin] = {"session": session.session, "host_kind": session.host_kind, "token": session.token}
    write_json(data / CLOUD_SESSIONS, stored)
