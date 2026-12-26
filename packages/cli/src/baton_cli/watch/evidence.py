"""Who made a watched edit, by the evidence on this device (ADR 0039 decision 3, D76, R47.2).

The file system names no process, so the watcher names an agent session only with evidence, in this order:

- ``agent_report``: a live session of this member on this device reported an edit of the same file through its
  hook within 10 seconds (the hook keeps the files it saw in its session cache, ``reported``);
- ``agent_claim``: such a session holds a claim that covers the path (the claims ``baton claim`` keeps for this
  device in ``claims.json``, with the session that holds each);
- ``office_lock``: an Office ``~$`` or LibreOffice ``.~lock`` file is beside the file, or appeared there in the last
  minute: a person, or an agent driving the application;
- ``unattributed``: "person or unattributed process on" the device.

``sync_client`` (only metadata moved, or the file is a placeholder) is the observer's, from the file's own facts.
A session counts as live while its cache says it has not ended and the cache changed within the hour (ADR 0037's
60 minutes), or while it is the device's direct session for the server.
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from pathlib import Path
from typing import cast

from baton_cli.hook.files import read_json
from baton_cli.watch.folders import WatchedFolder
from baton_protocol.paths import PathRuleError, parse_pattern, parse_resource_key, path_key

REPORT_SECONDS = 10.0
LOCK_SECONDS = 60.0
LIVE_SECONDS = 3600.0


def lock_names(name: str) -> set[str]:
    """The lock files an editor keeps beside ``name`` while it is open: Word and PowerPoint replace the first two
    characters with ``~$`` (``~$-study.docx`` for ``eu-study.docx``), Excel adds ``~$`` before the whole name, and
    LibreOffice writes ``.~lock.<name>#``."""
    return {f"~${name}", f"~${name[1:]}", f"~${name[2:]}", f".~lock.{name}#"}


class Evidence:
    def __init__(self, data: Path, origin: str) -> None:
        self._data = data
        self._origin = origin
        self._locks: dict[tuple[str, str], float] = {}

    def saw_lock(self, directory: str, name: str, at: float) -> None:
        """A lock file appeared in ``directory``: evidence for the next minute, also once the editor removed it."""
        self._locks[(os.path.normcase(directory), name)] = at

    def attribute(self, folder: WatchedFolder, path: str, absolute: str, at: float) -> tuple[str, str | None]:
        """The signal and, only for ``agent_report`` and ``agent_claim``, the session it names."""
        sessions = dict(self._live_sessions(now=time.time()))  # cache files carry the wall clock's times
        reporter = self._reporter(sessions, absolute, at)
        if reporter is not None:
            return "agent_report", reporter
        holder = self._holder(set(sessions) | self._direct(), folder, path)
        if holder is not None:
            return "agent_claim", holder
        if self._locked(absolute, at):
            return "office_lock", None
        return "unattributed", None

    # Evidence ---------------------------------------------------------------------------------------------

    def _live_sessions(self, *, now: float) -> Iterator[tuple[str, dict[str, object]]]:
        folder = self._data / "sessions"
        try:
            caches = list(folder.glob("*.json"))
        except OSError:
            return
        for path in caches:
            cached = read_json(path)
            if not cached:
                continue
            session = cached.get("session")
            if not isinstance(session, str) or cached.get("origin") != self._origin:
                continue
            if cached.get("ended") is True or cached.get("server_ended") == session:
                continue
            try:
                if now - path.stat().st_mtime > LIVE_SECONDS:
                    continue
            except OSError:
                continue
            yield session, cached

    def _direct(self) -> set[str]:
        stored = read_json(self._data / "direct-session.json") or {}
        session = stored.get(self._origin)
        return {session} if isinstance(session, str) else set()

    def _reporter(self, sessions: dict[str, dict[str, object]], absolute: str, at: float) -> str | None:
        wanted = os.path.normcase(os.path.realpath(absolute))
        for session, cached in sorted(sessions.items()):
            reported = cached.get("reported")
            for item in cast(list[object], reported) if isinstance(reported, list) else []:
                if not isinstance(item, list) or len(cast(list[object], item)) != 2:
                    continue
                named, when = cast(list[object], item)
                if (
                    isinstance(named, str)
                    and isinstance(when, int | float)
                    and abs(at - float(when)) <= REPORT_SECONDS
                    and os.path.normcase(named) == wanted
                ):
                    return session
        return None

    def _holder(self, live: set[str], folder: WatchedFolder, path: str) -> str | None:
        stored = read_json(self._data / "claims.json") or {}
        case_sensitive = not folder.case_insensitive
        try:
            key = path_key(path, case_sensitive=case_sensitive)
        except PathRuleError:
            return None
        for claim_id in sorted(stored):
            fields = stored[claim_id]
            if not isinstance(fields, dict):
                continue
            entry = cast(dict[str, object], fields)
            session, resource = entry.get("session"), entry.get("resource_key")
            if not isinstance(session, str) or session not in live or not isinstance(resource, str):
                continue
            try:
                parsed = parse_resource_key(resource)
                if parsed.kind != "path" or parsed.source != folder.source:
                    continue
                if parse_pattern(parsed.value, case_sensitive=case_sensitive).covers_path(key):
                    return session
            except PathRuleError:
                continue
        return None

    def _locked(self, absolute: str, at: float) -> bool:
        directory, name = os.path.split(absolute)
        names = lock_names(name)
        if any(os.path.lexists(os.path.join(directory, lock)) for lock in names):
            return True
        folded = os.path.normcase(directory)
        return any(
            at - seen <= LOCK_SECONDS
            for (where, lock), seen in self._locks.items()
            if where == folded and lock in names
        )
