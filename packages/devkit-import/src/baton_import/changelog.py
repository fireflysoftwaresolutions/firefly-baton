"""devkit changelog entries and the people they name.

Every devkit record keeps its history as entries ``v<version> · <UTC time> · <actor> · <change>``, with the reason
after `` — why: `` (work items, lessons, policies) or ``—why: `` (plans, whose docs check refuses spaces around the
dash). The actor is ``user@machine (agent:session)``, ``user@machine (agent)`` or ``devkit`` for devkit's own jobs
(a lock that expired). Entries an older devkit or a person wrote by hand that do not have this shape are kept whole
as the change, at the record's last update and with no actor.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass

SYSTEM_ACTOR = "devkit"
_ENTRY = re.compile(
    r"^v(?P<version>\d+) · (?P<at>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z) · (?P<actor>.+?) · (?P<change>.*)$", re.S
)
_WHY = re.compile(r"\s?—\s?why:\s?", re.S)
_IDENTITY = re.compile(r"^([^\s@()]+@[^\s@()]+)")


@dataclass(frozen=True, slots=True)
class Entry:
    """One changelog entry. ``actor`` is the ``user@machine`` identity or ``devkit``; empty when it names nobody."""

    version: int | None
    at: str
    actor: str
    change: str
    why: str | None

    def wire(self) -> dict[str, object]:
        return {"version": self.version, "at": self.at, "actor": self.actor, "change": self.change, "why": self.why}


def identity_of(actor: str) -> str:
    """``user@machine`` of an actor text (``user@machine (claude:1f7d39aa-965)`` → ``user@machine``), ``devkit`` for
    devkit's jobs, or ``""`` when the text names no identity."""
    actor = actor.strip()
    if actor == SYSTEM_ACTOR or actor.startswith(SYSTEM_ACTOR + " "):
        return SYSTEM_ACTOR
    match = _IDENTITY.match(actor)
    return match.group(1) if match else ""


def parse_entry(text: str, fallback_at: str) -> Entry:
    match = _ENTRY.match(text)
    if match is None:
        return Entry(None, fallback_at, "", text, None)
    change = match.group("change")
    why: str | None = None
    found = _WHY.search(change)
    if found is not None:
        change, why = change[: found.start()], change[found.end() :]
    return Entry(int(match.group("version")), match.group("at"), identity_of(match.group("actor")), change.strip(), why)


def parse_entries(entries: tuple[str, ...] | list[str], fallback_at: str) -> list[Entry]:
    """Oldest first: devkit writes the newest entry at the top."""
    return [parse_entry(text, fallback_at) for text in reversed(entries)]


def iso_time(value: str) -> str | None:
    """A devkit ``now_iso`` text (``2026-11-07T19:53:01Z``) as it is when it reads as one, else None."""
    try:
        dt.datetime.strptime(value.replace("Z", "+0000"), "%Y-%m-%dT%H:%M:%S%z")
    except ValueError:
        return None
    return value


def local_minute(value: str) -> str | None:
    """A session or operations log time (``2026-11-07 19:53``, the writing machine's local time with no zone) as an
    RFC 3339 time read as UTC, which is the only reading the file allows; None when it is not one."""
    try:
        moment = dt.datetime.strptime(value + " +0000", "%Y-%m-%d %H:%M %z")
    except ValueError:
        return None
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")
