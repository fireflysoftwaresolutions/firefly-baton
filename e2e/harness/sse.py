"""A live stream reader for ``GET /v1/stream`` (contracts/events.md, "Live stream").

It reads the server-sent events in a background thread as a console would, keeps every event in order, and lets a
scenario wait for the one it expects within the criterion's bound. Reconnecting with ``Last-Event-ID`` is a new
``EventStream`` with ``last_event_id`` set.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from types import TracebackType
from typing import Any, Self

import httpx

from e2e.harness.errors import FeatureMissingError

EVENT_PREFIX = "io.firefly.baton."


@dataclass(frozen=True)
class ServerEvent:
    id: str | None
    event: str | None
    data: str

    @property
    def type(self) -> str:
        """The catalog type without the CloudEvents prefix: ``claim.granted``."""
        name = self.event or ""
        return name.removeprefix(EVENT_PREFIX)

    def json(self) -> dict[str, Any]:
        loaded: dict[str, Any] = json.loads(self.data)
        return loaded


def parse_events(lines: Iterable[str]) -> Iterator[ServerEvent | None]:
    """Server-sent events from lines, as the HTML standard reads them; a comment line yields ``None``."""
    event_id: str | None = None
    name: str | None = None
    data: list[str] = []
    for line in lines:
        if line == "":
            if data:
                yield ServerEvent(event_id, name, "\n".join(data))
            name, data = None, []  # the last event id persists across events, as the standard says
            continue
        if line.startswith(":"):
            yield None
            continue
        field, _, value = line.partition(":")
        value = value.removeprefix(" ")
        if field == "data":
            data.append(value)
        elif field == "event":
            name = value
        elif field == "id" and "\0" not in value:
            event_id = value
    if data:
        yield ServerEvent(event_id, name, "\n".join(data))


class EventStream:
    def __init__(
        self,
        base_url: str,
        *,
        token: str | None = None,
        params: Mapping[str, str | list[str]] | None = None,
        last_event_id: str | None = None,
        path: str = "/v1/stream",
        connect_seconds: float = 10.0,
    ) -> None:
        headers = {"Accept": "text/event-stream"}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        if last_event_id is not None:
            headers["Last-Event-ID"] = last_event_id
        self._request = (base_url.rstrip("/") + path, headers, dict(params or {}))
        self._connect_seconds = connect_seconds
        self._events: list[ServerEvent] = []
        self._changed = threading.Condition()
        self._opened = threading.Event()
        self._stop = threading.Event()
        self.status_code: int | None = None
        self.headers: httpx.Headers | None = None
        self.body: str = ""
        self.comments = 0
        self.closed_by_server = False
        self._thread = threading.Thread(target=self._read, name="event-stream", daemon=True)

    def start(self) -> Self:
        self._thread.start()
        if not self._opened.wait(self._connect_seconds):
            raise AssertionError(f"the live stream did not answer within {self._connect_seconds:g} s")
        if self.status_code in {404, 405, 501} and "problem+json" not in (self.headers or {}).get("content-type", ""):
            raise FeatureMissingError("streamEvents (GET /v1/stream) is not served yet")
        return self

    def _read(self) -> None:
        url, headers, params = self._request
        try:
            with (
                httpx.Client(timeout=httpx.Timeout(10.0, read=None)) as client,
                client.stream("GET", url, headers=headers, params=params) as response,
            ):
                self.status_code, self.headers = response.status_code, response.headers
                if response.status_code != 200:
                    self.body = response.read().decode("utf-8", errors="replace")
                    self._opened.set()
                    return
                self._opened.set()
                for item in parse_events(self._lines(response)):
                    with self._changed:
                        if item is None:
                            self.comments += 1
                        else:
                            self._events.append(item)
                        self._changed.notify_all()
                self.closed_by_server = not self._stop.is_set()
        except httpx.HTTPError:
            self.closed_by_server = not self._stop.is_set()
        finally:
            self._opened.set()
            with self._changed:
                self._changed.notify_all()

    def _lines(self, response: httpx.Response) -> Iterator[str]:
        for line in response.iter_lines():
            if self._stop.is_set():
                return
            yield line

    @property
    def events(self) -> list[ServerEvent]:
        with self._changed:
            return list(self._events)

    def wait_for(self, predicate: Callable[[ServerEvent], bool], *, timeout: float, what: str) -> ServerEvent:
        """The first event (already received or still to come) for which ``predicate`` holds."""
        with self._changed:
            found = self._changed.wait_for(
                lambda: (
                    next((event for event in self._events if predicate(event)), None)
                    or self.closed_by_server
                    or not self._thread.is_alive()
                ),
                timeout=timeout,
            )
            match = next((event for event in self._events if predicate(event)), None)
        if match is None:
            seen = ", ".join(event.type for event in self.events[-10:]) or "none"
            state = "the stream closed" if found else f"not within {timeout:g} s"
            raise AssertionError(f"{what}: {state}; last events: {seen}")
        return match

    def close(self) -> None:
        self._stop.set()

    def __enter__(self) -> Self:
        return self.start()

    def __exit__(
        self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None
    ) -> None:
        self.close()
