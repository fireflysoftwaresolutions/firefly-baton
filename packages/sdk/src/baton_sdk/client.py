"""The typed HTTP client of the firefly baton REST API (contracts/openapi.yaml, ADR 0014).

:class:`BatonClient` has one method per operation (:mod:`baton_sdk.operations`, generated from the contract), each
taking and returning the generated :mod:`baton_sdk.models`, over :class:`baton_sdk.transport.Transport`: idempotent
mutations, retries, timeouts, problem details and no redirects. The few methods written here are the ones a
generated call cannot express: polling the device grant, following every page of a list, and reading the journal
export and the live event stream as they arrive.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast

from baton_sdk.models import DeviceTokenResponse, OAuthError, ReplayBatch, ReplayResult
from baton_sdk.operations import Operations
from baton_sdk.transport import (
    DEFAULT_TIMEOUT,
    USER_AGENT,
    AnswerPosition,
    BatonError,
    BatonProblemError,
    BatonUnavailableError,
    RetryPolicy,
)

__all__ = [
    "DEFAULT_TIMEOUT",
    "USER_AGENT",
    "AnswerPosition",
    "BatonClient",
    "BatonError",
    "BatonProblemError",
    "BatonUnavailableError",
    "LiveEvent",
    "RetryPolicy",
]


@dataclass(frozen=True, slots=True)
class LiveEvent:
    """One server-sent event of the live stream (contracts/events.md): its id, type and CloudEvents data."""

    id: str | None
    event: str
    data: Any


class BatonClient(Operations):
    """One server origin and one token; use it as a context manager or call :meth:`close`."""

    def iterate(self, page: Callable[..., Mapping[str, Any]], **filters: Any) -> Iterator[Any]:
        """Every item of a paged list operation, following ``next_cursor``; a cursor the server already gave ends
        the walk with :class:`BatonError` instead of reading the same pages forever."""
        cursor: str | None = None
        seen: set[str] = set()
        while True:
            answer = page(cursor=cursor, **filters)
            yield from answer.get("items", [])
            cursor = answer.get("next_cursor")
            if not cursor:
                return
            if cursor in seen:
                raise BatonError("baton repeated a page cursor, so the list cannot be read to its end")
            seen.add(cursor)

    def poll_device_token(self, device_code: str) -> DeviceTokenResponse | OAuthError:
        """The token once approved; while pending, the RFC 8628 error (``authorization_pending``, ``slow_down``…)."""
        form = {
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "device_code": device_code,
            "client_id": "baton-cli",
        }
        response = self.request(
            "POST", "/v1/auth/device/token", form=form, expect_problem=frozenset({400}), authenticated=False
        )
        return cast(DeviceTokenResponse | OAuthError, response.json())

    def replay(self, batch: ReplayBatch) -> ReplayResult:
        """Send events buffered during an outage (``replaySession``)."""
        return self.replay_session(batch)

    def export_journal(
        self,
        *,
        chain: str,
        from_seq: int | None = None,
        to_seq: int | None = None,
        from_: str | None = None,
        to: str | None = None,
    ) -> Iterator[str]:
        """A chain's entries and checkpoints as JSON lines, read as they arrive (``GET /v1/journal/export``)."""
        params = {"chain": chain, "from_seq": from_seq, "to_seq": to_seq, "from": from_, "to": to}
        with self.stream("GET", "/v1/journal/export", params=params, read_timeout=60.0) as response:
            for line in response.iter_lines():
                if line:
                    yield line

    def stream_events(
        self,
        *,
        project: Sequence[str] | None = None,
        types: str | None = None,
        member: str | None = None,
        last_event_id: str | None = None,
    ) -> Iterator[LiveEvent]:
        """The live events, as the server sends them, until the caller stops reading (``GET /v1/stream``)."""
        params = {"project": project, "types": types, "member": member}
        headers = {"Accept": "text/event-stream", "Last-Event-ID": last_event_id}
        with self.stream("GET", "/v1/stream", params=params, headers=headers, read_timeout=None) as response:
            yield from _server_sent_events(response.iter_lines())


def _server_sent_events(lines: Iterator[str]) -> Iterator[LiveEvent]:
    """Parse ``text/event-stream`` lines (the WHATWG format): fields until a blank line make one event."""
    event_id: str | None = None
    kind = "message"
    data: list[str] = []
    for line in lines:
        if not line:
            if data:
                text = "\n".join(data)
                try:
                    value: Any = json.loads(text)
                except ValueError:
                    value = text
                yield LiveEvent(event_id, kind, value)
            kind, data = "message", []
            continue
        if line.startswith(":"):
            continue
        field, _, value = line.partition(":")
        value = value[1:] if value.startswith(" ") else value
        if field == "data":
            data.append(value)
        elif field == "event":
            kind = value
        elif field == "id":
            event_id = value
