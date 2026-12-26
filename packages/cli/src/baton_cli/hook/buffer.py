"""The outage buffer: events that could not reach baton, kept for an ordered replay (hooks.md, NFR-9, R8.11).

Per organization in the data directory: ``buffer/<org id>/segment-<n>.jsonl``, one canonical event per line with its
local session key, written with ``fsync`` after each event so that a crash loses at most the event being written.
Limits: 7 days, 10,000 events or 20 MB, whichever comes first; when full, new events are counted, not written, and
the replay records the gap. Contents: canonical events only (paths, hashes, tool names, outcomes), never a token
or tool input.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from baton_cli.hook.files import FileLock, ensure_private_dir, read_json, write_json

MAX_EVENTS = 10_000
MAX_BYTES = 20 * 1024 * 1024
MAX_AGE_SECONDS = 7 * 24 * 3600
SEGMENT_EVENTS = 1_000
_SAFE = re.compile(r"[^A-Za-z0-9._-]")


@dataclass(frozen=True, slots=True)
class BufferedEvent:
    local_key: str
    server_session: str | None
    event: dict[str, object]
    at: float

    def line(self) -> str:
        record = {
            "local_key": self.local_key,
            "server_session": self.server_session,
            "at": self.at,
            "event": self.event,
        }
        return json.dumps(record, ensure_ascii=True, separators=(",", ":")) + "\n"

    @staticmethod
    def parse(line: str) -> BufferedEvent | None:
        try:
            record = json.loads(line)
        except ValueError:
            return None  # a line cut by a crash
        if not isinstance(record, dict):
            return None
        fields = cast(dict[str, object], record)
        if not isinstance(fields.get("event"), dict):
            return None
        server = fields.get("server_session")
        at = fields.get("at")
        return BufferedEvent(
            local_key=str(fields.get("local_key", "")),
            server_session=server if isinstance(server, str) else None,
            event=cast(dict[str, object], fields["event"]),
            at=float(at) if isinstance(at, int | float) else 0.0,
        )


class OutageBuffer:
    def __init__(
        self, data_dir: Path, organization: str, *, max_events: int = MAX_EVENTS, max_bytes: int = MAX_BYTES
    ) -> None:
        self.folder = data_dir / "buffer" / (_SAFE.sub("_", organization) or "default")
        self._max_events = max_events
        self._max_bytes = max_bytes

    def _lock(self) -> FileLock:
        return FileLock(self.folder / ".lock")

    def _segments(self) -> list[Path]:
        return sorted(self.folder.glob("segment-*.jsonl"))

    def append(self, record: BufferedEvent, *, now: float) -> bool:
        """Write one event durably; False when the buffer is full and the event was counted as a gap."""
        ensure_private_dir(self.folder)
        line = record.line().encode("ascii")
        with self._lock():
            self._expire(now)
            segments = self._segments()
            count = sum(_lines(segment) for segment in segments)
            size = sum(segment.stat().st_size for segment in segments)
            if count >= self._max_events or size + len(line) > self._max_bytes:
                self._count_gap(record)
                return False
            target = segments[-1] if segments and _lines(segments[-1]) < SEGMENT_EVENTS else self._next(segments)
            descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            try:
                os.write(descriptor, line)
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
            return True

    def pending(self, *, now: float) -> list[BufferedEvent]:
        """Every buffered event, oldest first."""
        with self._lock():
            self._expire(now)
            records: list[BufferedEvent] = []
            for segment in self._segments():
                for text in segment.read_text(encoding="ascii", errors="replace").splitlines():
                    parsed = BufferedEvent.parse(text)
                    if parsed is not None:
                        records.append(parsed)
            return records

    def acknowledge(self, count: int) -> None:
        """Remove the ``count`` oldest events once the server accepted them."""
        with self._lock():
            remaining = count
            for segment in self._segments():
                if remaining <= 0:
                    break
                lines = segment.read_text(encoding="ascii", errors="replace").splitlines(keepends=True)
                if len(lines) <= remaining:
                    remaining -= len(lines)
                    segment.unlink()
                else:
                    segment.write_text("".join(lines[remaining:]), encoding="ascii")
                    remaining = 0

    def gap(self) -> dict[str, int] | None:
        stored = read_json(self.folder / "gap.json")
        if not stored:
            return None
        return {key: value for key, value in stored.items() if isinstance(value, int)}

    def clear_gap(self) -> None:
        (self.folder / "gap.json").unlink(missing_ok=True)

    def _count_gap(self, record: BufferedEvent) -> None:
        client = record.event.get("client")
        seq = cast(dict[str, object], client).get("seq") if isinstance(client, dict) else None
        gap = self.gap() or {"dropped_events": 0}
        gap["dropped_events"] = gap.get("dropped_events", 0) + 1
        if isinstance(seq, int):
            gap["from_seq"] = min(gap.get("from_seq", seq), seq)
            gap["to_seq"] = max(gap.get("to_seq", seq), seq)
        write_json(self.folder / "gap.json", gap)

    def _expire(self, now: float) -> None:
        """Drop each segment whose newest event is older than 7 days."""
        for segment in self._segments():
            newest = _newest(segment)
            if newest is None or now - newest > MAX_AGE_SECONDS:
                segment.unlink(missing_ok=True)

    def _next(self, segments: list[Path]) -> Path:
        number = int(segments[-1].stem.split("-")[1]) + 1 if segments else 1
        return self.folder / f"segment-{number:08d}.jsonl"


def _newest(segment: Path) -> float | None:
    """The time of the last readable event of a segment."""
    for text in reversed(segment.read_text(encoding="ascii", errors="replace").splitlines()):
        parsed = BufferedEvent.parse(text)
        if parsed is not None:
            return parsed.at
    return None


def _lines(segment: Path) -> int:
    with open(segment, "rb") as handle:
        return sum(1 for _ in handle)
