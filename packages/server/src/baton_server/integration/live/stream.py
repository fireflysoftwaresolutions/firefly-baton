"""The live stream (ADR 0007, contracts/events.md "Live stream", C-BE-17, C-BE-18): what one replica fans out.

Writing: every journaled fact becomes one live event, a CloudEvent with TypeIDs and ids only (never free text),
inserted by the live event writer as the last statements of the transaction under the global live lock, so ids
follow commit order. Reading: the replica's LISTEN connection wakes the hub, which reads ``live_events`` after the
last id it saw of that organization, resolves each event once (attribution names, the texts it carries) and sends
it to every stream whose reader may see it, checked per event and per reader.
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import json
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, cast

from baton_protocol.canonical import format_time
from baton_protocol.ids import InvalidTypeIdError, decode, encode
from baton_server.journal.application.api import Entry
from baton_server.shared.kernel.errors import RateLimited, Unavailable
from baton_server.shared.kernel.ids import SUBJECT_PREFIXES, subject_typeid, uuid7
from baton_server.shared.kernel.principal import OrgRole, Principal
from baton_server.shared.persistence.live import LiveRow

TYPE_PREFIX = "io.firefly.baton."
SCHEMA_BASE = "https://baton.firefly.dev/schemas/events/"
STREAMS_PER_MEMBER = 5
STREAMS_PER_CONSOLE_SESSION = 2
STREAMS_PER_REPLICA = 500
KEEP_ALIVE_SECONDS = 15.0
QUEUE_SIZE = 1000
RIGHTS_TTL_SECONDS = 30.0
REPLAY_BATCH = 500
# Facts that concern one member only (their tokens and devices) go to that member and the admins.
_MEMBER_ONLY = ("token.", "device.", "delegation.")
# Facts whose ``handoff`` member only the handoff's sender, receiver and admins may read (events.md).
_HANDOFF_PRIVATE = ("claim.parked", "handoff.claims_adopted")
_ATTRIBUTION_KINDS = {"member": "member", "agent": "agent", "device": "device", "session": "session", "lane": "lane"}


class LiveSource(Protocol):
    """The reading side: the replica's LISTEN connection and reads of ``live_events`` for one organization."""

    def listen(self, channels: Sequence[str]) -> AsyncIterator[tuple[str, str]]: ...
    def down_for(self) -> float | None:
        """Seconds the LISTEN connection has been down, or None while it listens."""
        ...

    async def events_after(self, org_id: uuid.UUID, last_id: int, limit: int = 500) -> Sequence[LiveRow]: ...
    async def oldest_id(self, org_id: uuid.UUID) -> int | None: ...


def typeid_of(kind: str, value: str | None) -> str | None:
    return subject_typeid(kind, value)


def typeids(payload: Any) -> Any:
    """UUID strings in a payload become TypeIDs where the key names their kind (``claims`` → ``clm_``)."""
    if isinstance(payload, Mapping):
        converted: dict[str, Any] = {}
        for key, value in cast("Mapping[object, object]", payload).items():
            kind = str(key).removesuffix("s")
            if isinstance(value, str) and kind in SUBJECT_PREFIXES:
                converted[str(key)] = typeid_of(kind, value)
            elif isinstance(value, list) and kind in SUBJECT_PREFIXES:
                items = cast("list[object]", value)
                converted[str(key)] = [
                    typeid_of(kind, item) if isinstance(item, str) else typeids(item) for item in items
                ]
            else:
                converted[str(key)] = typeids(value)
        return converted
    if isinstance(payload, list):
        return [typeids(item) for item in cast("list[object]", payload)]
    return payload


def _canonical(value: Any) -> Any:
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, Mapping):
        return {str(k): _canonical(v) for k, v in cast("Mapping[object, object]", value).items()}
    if isinstance(value, list | tuple):
        return [_canonical(item) for item in cast("Sequence[object]", value)]
    return value


def cloud_event(entry: Entry, *, source: str) -> dict[str, Any]:
    """The CloudEvent of a journal entry (ADR 0013): TypeIDs at the edge, ids only, the texts by id; its
    ``batonposition``, the position of the entry's transaction, is set when the live writer writes it at commit."""
    attribution = {
        key: typeid_of(_ATTRIBUTION_KINDS.get(key, ""), value) if isinstance(value, str) else value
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
        "batonposition": None,
        "data": {
            "payload": typeids(_canonical(entry.payload)),
            "attribution": attribution,
            "texts": [{"field": name, "text": encode("txt", text_id)} for name, text_id, _ in entry.text_refs],
        },
    }


LEASE_WARNINGS = {"max_hold_warning": "max_hold", "lease_warning": "lease"}
"""The holder notices that are a ``claim.lease_warning`` live event, and the ``warning`` each names."""


def lease_warning_event(
    *,
    source: str,
    now: dt.datetime,
    claim_id: uuid.UUID,
    warning: str,
    ends_at: dt.datetime | None,
    session_id: uuid.UUID | None,
    member_id: uuid.UUID | None,
) -> dict[str, Any]:
    """``io.firefly.baton.claim.lease_warning``: an event beyond the journal (no chain, sequence or trust), with ids and
    times only; its holder is the attribution's member, so ``member=me`` finds it and the reader sees the name."""
    return {
        "specversion": "1.0",
        "id": encode("lve", uuid7()),
        "source": source,
        "type": TYPE_PREFIX + "claim.lease_warning",
        "subject": f"claim:{encode('clm', claim_id)}",
        "time": format_time(now),
        "datacontenttype": "application/json",
        "dataschema": f"{SCHEMA_BASE}claim.lease_warning/v1.json",
        "batonchain": None,
        "batonseq": None,
        "batontrust": None,
        "batonposition": None,
        "data": {
            "claim": encode("clm", claim_id),
            "warning": warning,
            "ends_at": format_time(ends_at) if ends_at is not None else None,
            "session": encode("ses", session_id) if session_id is not None else None,
            "attribution": {"member": encode("mbr", member_id)} if member_id is not None else {},
            "texts": [],
        },
    }


def audience_of(entry: Entry) -> str:
    if entry.project_id is not None:
        return f"project:{entry.project_id}"
    if entry.type.startswith(_MEMBER_ONLY) and entry.attribution.member_id is not None:
        return f"member:{entry.attribution.member_id}"
    return "admins:"


@dataclass(slots=True)
class StreamFilter:
    projects: frozenset[uuid.UUID] = frozenset()
    type_prefixes: tuple[str, ...] = ()
    mine_only: bool = False


@dataclass(eq=False, slots=True)
class Subscriber:
    principal: Principal
    filter: StreamFilter
    queue: asyncio.Queue[tuple[LiveRow, Mapping[str, Any]] | None] = field(
        default_factory=lambda: asyncio.Queue[tuple[LiveRow, Mapping[str, Any]] | None](QUEUE_SIZE)
    )
    closed: bool = False
    reconnect_elsewhere: bool = False
    """The replica stopped the stream: its last frame tells the reader to reconnect to another one (ADR 0037)."""
    visible: frozenset[uuid.UUID] = frozenset()
    rights_at: float = float("-inf")


type Visibility = Callable[[Principal], Awaitable[frozenset[uuid.UUID]]]
type Enrich = Callable[[uuid.UUID, Sequence[LiveRow]], Awaitable[Mapping[int, Mapping[str, Any]]]]


def may_see(principal: Principal, row: LiveRow, visible: frozenset[uuid.UUID]) -> bool:
    """Visibility per event (C-BE-17): project events to readers of the project; member events to that member and
    admins; organization events to admins and auditors."""
    if row.org_id != principal.org_id:
        return False
    audience = row.audience
    if audience.startswith("project:"):
        project_id = uuid.UUID(audience.split(":", 1)[1])
        return project_id in visible and principal.can_see_project(project_id)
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
        member = subscriber.principal.member_id
        data = row.event.get("data")
        attribution = cast("Mapping[str, Any]", data).get("attribution") if isinstance(data, Mapping) else None
        named = attribution.get("member") if isinstance(attribution, Mapping) else None
        if isinstance(named, Mapping):
            named = cast("Mapping[str, Any]", named).get("id")
        return member is not None and named == encode("mbr", member)
    return True


def for_reader(principal: Principal, row: LiveRow, event: Mapping[str, Any]) -> Mapping[str, Any]:
    """The event as this reader receives it: a parked claim's ``handoff`` only for those who may see the handoff."""
    if row.type not in _HANDOFF_PRIVATE or principal.org_role is OrgRole.ADMIN:
        return event
    data = cast("Mapping[str, Any]", event.get("data") or {})
    payload = dict(cast("Mapping[str, Any]", data.get("payload") or {}))
    parties = {
        payload.get("sender"),
        payload.get("receiver"),
        payload.get("sender_member"),
        payload.get("receiver_member"),
    }
    if principal.member_id is not None and encode("mbr", principal.member_id) in parties:
        return event
    payload.pop("handoff", None)
    return {**event, "data": {**data, "payload": payload}}


@dataclass
class _ReadTurn:
    """An organization's one-read-at-a-time lock and the reads that hold or wait for it."""

    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    reads: int = 0


class StreamHub:
    """Per-replica fan-out with the stream limits of C-BE-18."""

    def __init__(
        self, source: LiveSource, visibility: Visibility, enrich: Enrich, *, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._source = source
        self._visibility = visibility
        self._enrich = enrich
        self._clock = clock
        self._subscribers: list[Subscriber] = []
        self._last_id: dict[uuid.UUID, int] = {}
        self._reading: dict[uuid.UUID, _ReadTurn] = {}
        self._stopping = False

    @property
    def subscribers(self) -> Sequence[Subscriber]:
        return tuple(self._subscribers)

    def organizations(self) -> frozenset[uuid.UUID]:
        """The organizations with an open stream on this replica."""
        return frozenset(s.principal.org_id for s in self._subscribers)

    def open(self, principal: Principal, stream_filter: StreamFilter) -> Subscriber:
        if self._stopping:
            raise Unavailable("This replica is stopping; reconnect to another one.", retry_after_seconds=5)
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

    def _close_where(self, chosen: Callable[[Subscriber], bool]) -> int:
        closing = [s for s in self._subscribers if chosen(s)]
        for subscriber in closing:
            self.close(subscriber)
            with contextlib.suppress(asyncio.QueueFull):
                subscriber.queue.put_nowait(None)
        return len(closing)

    def stop(self) -> int:
        """The replica stops serving streams: every open stream ends as a complete answer after a ``stream.reload``
        event, so its reader reconnects elsewhere (ADR 0037), and a new one answers 503, so the server's graceful
        shutdown never waits on a reader who keeps a stream open."""
        self._stopping = True
        for subscriber in self._subscribers:
            subscriber.reconnect_elsewhere = True
        return self._close_where(lambda _: True)

    def close_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> int:
        """Member deactivation closes the member's streams (C-BE-17)."""
        return self._close_where(lambda s: s.principal.org_id == org_id and s.principal.member_id == member_id)

    def close_token(self, org_id: uuid.UUID, token_id: uuid.UUID) -> int:
        """A revoked token's streams close (``baton_token_revoked``)."""
        return self._close_where(lambda s: s.principal.org_id == org_id and s.principal.token_id == token_id)

    def close_console_session(self, org_id: uuid.UUID, console_session_id: uuid.UUID) -> int:
        """A console logout closes that console session's streams (``baton_console_session_ended``)."""
        return self._close_where(
            lambda s: s.principal.org_id == org_id and s.principal.console_session_id == console_session_id
        )

    async def _rights(self, subscriber: Subscriber) -> frozenset[uuid.UUID]:
        """The reader's visible projects, re-read at most every 30 seconds (team, grant and role changes)."""
        now = self._clock()
        if now - subscriber.rights_at >= RIGHTS_TTL_SECONDS:
            subscriber.visible = await self._visibility(subscriber.principal)
            subscriber.rights_at = now
        return subscriber.visible

    async def deliver(self, org_id: uuid.UUID, rows: Sequence[LiveRow]) -> int:
        """Each row resolved once, then queued for every open stream of the organization that may see it; a stream
        whose queue is full is closed (its reader reconnects with ``Last-Event-ID``)."""
        if not rows:
            return 0
        self._last_id[org_id] = max(self._last_id.get(org_id, 0), max(row.id for row in rows))
        readers = [s for s in self._subscribers if s.principal.org_id == org_id and not s.closed]
        if not readers:
            return 0
        resolved = await self._enrich(org_id, rows)
        delivered = 0
        for row in rows:
            event = resolved.get(row.id, row.event)
            for subscriber in readers:
                if subscriber.closed or not matches(subscriber, row):
                    continue
                if not may_see(subscriber.principal, row, await self._rights(subscriber)):
                    continue
                if subscriber.queue.full():
                    self.close(subscriber)
                    continue
                subscriber.queue.put_nowait((row, for_reader(subscriber.principal, row, event)))
                delivered += 1
        return delivered

    async def wake(self, payload: str) -> int:
        """A ``baton_live`` notification ``<org>:<id>``: read everything after the last seen id of that organization."""
        org_text, _, _ = payload.partition(":")
        try:
            org_id = uuid.UUID(org_text)
        except ValueError:
            return 0
        delivered = 0
        async with self._one_read(org_id):
            while True:
                rows = await self._source.events_after(org_id, self._last_id.get(org_id, 0), REPLAY_BATCH)
                delivered += await self.deliver(org_id, rows) if rows else 0
                if len(rows) < REPLAY_BATCH:
                    return delivered

    @contextlib.asynccontextmanager
    async def _one_read(self, org_id: uuid.UUID) -> AsyncIterator[None]:
        """One read and delivery of an organization at a time: a wake, a catch-up and a poll never read from the same
        last seen id, so none delivers a row another already did. The organization's lock goes with the last read
        that holds or waits for it, so a replica keeps no lock of an organization it no longer reads."""
        turn = self._reading.setdefault(org_id, _ReadTurn())
        turn.reads += 1
        try:
            async with turn.lock:
                yield
        finally:
            turn.reads -= 1
            if not turn.reads:
                del self._reading[org_id]

    async def revoked(self, channel: str, payload: str) -> int:
        """``baton_token_revoked`` and ``baton_console_session_ended`` close the streams they name."""
        org_text, _, target = payload.partition(":")
        try:
            org_id, target_id = uuid.UUID(org_text), uuid.UUID(target)
        except ValueError:
            return 0
        if channel == "baton_token_revoked":
            return self.close_token(org_id, target_id)
        return self.close_console_session(org_id, target_id)

    async def catch_up(self) -> int:
        """After a lost LISTEN connection notifications may be missing: re-read every organization with an open
        stream from its last seen id."""
        delivered = 0
        for org_id in sorted(self.organizations()):
            delivered += await self.wake(f"{org_id}:0")
        return delivered

    async def poll_once(self) -> int:
        """While the LISTEN connection is down nothing wakes the hub: each poll (once a second) reads every
        organization with an open stream from its last seen id, as ``catch_up`` does; while it listens, nothing."""
        if self._source.down_for() is None:
            return 0
        return await self.catch_up()

    async def replay(
        self, subscriber: Subscriber, last_event_id: int
    ) -> AsyncIterator[tuple[LiveRow, Mapping[str, Any]] | str]:
        """Every later event of the last 2 hours in order, none twice; ``reload`` when the id is older (R10.2)."""
        org_id = subscriber.principal.org_id
        oldest = await self._source.oldest_id(org_id)
        if oldest is not None and last_event_id < oldest - 1:
            yield "reload"
            return
        cursor = last_event_id
        while True:
            rows = await self._source.events_after(org_id, cursor, REPLAY_BATCH)
            if not rows:
                return
            resolved = await self._enrich(org_id, rows)
            for row in rows:
                cursor = row.id
                visible = await self._rights(subscriber)
                if matches(subscriber, row) and may_see(subscriber.principal, row, visible):
                    yield row, for_reader(subscriber.principal, row, resolved.get(row.id, row.event))
            if len(rows) < REPLAY_BATCH:
                return

    def last_id(self, org_id: uuid.UUID) -> int:
        return self._last_id.get(org_id, 0)


def parse_last_event_id(value: str | None) -> int | None:
    if value is None or not value.strip().isdigit():
        return None
    return int(value.strip())


def project_filter(values: Sequence[str]) -> frozenset[uuid.UUID]:
    """``project`` query parameters (repeatable); one that is not a ``prj_`` id filters nothing in."""
    found: set[uuid.UUID] = set()
    for value in values:
        try:
            found.add(decode(value, "prj"))
        except InvalidTypeIdError:
            found.add(uuid.UUID(int=0))
    return frozenset(found)


def sse_frame(row: LiveRow, event: Mapping[str, Any]) -> str:
    return f"id: {row.id}\nevent: {TYPE_PREFIX}{row.type}\ndata: {json.dumps(event, separators=(',', ':'))}\n\n"


RELOAD_FRAME = f"event: {TYPE_PREFIX}stream.reload\ndata: {{}}\n\n"
KEEP_ALIVE_FRAME = ": keep-alive\n\n"
