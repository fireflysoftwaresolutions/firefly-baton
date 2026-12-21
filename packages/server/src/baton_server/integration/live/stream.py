"""The live stream (ADR 0007, contracts/events.md "Live stream", C-BE-17, C-BE-18).

Writing: every journaled fact becomes one live event (a CloudEvent with TypeIDs and ids only, never free text) that
the live event writer inserts as the last statements of the transaction, under the global live lock, so ids follow
commit order. Reading: one LISTEN connection per replica wakes the hub, which reads ``live_events`` after the last
id it saw and fans each event out to the streams whose reader may see it, checked per event.
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import json
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, cast

from baton_protocol.canonical import format_time
from baton_protocol.ids import PREFIXES, encode
from baton_server.journal.application.api import Entry
from baton_server.shared.kernel.errors import RateLimited, Unavailable
from baton_server.shared.kernel.principal import OrgRole, Principal

TYPE_PREFIX = "io.firefly.baton."
SCHEMA_BASE = "https://baton.firefly.dev/schemas/events/"
STREAMS_PER_MEMBER = 5
STREAMS_PER_CONSOLE_SESSION = 2
STREAMS_PER_REPLICA = 500
KEEP_ALIVE_SECONDS = 15
QUEUE_SIZE = 1000
_SUBJECT_PREFIX = {
    "claim": "clm", "session": "ses", "lane": "lan", "activity": "act", "run": "run", "step": "stp", "decision": "dec",
    "message": "msg", "member": "mbr", "device": "dev", "token": "tok", "agent": "agt", "team": "team", "org": "org",
    "project": "prj", "item": "itm", "plan": "pln", "handoff": "hof", "request": "req", "result": "res", "check": "chk",
    "approval": "apr", "lesson": "lsn", "status_block": "sts", "session_log_line": "sll", "chain": "chn",
    "delegation": "dlg", "binding": "bnd", "initiative": "ini", "comment": "cmt", "label": "lbl", "import": "imp",
    "data_request": "dsr", "invitation": "inv", "runner_environment": "rne", "risk": "rsk", "contract": "icn",
}  # fmt: skip
# Facts that concern one member only (their tokens and devices) go to that member and the admins.
_MEMBER_ONLY = ("token.", "device.", "delegation.")


@dataclass(frozen=True, slots=True)
class LiveRow:
    id: int
    org_id: uuid.UUID
    project_id: uuid.UUID | None
    audience: str
    type: str
    event: Mapping[str, Any]
    created_at: dt.datetime


class LiveSource(Protocol):
    """The reading side, implemented in ``shared.persistence.live_source`` on a dedicated connection."""

    def listen(self, channels: Sequence[str]) -> AsyncIterator[tuple[str, str]]: ...
    async def events_after(self, org_id: uuid.UUID, last_id: int, limit: int = 500) -> list[LiveRow]: ...
    async def oldest_id(self, org_id: uuid.UUID) -> int | None: ...


class LiveWriter(Protocol):
    async def append(
        self, org_id: uuid.UUID, project_id: uuid.UUID | None, audience: str, type_: str, event: dict[str, Any]
    ) -> None: ...


def typeid_of(kind: str, value: str | None) -> str | None:
    prefix = _SUBJECT_PREFIX.get(kind)
    if value is None or prefix is None or prefix not in PREFIXES:
        return value
    try:
        return encode(prefix, uuid.UUID(value))
    except ValueError:
        return value


def _typeids(payload: Any) -> Any:
    """UUID strings in a payload become TypeIDs where the key names their kind (``claims`` → ``clm_``)."""
    if isinstance(payload, Mapping):
        converted: dict[str, Any] = {}
        for key, value in cast("Mapping[object, object]", payload).items():
            kind = str(key).rstrip("s")
            if isinstance(value, str) and kind in _SUBJECT_PREFIX:
                converted[str(key)] = typeid_of(kind, value)
            elif isinstance(value, list) and kind in _SUBJECT_PREFIX:
                items = cast("list[object]", value)
                converted[str(key)] = [typeid_of(kind, item) if isinstance(item, str) else item for item in items]
            else:
                converted[str(key)] = _typeids(value)
        return converted
    return payload


def cloud_event(entry: Entry, *, source: str) -> dict[str, Any]:
    """The CloudEvent of a journal entry (ADR 0013): TypeIDs at the edge, ids only, no free text."""
    attribution = {
        key: typeid_of(
            {"member": "member", "agent": "agent", "device": "device", "session": "session", "lane": "lane"}.get(
                key, ""
            ),
            value,
        )
        if isinstance(value, str)
        else value
        for key, value in entry.attribution.canonical().items()
    }
    return {
        "specversion": "1.0",
        "id": encode("jre", entry.id),
        "source": source,
        "type": TYPE_PREFIX + entry.type,
        "subject": f"{entry.subject_type}:{typeid_of(entry.subject_type, entry.subject_id)}",
        "time": format_time(entry.recorded_at),
        "datacontenttype": "application/json",
        "dataschema": f"{SCHEMA_BASE}{entry.type}/v{entry.type_version}.json",
        "batonchain": encode("chn", entry.chain_id),
        "batonseq": entry.seq,
        "batontrust": entry.attribution.trust.value,
        "data": {"payload": _typeids(entry.payload), "attribution": attribution},
    }


def audience_of(entry: Entry) -> str:
    if entry.project_id is not None:
        return f"project:{entry.project_id}"
    if entry.type.startswith(_MEMBER_ONLY) and entry.attribution.member_id is not None:
        return f"member:{entry.attribution.member_id}"
    return "admins:"


class JournalLiveObserver:
    """Journal observer: one live event per entry, written by the live writer before commit."""

    def __init__(self, writer: LiveWriter, *, source_of: Callable[[Entry], str]) -> None:
        self._writer = writer
        self._source_of = source_of

    async def observe(self, entries: Sequence[Entry]) -> None:
        for entry in entries:
            await self._writer.append(
                entry.org_id,
                entry.project_id,
                audience_of(entry),
                entry.type,
                cloud_event(entry, source=self._source_of(entry)),
            )


# Rights at fan-out: may this reader see this project? (evicted on team, grant, role and visibility changes)
type Visibility = Callable[[Principal, uuid.UUID], Awaitable[bool]]


@dataclass(slots=True)
class StreamFilter:
    projects: frozenset[uuid.UUID] = frozenset()
    type_prefixes: tuple[str, ...] = ()
    mine_only: bool = False


@dataclass(eq=False, slots=True)
class Subscriber:
    principal: Principal
    filter: StreamFilter
    queue: asyncio.Queue[LiveRow | None] = field(default_factory=lambda: asyncio.Queue[LiveRow | None](QUEUE_SIZE))
    closed: bool = False


async def may_see(principal: Principal, row: LiveRow, visibility: Visibility) -> bool:
    """Visibility per event (C-BE-17): project events to readers of the project; member events to that member and
    admins; organization events to admins and auditors."""
    if row.org_id != principal.org_id:
        return False
    audience = row.audience
    if audience.startswith("project:"):
        project_id = uuid.UUID(audience.split(":", 1)[1])
        return principal.can_see_project(project_id) and await visibility(principal, project_id)
    if audience.startswith("member:"):
        return audience == f"member:{principal.member_id}" or principal.org_role is OrgRole.ADMIN
    if audience == "admins:":
        return principal.org_role in (OrgRole.ADMIN, OrgRole.AUDITOR)
    return audience == "org:"


def matches(subscriber: Subscriber, row: LiveRow) -> bool:
    wanted = subscriber.filter
    if wanted.projects and row.project_id not in wanted.projects:
        return False
    if wanted.type_prefixes and not row.type.startswith(wanted.type_prefixes):
        return False
    if wanted.mine_only:
        attribution = (
            row.event.get("data", {}).get("attribution", {}) if isinstance(row.event.get("data"), Mapping) else {}
        )
        member = attribution.get("member") if isinstance(attribution, Mapping) else None
        return member == encode("mbr", subscriber.principal.member_id) if subscriber.principal.member_id else False
    return True


class StreamHub:
    """Per-replica fan-out with the stream limits of C-BE-18."""

    def __init__(self, source: LiveSource, visibility: Visibility) -> None:
        self._source = source
        self._visibility = visibility
        self._subscribers: list[Subscriber] = []
        self._last_id: dict[uuid.UUID, int] = {}

    def open(self, principal: Principal, stream_filter: StreamFilter) -> Subscriber:
        if len(self._subscribers) >= STREAMS_PER_REPLICA:
            raise Unavailable("This replica serves 500 streams; retry on another one.", retry_after_seconds=5)
        mine = [
            s
            for s in self._subscribers
            if s.principal.member_id == principal.member_id and s.principal.org_id == principal.org_id
        ]
        if len(mine) >= STREAMS_PER_MEMBER:
            raise RateLimited(30)
        if principal.console_session_id is not None:
            same_console = [s for s in mine if s.principal.console_session_id == principal.console_session_id]
            if len(same_console) >= STREAMS_PER_CONSOLE_SESSION:
                raise RateLimited(30)
        subscriber = Subscriber(principal, stream_filter)
        self._subscribers.append(subscriber)
        return subscriber

    def close(self, subscriber: Subscriber) -> None:
        subscriber.closed = True
        with contextlib.suppress(ValueError):
            self._subscribers.remove(subscriber)

    def close_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        """Token revocation, console logout and member deactivation close the member's streams (C-BE-17)."""
        closing = [s for s in self._subscribers if s.principal.org_id == org_id and s.principal.member_id == member_id]
        for subscriber in closing:
            self.close(subscriber)
            subscriber.queue.put_nowait(None)
        return len(closing)

    async def deliver(self, rows: Sequence[LiveRow]) -> int:
        delivered = 0
        for row in rows:
            self._last_id[row.org_id] = max(self._last_id.get(row.org_id, 0), row.id)
            for subscriber in list(self._subscribers):
                if (
                    subscriber.closed
                    or not matches(subscriber, row)
                    or not await may_see(subscriber.principal, row, self._visibility)
                ):
                    continue
                if subscriber.queue.full():
                    self.close(subscriber)
                    subscriber.queue.put_nowait(None)
                    continue
                subscriber.queue.put_nowait(row)
                delivered += 1
        return delivered

    async def wake(self, payload: str) -> int:
        """A ``baton_live`` notification ``<org>:<id>``: read everything after the last seen id of that organization."""
        org_text, _, _ = payload.partition(":")
        try:
            org_id = uuid.UUID(org_text)
        except ValueError:
            return 0
        rows = await self._source.events_after(org_id, self._last_id.get(org_id, 0))
        return await self.deliver(rows)

    async def replay(self, subscriber: Subscriber, last_event_id: int) -> AsyncIterator[LiveRow | str]:
        """Every later event of the last 2 hours in order, none twice; ``reload`` when the id is older (R10.2)."""
        org_id = subscriber.principal.org_id
        oldest = await self._source.oldest_id(org_id)
        if oldest is not None and last_event_id < oldest - 1:
            yield "reload"
            return
        cursor = last_event_id
        while True:
            rows = await self._source.events_after(org_id, cursor)
            if not rows:
                return
            for row in rows:
                cursor = row.id
                if matches(subscriber, row) and await may_see(subscriber.principal, row, self._visibility):
                    yield row

    async def run(self, channels: Sequence[str] = ("baton_live",)) -> None:
        async for _, payload in self._source.listen(channels):
            await self.wake(payload)


def sse_frame(row: LiveRow) -> str:
    return f"id: {row.id}\nevent: {TYPE_PREFIX}{row.type}\ndata: {json.dumps(row.event, separators=(',', ':'))}\n\n"


RELOAD_FRAME = f"event: {TYPE_PREFIX}stream.reload\ndata: {{}}\n\n"
KEEP_ALIVE_FRAME = ": keep-alive\n\n"
