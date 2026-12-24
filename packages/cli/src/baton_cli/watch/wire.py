"""Sending observations to baton, and failing open when it is unreachable (ADR 0039 decisions 4 and 6; R47.3, R47.4).

Observations wait in a queue, never in the save: :meth:`Sender.submit` returns at once, and a newer look at a file
takes the place of one still waiting, so baton records the file once with its newest facts. :meth:`Sender.flush`
sends at most one batch of at most 500 every 2 seconds to ``POST /v1/watch/events`` with the device token, and shows
each conflict of the answer as a desktop notification with the text baton wrote for it (a fixed template with
sanitized names), cleaned of control characters and cut to 200 characters; the same warning for one file at most
every 10 minutes, so an editor that saves every few minutes is told once while every save is still recorded. With
``BATON_WATCH_NOTIFY_FILE`` set to an absolute path, each notification is also written there as one JSON line: the
time, its kind, the text and, for a conflict, the file's path, the claim and how the save was attributed; never the
file's content. A test harness or a script reads it where no person sees the desktop. The file is its owner's only
(``0600``, a file made before included) and is never written through a link at its name, and only when it is a
regular file: a named pipe at that name neither stops the watcher nor gets a line, and neither does a device.

A batch baton refuses names the observations it refused (422): those are dropped, the rest is sent again at once, five
rounds at most; what is still unsent then waits for the next batch with its index change kept back.

When baton is unreachable the device's outage window applies (the hooks share it): the network is skipped for 30
seconds after a failure, the watcher says "baton unreachable: working uncoordinated" once, and observations go to the
device's outage buffer (``buffer/<org id>/watch/``, the hooks' format and limits) flagged ``outage``. When baton
answers again the buffer is sent first, in ``client_seq`` order, then the live queue. An observation the full buffer
cannot keep is dropped without its index change, so the next sweep records the file again.
"""

from __future__ import annotations

import json
import os
import stat
import time
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from itertools import islice
from pathlib import Path
from typing import Any, cast

from baton_cli.hook.buffer import MAX_BYTES, MAX_EVENTS, BufferedEvent, OutageBuffer
from baton_cli.hook.debug import debug
from baton_cli.hook.files import read_json, write_json
from baton_cli.hook.outage import OutageWindow
from baton_cli.watch.observe import Observed

UNCOORDINATED_TEXT = "baton unreachable: working uncoordinated"
REFUSED_TEXT = "baton refused this device's token: run baton login, then baton watch keeps reporting"
MAX_BATCH = 500
REFUSED_RETRIES = 5
EVERY_SECONDS = 2.0
WARN_EVERY_SECONDS = 600.0
MAX_NOTIFICATION = 200
STATUS_FILE = Path("watch") / "status.json"
NOTIFY_FILE = "BATON_WATCH_NOTIFY_FILE"
SINK_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
"""The notify file's open: append, created when missing, never through a link at its own name, and never waiting for
a reader when a named pipe is at that name (it fails at once instead)."""
NOT_A_FILE = f"{NOTIFY_FILE} is not a regular file (a named pipe, a device or a socket): {{path}} is left alone"
_OUTAGE_STATUSES = frozenset({401, 408, 429, 500, 502, 503, 504})
_NOTHING_RECORDED: dict[str, Any] = {"accepted": 0, "duplicates": 0, "conflicts": [], "ignored": []}


class WatchBuffer(OutageBuffer):
    """The device's outage buffer for watch observations: its own segments beside the hooks' events, so neither
    replay ever sends the other's records, with the same durability and limits (NFR-9)."""

    def __init__(
        self, data: Path, organization: str, *, max_events: int = MAX_EVENTS, max_bytes: int = MAX_BYTES
    ) -> None:
        super().__init__(data, organization, max_events=max_events, max_bytes=max_bytes)
        self.folder = self.folder / "watch"


def clean_notification(text: str) -> str:
    """Text for the desktop: no control or format characters (bidirectional overrides among them), one line, and at
    most 200 characters (ADR 0039 threats: notifications)."""
    kept: list[str] = []
    for character in text:
        category = unicodedata.category(character)
        if character in "\n\r\t":
            kept.append(" ")
        elif category not in ("Cc", "Cf", "Cs", "Co", "Cn"):
            kept.append(character)
    line = " ".join("".join(kept).split())
    return line if len(line) <= MAX_NOTIFICATION else line[: MAX_NOTIFICATION - 1] + "…"


@dataclass(frozen=True, slots=True)
class _Posted:
    """What became of a batch: baton's answer (None when it is unreachable), and the positions of the observations
    it neither recorded nor refused, which wait for the next batch."""

    answer: dict[str, Any] | None
    unsent: frozenset[int]


class Sender:
    """The observations of one baton server's folders, on their way to it."""

    def __init__(
        self,
        data: Path,
        origin: str,
        organization: str,
        *,
        environment: Mapping[str, str],
        notify: Callable[[str], None],
        clock: Callable[[], float] = time.time,
        buffer: WatchBuffer | None = None,
    ) -> None:
        self.data = data
        self.origin = origin
        self._environment = dict(environment)
        self._notify = notify
        self._clock = clock
        self.buffer = buffer or WatchBuffer(data, organization)
        self.window = OutageWindow(data, origin)
        self._pending: dict[tuple[str, str], Observed] = {}
        self._sink = self._notify_file()
        self._last_sent = float("-inf")
        self._said_uncoordinated = False
        self._said_refused = False
        self._warned: dict[tuple[str, str], float] = {}

    def submit(self, observed: list[Observed]) -> None:
        """Queue observations, a newer look at a file in place of one still waiting; this never waits for baton."""
        for item in observed:
            key = _key(item)
            self._pending.pop(key, None)  # the newer one goes last, which keeps the queue in client_seq order
            self._pending[key] = item

    @property
    def queue(self) -> list[Observed]:
        """What waits to be sent, oldest first."""
        return list(self._pending.values())

    @property
    def idle(self) -> bool:
        return not self._pending

    def flush(self) -> None:
        """Send at most one batch, if 2 seconds passed since the last one; buffer the queue while baton is away."""
        now = self._clock()
        if now - self._last_sent < EVERY_SECONDS:
            return
        state = self.window.state(now=now)
        if state == "skip":
            self._buffer_queue(now)
            return
        pending = self.buffer.pending(now=now)
        if not pending and not self._pending:
            return
        self._last_sent = now
        if pending:
            self._replay(pending[:MAX_BATCH], now)
        else:
            self._send_live(now)

    # Sending ----------------------------------------------------------------------------------------------

    def _replay(self, records: list[BufferedEvent], now: float) -> None:
        observations = [record.event for record in records]
        posted = self._post(observations, now)
        # The buffer lets go of its oldest records only: those before the first unsent one were recorded or refused.
        settled = min(posted.unsent, default=len(records))
        if settled:
            self.buffer.acknowledge(settled)
        if posted.answer is None:
            self._buffer_queue(now)
            return
        self.buffer.clear_gap()
        self._show(posted.answer, observations, now)

    def _send_live(self, now: float) -> None:
        batch = list(islice(self._pending.values(), MAX_BATCH))
        for item in batch:
            del self._pending[_key(item)]
        observations = [item.observation for item in batch]
        posted = self._post(observations, now)
        for position, item in enumerate(batch):
            if position not in posted.unsent:
                item.commit()  # recorded, or refused and dropped: either way not observed again
        self._requeue([item for position, item in enumerate(batch) if position in posted.unsent])
        if posted.answer is None:
            self._buffer_queue(now)
            return
        self._show(posted.answer, observations, now)

    def _requeue(self, items: list[Observed]) -> None:
        """Put ``items`` back at the head of the queue, unless a newer look at the same file waits already."""
        front = {_key(item): item for item in items if _key(item) not in self._pending}
        self._pending = {**front, **self._pending}

    def _post(self, observations: list[dict[str, Any]], now: float) -> _Posted:
        """Baton's answer, or None when it is unreachable (the outage begins, or goes on), and what is unsent.

        A refused batch records nothing, and baton names the observation it refused (``/observations/<i>/…``): that
        one is dropped, with a line in the log, and the rest is sent again at once, five rounds at most. What is
        left after them is unsent, never taken for recorded."""
        remaining = list(range(len(observations)))
        for _ in range(REFUSED_RETRIES):
            answer = self._post_once([observations[index] for index in remaining], now)
            if answer is None:
                return _Posted(None, frozenset(remaining))
            if not isinstance(answer, set):
                return _Posted(answer, frozenset())
            self._log(f"baton refused {len(answer)} of {len(remaining)} observations; sending the others")
            remaining = [index for position, index in enumerate(remaining) if position not in answer]
            if not remaining:
                break
        return _Posted(dict(_NOTHING_RECORDED), frozenset(remaining))

    def _post_once(self, observations: list[dict[str, Any]], now: float) -> dict[str, Any] | set[int] | None:
        """The answer; the indices of the observations baton refused; or None when baton is unreachable."""
        from baton_cli.context import CommandError
        from baton_sdk import BatonError, BatonProblemError, BatonUnavailableError

        try:
            with self._client() as client:
                answer = client.post_watch_events(cast(Any, {"observations": observations}))
        except CommandError as error:  # signed out of this server: keep the records for after the next login
            if not self._said_refused:
                self._said_refused = True
                self._tell(clean_notification(f"baton watch: {error}"), "signed_out", now)
            self.window.failed(now=now)
            return None
        except BatonUnavailableError as error:
            debug(self._environment, f"watch: baton unreachable ({error})")
            self._outage(now)
            return None
        except BatonProblemError as problem:
            if problem.status in _OUTAGE_STATUSES:
                if problem.status == 401 and not self._said_refused:
                    self._said_refused = True
                    self._tell(REFUSED_TEXT, "signed_out", now)
                self._outage(now)
                return None
            refused = _refused_indices(problem, len(observations))
            if refused:
                return refused
            # A batch baton refuses as a whole (a source the member may no longer report, a project archived) would
            # be refused again: it is not kept, and the refusal is in the log.
            self._log(f"baton refused {len(observations)} observations ({problem.status} {problem.slug}): "
                      f"{problem.detail or problem.title}")  # fmt: skip
            return dict(_NOTHING_RECORDED)
        except BatonError as error:
            self._log(f"baton watch could not send: {error}")
            self._outage(now)
            return None
        self.window.recovered()
        self._said_uncoordinated = self._said_refused = False
        self._record(len(observations), answer, now)
        return cast(dict[str, Any], answer)

    def _client(self) -> Any:
        import httpx

        from baton_cli.watch.device import device_token
        from baton_sdk import BatonClient
        from baton_sdk.transport import RetryPolicy

        token = device_token(self.data, self.origin, self._environment)
        # One attempt with short waits: the next flush is the retry, and nothing waits on the watcher.
        return BatonClient(self.origin, token, timeout=httpx.Timeout(5.0, connect=2.0), retry=RetryPolicy(attempts=1))

    # Outage and the buffer --------------------------------------------------------------------------------

    def _outage(self, now: float) -> None:
        self.window.failed(now=now)
        if not self._said_uncoordinated:
            self._said_uncoordinated = True
            self._tell(UNCOORDINATED_TEXT, "uncoordinated", now)
            self._log(UNCOORDINATED_TEXT)

    def _buffer_queue(self, now: float) -> None:
        """Keep the queue in the outage buffer, in order; what the full buffer refuses keeps no index change."""
        queued, self._pending = list(self._pending.values()), {}
        for item in queued:
            observation: dict[str, object] = {**item.observation, "outage": True}
            if self.buffer.append(BufferedEvent("watch", None, observation, now), now=now):
                item.commit()

    # Answers ----------------------------------------------------------------------------------------------

    def _show(self, answer: Mapping[str, Any], sent: list[dict[str, Any]], now: float) -> None:
        by_sequence = {observation.get("client_seq"): observation for observation in sent}
        for conflict in cast(list[dict[str, Any]], answer.get("conflicts") or []):
            text = clean_notification(str(conflict.get("notification") or ""))
            key = (str(conflict.get("path")), text)
            last = self._warned.get(key)
            if not text or (last is not None and now - last < WARN_EVERY_SECONDS):
                continue
            self._warned[key] = now
            observed = by_sequence.get(conflict.get("client_seq"), {})
            claim = _mapping(conflict.get("conflict")).get("claim")
            self._tell(
                text,
                "conflict",
                now,
                source=observed.get("source"),
                path=conflict.get("path"),
                client_seq=conflict.get("client_seq"),
                claim=claim,
                signal=observed.get("signal"),
                session=observed.get("session"),
            )

    def _tell(self, text: str, kind: str, now: float, **details: object) -> None:
        """Show ``text`` on the desktop and, with ``BATON_WATCH_NOTIFY_FILE``, write it there as one JSON line."""
        self._notify(text)
        if self._sink is None:
            return
        line: dict[str, object] = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)), "kind": kind,
                                   "text": text}  # fmt: skip
        line.update((name, value) for name, value in details.items() if value is not None)
        encoded = (json.dumps(line, ensure_ascii=False) + "\n").encode("utf-8")
        try:
            descriptor = os.open(self._sink, SINK_FLAGS, 0o600)  # a link in its place is refused (ELOOP)
            try:
                if not stat.S_ISREG(os.fstat(descriptor).st_mode):  # whatever reads a pipe would get the lines
                    self._log(NOT_A_FILE.format(path=self._sink))
                    return
                if os.name == "posix":
                    os.fchmod(descriptor, 0o600)  # a file made before keeps its own mode on open: owner only, now
                os.write(descriptor, encoded)  # one write of one line: lines never interleave
            finally:
                os.close(descriptor)
        except OSError as error:
            self._log(f"could not write the notification to {NOTIFY_FILE} ({error})")

    def _notify_file(self) -> Path | None:
        given = self._environment.get(NOTIFY_FILE, "").strip()
        if not given:
            return None
        path = Path(given).expanduser()
        if not path.is_absolute():
            self._log(f"{NOTIFY_FILE} must be an absolute path; {given} is left alone")
            return None
        return path

    def _record(self, count: int, answer: Mapping[str, Any], now: float) -> None:
        status = read_json(self.data / STATUS_FILE) or {}
        last = {
            "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
            "observations": count,
            "accepted": answer.get("accepted", 0),
            "conflicts": len(cast(list[object], answer.get("conflicts") or [])),
        }
        batches = {**_mapping(status.get("last_batch")), self.origin: last}
        write_json(self.data / STATUS_FILE, {**status, "last_batch": batches})

    def _log(self, text: str) -> None:
        import sys

        sys.stderr.write(f"baton watch: {text}\n")
        sys.stderr.flush()


def _refused_indices(problem: Any, count: int) -> set[int]:
    """The observations a 422 names by pointer (``/observations/3/path``), within the batch's ``count``."""
    if problem.status != 422:
        return set()
    found: set[int] = set()
    for error in cast(list[object], problem.problem.get("errors") or []):
        pointer = str(cast(dict[str, object], error).get("pointer", "")) if isinstance(error, dict) else ""
        parts = pointer.split("/")
        if len(parts) >= 3 and parts[1] == "observations" and parts[2].isdigit() and int(parts[2]) < count:
            found.add(int(parts[2]))
    return found


def _key(item: Observed) -> tuple[str, str]:
    """One file of one folder: a newer look at it takes the place of an older one still waiting."""
    return str(item.observation.get("source")), str(item.observation.get("path"))


def _mapping(value: object) -> dict[str, object]:
    return cast(dict[str, object], value) if isinstance(value, dict) else {}
