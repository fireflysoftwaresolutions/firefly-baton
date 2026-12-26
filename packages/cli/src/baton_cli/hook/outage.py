"""The outage window per server origin (hooks.md, "Timeouts and budgets"; UC-11).

After a network failure the CLI skips the network for 30 seconds (hooks answer in under 50 ms from the buffer),
then sends one probe (``GET /v1/meta``); a success ends the outage and starts the replay. The fail-open warning
shows on the first affected action and then at most every 10 minutes.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

from baton_cli.hook.files import FileLock, read_json, write_json

SKIP_SECONDS = 30.0
WARN_EVERY_SECONDS = 600.0
_SAFE = re.compile(r"[^A-Za-z0-9._-]")

State = Literal["online", "skip", "probe"]


class OutageWindow:
    def __init__(self, data_dir: Path, origin: str) -> None:
        name = _SAFE.sub("_", origin)
        self._path = data_dir / "outage" / f"{name}.json"
        self._lock = data_dir / "outage" / f".{name}.lock"

    def state(self, *, now: float) -> State:
        stored = read_json(self._path)
        if not stored or not isinstance(stored.get("skip_until"), int | float):
            return "online"
        return "skip" if now < float(stored["skip_until"]) else "probe"  # type: ignore[arg-type]

    def since(self) -> float | None:
        stored = read_json(self._path) or {}
        value = stored.get("since")
        return float(value) if isinstance(value, int | float) else None

    def failed(self, *, now: float) -> None:
        with FileLock(self._lock):
            stored = read_json(self._path) or {}
            write_json(self._path, {**stored, "since": stored.get("since", now), "skip_until": now + SKIP_SECONDS})

    def recovered(self) -> None:
        with FileLock(self._lock):
            self._path.unlink(missing_ok=True)

    def warn_due(self, *, now: float) -> bool:
        """True on the first affected action of an outage and then at most every 10 minutes."""
        with FileLock(self._lock):
            stored = read_json(self._path) or {}
            last = stored.get("warned_at")
            if isinstance(last, int | float) and now - float(last) < WARN_EVERY_SECONDS:
                return False
            write_json(self._path, {**stored, "warned_at": now})
            return True
