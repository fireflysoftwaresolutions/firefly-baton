"""``GET /v1/stream`` over HTTP: authorization, the replay after ``Last-Event-ID`` with each event's visibility, the
reload of a too old id, and the stream limits, as ``text/event-stream`` frames of CloudEvents (contracts/events.md).

The hub here closes each stream once its replay is sent, so a request ends; live delivery is the hub's own test.
"""

import datetime as dt
import json
import uuid
from collections.abc import AsyncIterator, Mapping, Sequence
from typing import Any

import pytest
from pyfly.testing import PyFlyTestClient

from baton_server.integration.live.components import LiveFanOut
from baton_server.integration.live.controller import LiveController
from baton_server.integration.live.stream import StreamFilter, StreamHub, Subscriber
from baton_server.shared.kernel.principal import Principal, Scope
from baton_server.shared.persistence.live import LiveRow
from packages.server.tests.unit.coordination.builders import ORG, PROJECT
from packages.server.tests.unit.execution.slices import device_caller
from packages.server.tests.web.support import bearer, web_client

SECRET = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-cccccccccccc")
AT = dt.datetime(2026, 12, 21, 10, 0, tzinfo=dt.UTC)
CALLERS = {"ana": device_caller("ana", Scope.READ), "writer": device_caller("ben", Scope.CLAIMS)}


def row(live_id: int, project: uuid.UUID = PROJECT) -> LiveRow:
    event = {"specversion": "1.0", "id": f"jre_{live_id}", "type": "io.firefly.baton.claim.granted", "data": {}}
    return LiveRow(live_id, ORG, project, f"project:{project}", "claim.granted", event, AT)


class Source:
    def __init__(self, rows: Sequence[LiveRow]) -> None:
        self.rows = list(rows)

    async def listen(self, channels: Sequence[str]) -> AsyncIterator[tuple[str, str]]:
        for _ in ():
            yield ("", "")

    async def events_after(self, org_id: uuid.UUID, last_id: int, limit: int = 500) -> list[LiveRow]:
        return [r for r in self.rows if r.org_id == org_id and r.id > last_id][:limit]

    async def oldest_id(self, org_id: uuid.UUID) -> int | None:
        return min((r.id for r in self.rows), default=None)

    def down_for(self) -> float | None:
        return None


class ClosingHub(StreamHub):
    def open(self, principal: Principal, stream_filter: StreamFilter) -> Subscriber:
        subscriber = super().open(principal, stream_filter)
        subscriber.queue.put_nowait(None)
        return subscriber


async def visible(principal: Principal) -> frozenset[uuid.UUID]:
    return frozenset({PROJECT})


async def resolved(org_id: uuid.UUID, rows: Sequence[LiveRow]) -> Mapping[int, Mapping[str, Any]]:
    return {r.id: {**r.event, "data": {"attribution": {"member": {"display_name": "Ana"}}}} for r in rows}


class FanOut:
    def __init__(self) -> None:
        self.hub = ClosingHub(Source([row(10), row(11), row(12), row(13, SECRET)]), visible, resolved)


@pytest.fixture
def fan_out() -> FanOut:
    return FanOut()


@pytest.fixture
async def client(fan_out: FanOut) -> AsyncIterator[PyFlyTestClient]:
    async with web_client(LiveController, callers=CALLERS, overrides={LiveFanOut: fan_out}) as started:
        yield started


def frames(body: bytes) -> list[dict[str, str]]:
    found: list[dict[str, str]] = []
    for block in body.decode().split("\n\n"):
        fields: dict[str, str] = {}
        for line in block.splitlines():
            name, _, value = line.partition(": ")
            if name and not line.startswith(":"):
                fields[name] = value
        if fields:
            found.append(fields)
    return found


def test_the_stream_needs_a_read_token(client: PyFlyTestClient) -> None:
    assert client.get("/v1/stream").status_code == 401
    refused = client.get("/v1/stream", headers=bearer("writer"))
    assert refused.status_code == 403
    assert refused.json()["slug"] == "insufficient-scope"


def test_a_reconnect_replays_the_later_events_the_reader_may_see(client: PyFlyTestClient) -> None:
    """AC-50 (in part: the stream's replay after Last-Event-ID; no test drops a console's connection for 2 minutes
    while 5 events happen, or times a grant's arrival on the board): a reconnect replays the later events in order."""
    response = client.get("/v1/stream", headers=bearer("ana", **{"Last-Event-ID": "10"}))
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    sent = frames(response.body)
    assert [(frame["id"], frame["event"]) for frame in sent] == [
        ("11", "io.firefly.baton.claim.granted"),
        ("12", "io.firefly.baton.claim.granted"),
    ]
    assert json.loads(sent[0]["data"])["data"]["attribution"]["member"]["display_name"] == "Ana"


def test_an_id_older_than_the_table_holds_answers_one_reload(client: PyFlyTestClient) -> None:
    response = client.get("/v1/stream", headers=bearer("ana", **{"Last-Event-ID": "3"}))
    assert [frame["event"] for frame in frames(response.body)] == ["io.firefly.baton.stream.reload"]


def test_a_type_filter_and_the_stream_limit_per_member(client: PyFlyTestClient, fan_out: FanOut) -> None:
    filtered = client.get("/v1/stream?types=handoff.", headers=bearer("ana", **{"Last-Event-ID": "10"}))
    assert frames(filtered.body) == []
    for _ in range(5):
        StreamHub.open(fan_out.hub, CALLERS["ana"], StreamFilter())
    limited = client.get("/v1/stream", headers=bearer("ana"))
    assert limited.status_code == 429
    assert limited.json()["slug"] == "rate-limited"
