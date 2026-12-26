"""The live stream: CloudEvents of journal entries, visibility per event and per reader, stream limits, closing on
revocation, ordered replay with reload, and the frames a stream sends (ADR 0007, C-BE-17, C-BE-18, R10.2)."""

import asyncio
import datetime as dt
import uuid
from collections.abc import AsyncIterator, Mapping, Sequence
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.identity.domain.events import MemberDeactivated, MemberDeactivatedWithoutHandoff
from baton_server.integration.live.components import LiveFanOut
from baton_server.integration.live.controller import events
from baton_server.integration.live.stream import (
    RELOAD_FRAME,
    RIGHTS_TTL_SECONDS,
    StreamFilter,
    StreamHub,
    audience_of,
    cloud_event,
    project_filter,
    sse_frame,
)
from baton_server.journal.domain.entries import ChainHead, Entry, seal
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.errors import RateLimited, Unavailable
from baton_server.shared.kernel.events import EntryDraft, TextField
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, Scope, Surface
from baton_server.shared.persistence.live import LiveRow

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
OTHER_ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e70")
PROJECT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-bbbbbbbbbbbb")
SECRET_PROJECT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-cccccccccccc")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")
BEN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000beef")
START = dt.datetime(2026, 12, 21, 10, 0, tzinfo=dt.UTC)


def entry(project: uuid.UUID | None = PROJECT, type_: str = "claim.granted") -> Entry:
    draft = EntryDraft(
        type_,
        "claim",
        uuid.UUID(int=9),
        {"mode": "exclusive", "listed": [str(uuid.UUID(int=3))], "session": uuid.UUID(int=4)},
        (TextField("reason", "secret reason", ANA),),
    )
    return seal(
        head=ChainHead(uuid.UUID(int=5), 0, "0" * 64),
        org_id=ORG,
        entry_id=uuid.UUID(int=11),
        event=draft,
        recorded_at=START,
        project_id=project,
        attribution=Attribution(org_id=ORG, trust=TrustLevel.DEVICE_HOOK, member_id=ANA),
        text_ids=[uuid.UUID(int=12)],
    )


def test_a_cloud_event_carries_typeids_and_the_text_by_id_never_its_words() -> None:
    event = cloud_event(entry(), source="/orgs/acme/projects/acme/payments")
    assert event["type"] == "io.firefly.baton.claim.granted"
    assert event["id"] == encode("jre", uuid.UUID(int=11))
    assert event["subject"] == f"claim:{encode('clm', uuid.UUID(int=9))}"
    assert event["batonchain"] == encode("chn", uuid.UUID(int=5))
    assert event["data"]["attribution"]["member"] == encode("mbr", ANA)
    assert event["data"]["payload"]["session"] == encode("ses", uuid.UUID(int=4))
    assert event["data"]["texts"] == [{"field": "reason", "text": encode("txt", uuid.UUID(int=12))}]
    assert "secret reason" not in str(event)


def test_audiences() -> None:
    assert audience_of(entry()) == f"project:{PROJECT}"
    assert audience_of(entry(None, "token.revoked")) == f"member:{ANA}"
    assert audience_of(entry(None, "org.settings_changed")) == "admins:"


class Source:
    def __init__(self, rows: Sequence[LiveRow]) -> None:
        self.rows = list(rows)
        self.reads = 0

    async def listen(self, channels: Sequence[str]) -> AsyncIterator[tuple[str, str]]:
        for row in self.rows:
            yield ("baton_live", f"{row.org_id}:{row.id}")

    async def events_after(self, org_id: uuid.UUID, last_id: int, limit: int = 500) -> list[LiveRow]:
        self.reads += 1
        return [row for row in self.rows if row.org_id == org_id and row.id > last_id][:limit]

    async def oldest_id(self, org_id: uuid.UUID) -> int | None:
        return min((row.id for row in self.rows if row.org_id == org_id), default=None)

    def down_for(self) -> float | None:
        return self.down

    down: float | None = None


def row(
    live_id: int, audience: str, project: uuid.UUID | None = PROJECT, type_: str = "claim.granted", **data: Any
) -> LiveRow:
    return LiveRow(live_id, ORG, project, audience, type_, {"data": {"attribution": {}, **data}}, START)


def reader(
    member: uuid.UUID = ANA,
    role: OrgRole = OrgRole.MEMBER,
    console: uuid.UUID | None = None,
    token: uuid.UUID | None = None,
) -> Principal:
    return Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ}),
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=member,
        org_role=role,
        console_session_id=console,
        token_id=token,
    )


class Rights:
    """Who sees which projects; counts each read, so the 30-second cache can be checked."""

    def __init__(self) -> None:
        self.projects: dict[uuid.UUID | None, frozenset[uuid.UUID]] = {}
        self.reads = 0

    async def __call__(self, principal: Principal) -> frozenset[uuid.UUID]:
        self.reads += 1
        return self.projects.get(principal.member_id, frozenset({PROJECT}))


async def resolved(org_id: uuid.UUID, rows: Sequence[LiveRow]) -> Mapping[int, Mapping[str, Any]]:
    return {r.id: {**r.event, "resolved": True} for r in rows}


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def hub(*rows: LiveRow, rights: Rights | None = None, clock: Clock | None = None) -> StreamHub:
    return StreamHub(Source(rows), rights or Rights(), resolved, clock=clock or Clock())


def drained(subscriber: Any) -> list[int]:
    found: list[int] = []
    while not subscriber.queue.empty():
        item = subscriber.queue.get_nowait()
        if item is not None:
            found.append(item[0].id)
    return found


async def test_each_event_reaches_only_readers_who_may_see_it_and_is_resolved_once() -> None:
    streams = hub()
    member = streams.open(reader(), StreamFilter())
    admin = streams.open(reader(BEN, OrgRole.ADMIN), StreamFilter())
    rows = [
        row(1, f"project:{PROJECT}"),
        row(2, f"project:{SECRET_PROJECT}", SECRET_PROJECT),
        row(3, f"member:{ANA}", None, "token.revoked"),
        row(4, f"member:{BEN}", None, "token.revoked"),
        row(5, "admins:", None, "org.settings_changed"),
        LiveRow(6, OTHER_ORG, PROJECT, f"project:{PROJECT}", "claim.granted", {}, START),
    ]
    await streams.deliver(ORG, rows[:5])
    await streams.deliver(OTHER_ORG, rows[5:])
    assert drained(member) == [1, 3]
    items = []
    while not admin.queue.empty():
        items.append(admin.queue.get_nowait())
    assert [item[0].id for item in items if item] == [1, 3, 4, 5]
    assert all(item[1]["resolved"] for item in items if item)


async def test_filters_by_project_type_prefix_and_the_readers_own_events() -> None:
    streams = hub()
    by_type = streams.open(reader(), StreamFilter(type_prefixes=("handoff.",)))
    by_project = streams.open(reader(), StreamFilter(projects=frozenset({uuid.UUID(int=99)})))
    mine = streams.open(reader(), StreamFilter(mine_only=True))
    await streams.deliver(
        ORG,
        [
            row(1, f"project:{PROJECT}", type_="claim.granted"),
            row(2, f"project:{PROJECT}", type_="handoff.accepted", attribution={"member": encode("mbr", BEN)}),
            row(3, f"project:{PROJECT}", attribution={"member": encode("mbr", ANA)}),
        ],
    )
    assert drained(by_type) == [2]
    assert drained(by_project) == []
    assert drained(mine) == [3]


async def test_a_readers_rights_are_read_again_after_thirty_seconds() -> None:
    rights, clock = Rights(), Clock()
    streams = hub(rights=rights, clock=clock)
    subscriber = streams.open(reader(), StreamFilter())
    await streams.deliver(ORG, [row(1, f"project:{PROJECT}")])
    rights.projects[ANA] = frozenset()
    clock.now = RIGHTS_TTL_SECONDS - 1
    await streams.deliver(ORG, [row(2, f"project:{PROJECT}")])
    clock.now = RIGHTS_TTL_SECONDS
    await streams.deliver(ORG, [row(3, f"project:{PROJECT}")])
    assert drained(subscriber) == [1, 2]
    assert rights.reads == 2


async def test_stream_limits_per_member_and_console_session() -> None:
    streams = hub()
    console = uuid.uuid4()
    streams.open(reader(console=console), StreamFilter())
    streams.open(reader(console=console), StreamFilter())
    with pytest.raises(RateLimited):
        streams.open(reader(console=console), StreamFilter())
    for _ in range(3):
        streams.open(reader(), StreamFilter())
    with pytest.raises(RateLimited):
        streams.open(reader(), StreamFilter())


async def test_a_revoked_stream_ends_without_asking_its_reader_to_reconnect() -> None:
    streams = hub()
    token = uuid.uuid4()
    subscriber = streams.open(reader(token=token), StreamFilter())
    frames = events(streams, subscriber, None, keep_alive=3600)
    await anext(frames)
    await streams.revoked("baton_token_revoked", f"{ORG}:{token}")
    with pytest.raises(StopAsyncIteration):
        await asyncio.wait_for(anext(frames), timeout=1)


async def test_revocations_close_the_streams_they_name() -> None:
    streams = hub()
    token, console = uuid.uuid4(), uuid.uuid4()
    by_token = streams.open(reader(token=token), StreamFilter())
    by_console = streams.open(reader(BEN, console=console), StreamFilter())
    other = streams.open(reader(BEN), StreamFilter())
    assert await streams.revoked("baton_token_revoked", f"{ORG}:{token}") == 1
    assert await streams.revoked("baton_console_session_ended", f"{ORG}:{console}") == 1
    assert (by_token.closed, by_console.closed, other.closed) == (True, True, False)
    assert streams.close_member(ORG, BEN) == 1
    assert other.closed


@pytest.mark.parametrize("successor", [True, False], ids=["with-successor", "without-successor"])
async def test_a_deactivated_member_loses_their_streams_with_a_successor_or_without(successor: bool) -> None:
    source = Source([])
    fan_out = LiveFanOut(source, None, None)  # pyright: ignore[reportArgumentType] - the hub below reads neither
    fan_out.hub = StreamHub(source, Rights(), resolved, clock=Clock())
    hers, other = fan_out.hub.open(reader(BEN), StreamFilter()), fan_out.hub.open(reader(), StreamFilter())
    if successor:
        await fan_out.on_member_deactivated(MemberDeactivated(ORG, BEN, uuid.uuid4(), uuid.uuid4()))
    else:
        await fan_out.on_member_deactivated_without_handoff(MemberDeactivatedWithoutHandoff(ORG, BEN))
    assert (hers.closed, other.closed) == (True, False)


async def test_a_stopping_replica_ends_every_open_stream_and_opens_no_new_one() -> None:
    streams = hub()
    ana, ben = streams.open(reader(), StreamFilter()), streams.open(reader(BEN), StreamFilter())
    frames = events(streams, ana, None, keep_alive=3600)
    assert await asyncio.wait_for(anext(frames), timeout=1) == ": keep-alive\n\n"
    assert streams.stop() == 2
    # the open stream ends at once, telling its reader to reconnect elsewhere (ADR 0037), without a keep-alive first
    assert await asyncio.wait_for(anext(frames), timeout=1) == RELOAD_FRAME
    with pytest.raises(StopAsyncIteration):
        await asyncio.wait_for(anext(frames), timeout=1)
    assert (ana.closed, ben.closed, streams.subscribers) == (True, True, ())
    with pytest.raises(Unavailable):  # a reader reconnecting while the server stops goes to another replica
        streams.open(reader(), StreamFilter())


async def test_a_full_queue_closes_its_stream() -> None:
    streams = hub()
    slow = streams.open(reader(), StreamFilter())
    for n in range(slow.queue.maxsize):
        slow.queue.put_nowait((row(n, f"project:{PROJECT}"), {}))
    await streams.deliver(ORG, [row(5000, f"project:{PROJECT}")])
    assert slow.closed


async def test_a_parked_claims_handoff_is_shown_only_to_its_parties_and_admins() -> None:
    streams = hub()
    party = streams.open(reader(BEN), StreamFilter())
    other = streams.open(reader(), StreamFilter())
    payload = {"handoff": encode("hof", uuid.UUID(int=8)), "receiver": encode("mbr", BEN)}
    await streams.deliver(ORG, [row(1, f"project:{PROJECT}", type_="claim.parked", payload=payload)])
    (_, seen_by_party) = party.queue.get_nowait()  # type: ignore[misc]
    (_, seen_by_other) = other.queue.get_nowait()  # type: ignore[misc]
    assert "handoff" in seen_by_party["data"]["payload"]
    assert "handoff" not in seen_by_other["data"]["payload"]
    assert seen_by_other["data"]["payload"]["receiver"] == encode("mbr", BEN)


async def test_a_wake_reads_everything_after_the_last_seen_id_of_that_organization() -> None:
    rows = [row(1, f"project:{PROJECT}"), row(2, f"project:{PROJECT}")]
    streams = hub(*rows)
    subscriber = streams.open(reader(), StreamFilter())
    assert await streams.wake(f"{ORG}:2") == 2
    assert await streams.wake(f"{ORG}:2") == 0
    assert await streams.wake("not-an-org:3") == 0
    assert drained(subscriber) == [1, 2]
    assert streams.last_id(ORG) == 2


async def test_while_listen_is_down_each_poll_delivers_the_new_events_in_order_and_none_twice() -> None:
    source = Source([row(1, f"project:{PROJECT}"), row(2, f"project:{PROJECT}")])
    source.down = 6.0
    streams = StreamHub(source, Rights(), resolved, clock=Clock())
    subscriber = streams.open(reader(), StreamFilter())
    assert await streams.poll_once() == 2
    source.rows.append(row(3, f"project:{PROJECT}"))
    assert await streams.poll_once() == 1
    assert await streams.poll_once() == 0
    assert drained(subscriber) == [1, 2, 3]


async def test_while_listen_listens_a_poll_reads_nothing() -> None:
    source = Source([row(1, f"project:{PROJECT}")])
    streams = StreamHub(source, Rights(), resolved, clock=Clock())
    subscriber = streams.open(reader(), StreamFilter())
    assert await streams.poll_once() == 0
    assert (source.reads, drained(subscriber)) == (0, [])


class SlowSource(Source):
    """Each read gives way to the other tasks before it answers, as a database round trip does."""

    async def events_after(self, org_id: uuid.UUID, last_id: int, limit: int = 500) -> list[LiveRow]:
        found = await super().events_after(org_id, last_id, limit)
        await asyncio.sleep(0)
        return found


async def test_a_poll_and_a_wake_at_the_same_moment_deliver_each_event_once() -> None:
    source = SlowSource([row(1, f"project:{PROJECT}"), row(2, f"project:{PROJECT}")])
    source.down = 1.0
    streams = StreamHub(source, Rights(), resolved, clock=Clock())
    subscriber = streams.open(reader(), StreamFilter())
    delivered = await asyncio.gather(streams.poll_once(), streams.wake(f"{ORG}:2"))
    assert sum(delivered) == 2
    assert drained(subscriber) == [1, 2]


async def test_an_organizations_read_lock_lives_only_while_its_reads_run_or_wait() -> None:
    other = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-0000000000f2")
    source = SlowSource([row(1, f"project:{PROJECT}"), row(2, f"project:{PROJECT}")])
    source.down = 1.0
    streams = StreamHub(source, Rights(), resolved, clock=Clock())
    subscriber = streams.open(reader(), StreamFilter())
    reads = [
        asyncio.create_task(streams.poll_once()),
        asyncio.create_task(streams.wake(f"{ORG}:2")),
        asyncio.create_task(streams.wake(f"{ORG}:2")),
        asyncio.create_task(streams.wake(f"{other}:1")),
    ]
    await asyncio.sleep(0)
    waiting = set(streams._reading)  # the poll reads ORG, two wakes wait on it, and the other organization reads
    delivered = await asyncio.gather(*reads)
    assert waiting == {ORG, other}
    assert (sum(delivered), drained(subscriber)) == (2, [1, 2])  # one read at a time: each event once
    assert streams._reading == {}  # a replica that served many organizations keeps none of their locks


async def test_the_fan_out_polls_its_hub_every_second() -> None:
    source = Source([row(1, f"project:{PROJECT}")])
    source.down = 2.0
    fan_out = LiveFanOut(source, None, None)  # pyright: ignore[reportArgumentType] - the hub below reads neither
    fan_out.hub = StreamHub(source, Rights(), resolved, clock=Clock())
    subscriber = fan_out.hub.open(reader(), StreamFilter())
    assert await fan_out.poll() == 1
    assert drained(subscriber) == [1]
    assert LiveFanOut.poll.__pyfly_scheduled_fixed_delay__ == dt.timedelta(seconds=1)  # pyright: ignore[reportFunctionMemberAccess]


async def test_reconnect_replays_later_events_in_order_and_reloads_when_too_old() -> None:
    """AC-50 (in part: the console and the 1-second bound): Live events arrive and survive a reconnect."""
    rows = [row(n, f"project:{PROJECT}" if n != 12 else f"project:{SECRET_PROJECT}") for n in range(10, 15)]
    streams = hub(*rows)
    subscriber = streams.open(reader(), StreamFilter())
    replayed = [item[0].id async for item in streams.replay(subscriber, 11) if not isinstance(item, str)]
    assert replayed == [13, 14]
    too_old = [item async for item in streams.replay(subscriber, 5)]
    assert too_old == ["reload"]


async def test_a_quiet_stream_opens_with_a_comment_at_once_so_its_headers_reach_the_reader() -> None:
    streams = hub()
    subscriber = streams.open(reader(), StreamFilter())
    frames = events(streams, subscriber, None, keep_alive=3600)
    first = await asyncio.wait_for(anext(frames), timeout=1)
    assert first == ": keep-alive\n\n"
    subscriber.queue.put_nowait(None)
    with pytest.raises(StopAsyncIteration):
        await anext(frames)


async def test_a_stream_sends_the_replay_then_live_events_once_each_and_keep_alives() -> None:
    rows = [row(n, f"project:{PROJECT}") for n in (10, 11, 12)]
    streams = hub(*rows)
    subscriber = streams.open(reader(), StreamFilter())
    subscriber.queue.put_nowait((rows[2], rows[2].event))
    frames = events(streams, subscriber, 10, keep_alive=0.01)
    sent = [await anext(frames) for _ in range(4)]
    assert [frame.split("\n", 1)[0] for frame in sent] == [": keep-alive", "id: 11", "id: 12", ": keep-alive"]
    subscriber.queue.put_nowait(None)
    with pytest.raises(StopAsyncIteration):
        await anext(frames)
    assert subscriber.closed
    assert streams.subscribers == ()


def test_an_sse_frame_has_the_live_id_and_type() -> None:
    frame = sse_frame(row(7, f"project:{PROJECT}"), {"a": 1})
    assert frame == 'id: 7\nevent: io.firefly.baton.claim.granted\ndata: {"a":1}\n\n'


def test_project_filters_take_prj_ids_and_match_nothing_for_others() -> None:
    assert project_filter([encode("prj", PROJECT)]) == frozenset({PROJECT})
    assert project_filter(["acme"]) == frozenset({uuid.UUID(int=0)})
