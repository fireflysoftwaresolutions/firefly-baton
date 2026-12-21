"""The live stream: CloudEvents of journal entries, visibility per event, stream limits, ordered replay (ADR 0007)."""

import datetime as dt
import uuid
from collections.abc import AsyncIterator, Sequence

import pytest

from baton_server.integration.live.stream import (
    LiveRow,
    StreamFilter,
    StreamHub,
    audience_of,
    cloud_event,
    sse_frame,
)
from baton_server.journal.domain.entries import ChainHead, Entry, seal
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.errors import RateLimited
from baton_server.shared.kernel.events import DomainEvent, TextField
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, Scope, Surface

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
PROJECT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-bbbbbbbbbbbb")
SECRET_PROJECT = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-cccccccccccc")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")
START = dt.datetime(2026, 12, 21, 10, 0, tzinfo=dt.UTC)


def entry(project: uuid.UUID | None = PROJECT, type_: str = "claim.granted") -> Entry:
    event = DomainEvent(
        type_,
        "claim",
        uuid.UUID(int=9),
        {"mode": "exclusive", "listed": [str(uuid.UUID(int=3))]},
        (TextField("reason", "secret reason", ANA),),
    )
    return seal(
        head=ChainHead(uuid.UUID(int=5), 0, "0" * 64),
        org_id=ORG,
        entry_id=uuid.UUID(int=11),
        event=event,
        recorded_at=START,
        project_id=project,
        attribution=Attribution(org_id=ORG, trust=TrustLevel.DEVICE_HOOK, member_id=ANA),
        text_ids=[uuid.UUID(int=12)],
    )


def test_a_cloud_event_carries_typeids_and_no_free_text() -> None:
    event = cloud_event(entry(), source="/orgs/acme/projects/acme/payments")
    assert event["type"] == "io.firefly.baton.claim.granted"
    assert event["id"].startswith("jre_")
    assert event["subject"].startswith("claim:clm_")
    assert event["batonchain"].startswith("chn_")
    assert event["data"]["attribution"]["member"].startswith("mbr_")
    assert "secret reason" not in str(event)


def test_audiences() -> None:
    assert audience_of(entry()) == f"project:{PROJECT}"
    assert audience_of(entry(None, "token.revoked")) == f"member:{ANA}"
    assert audience_of(entry(None, "org.settings_changed")) == "admins:"


class Source:
    def __init__(self, rows: Sequence[LiveRow]) -> None:
        self.rows = list(rows)

    async def listen(self, channels: Sequence[str]) -> AsyncIterator[tuple[str, str]]:
        for row in self.rows:
            yield ("baton_live", f"{row.org_id}:{row.id}")

    async def events_after(self, org_id: uuid.UUID, last_id: int, limit: int = 500) -> list[LiveRow]:
        return [row for row in self.rows if row.org_id == org_id and row.id > last_id][:limit]

    async def oldest_id(self, org_id: uuid.UUID) -> int | None:
        return min((row.id for row in self.rows), default=None)


def row(live_id: int, audience: str, project: uuid.UUID | None = PROJECT, type_: str = "claim.granted") -> LiveRow:
    return LiveRow(live_id, ORG, project, audience, type_, {"data": {"attribution": {}}}, START)


def reader(member: uuid.UUID = ANA, role: OrgRole = OrgRole.MEMBER, console: uuid.UUID | None = None) -> Principal:
    return Principal(
        org_id=ORG,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset({Scope.READ}),
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=member,
        org_role=role,
        console_session_id=console,
    )


async def visible(principal: Principal, project: uuid.UUID) -> bool:
    return project == PROJECT


async def test_each_event_reaches_only_readers_who_may_see_it() -> None:
    rows = [
        row(1, f"project:{PROJECT}"),
        row(2, f"project:{SECRET_PROJECT}", SECRET_PROJECT),
        row(3, "admins:", None),
        row(4, f"member:{ANA}", None),
    ]
    hub = StreamHub(Source(rows), visible)
    ana = hub.open(reader(), StreamFilter())
    admin = hub.open(reader(uuid.uuid4(), OrgRole.ADMIN), StreamFilter())
    async for _, payload in Source(rows).listen(["baton_live"]):
        await hub.wake(payload)
    got = [ana.queue.get_nowait().id for _ in range(ana.queue.qsize())]  # type: ignore[union-attr]
    assert got == [1, 4]
    seen_by_admin = [admin.queue.get_nowait().id for _ in range(admin.queue.qsize())]  # type: ignore[union-attr]
    assert seen_by_admin == [1, 3, 4]


async def test_filters_by_project_and_type_prefix() -> None:
    rows = [row(1, f"project:{PROJECT}", type_="claim.granted"), row(2, f"project:{PROJECT}", type_="handoff.proposed")]
    hub = StreamHub(Source(rows), visible)
    only_handoffs = hub.open(reader(), StreamFilter(type_prefixes=("handoff.",)))
    await hub.deliver(rows)
    assert only_handoffs.queue.qsize() == 1


async def test_stream_limits_per_member_and_console_session() -> None:
    hub = StreamHub(Source([]), visible)
    console = uuid.uuid4()
    hub.open(reader(console=console), StreamFilter())
    hub.open(reader(console=console), StreamFilter())
    with pytest.raises(RateLimited):
        hub.open(reader(console=console), StreamFilter())
    for _ in range(3):
        hub.open(reader(), StreamFilter())
    with pytest.raises(RateLimited):
        hub.open(reader(), StreamFilter())


async def test_removing_a_member_closes_their_streams() -> None:
    hub = StreamHub(Source([]), visible)
    stream = hub.open(reader(), StreamFilter())
    assert hub.close_member(ORG, ANA) == 1
    assert stream.closed
    assert stream.queue.get_nowait() is None


async def test_reconnect_replays_later_events_in_order_and_reloads_when_too_old() -> None:
    rows = [
        row(10, f"project:{PROJECT}"),
        row(11, f"project:{SECRET_PROJECT}", SECRET_PROJECT),
        row(12, f"project:{PROJECT}"),
    ]
    hub = StreamHub(Source(rows), visible)
    stream = hub.open(reader(), StreamFilter())
    replayed = [item.id async for item in hub.replay(stream, 10) if isinstance(item, LiveRow)]
    assert replayed == [12]
    too_old = [item async for item in hub.replay(stream, 3)]
    assert too_old == ["reload"]


def test_an_sse_frame_has_the_live_id_and_type() -> None:
    frame = sse_frame(row(7, f"project:{PROJECT}"))
    assert frame.startswith("id: 7\nevent: io.firefly.baton.claim.granted\ndata: ")
    assert frame.endswith("\n\n")
