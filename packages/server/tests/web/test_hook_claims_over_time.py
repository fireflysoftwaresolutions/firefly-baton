"""A session's claims over time, as its hooks see them over HTTP: heartbeats that keep a lease and its token, and a
session back from stale that learns which claims it lost, who holds a path now, and claims a free path again. Every
answer is checked against contracts/openapi.yaml.

The slice keeps a session's lease in the execution store and a claim's session lease in the claims store; the
database reads the second from the first (claims.md "Leases and effective expiry"), so a test that lets time pass
copies the session's lease end into the claims store the way that read does.
"""

from __future__ import annotations

import datetime as dt
import itertools
import json
import os
import uuid
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
from pyfly.testing import PyFlyTestClient

from baton_cli import heartbeat as heartbeat_process
from baton_cli.hook.transport import Response
from baton_protocol.canonical import format_time
from baton_protocol.ids import decode, encode
from baton_server.coordination.application.claims import ClaimSpec
from baton_server.coordination.application.jobs import ClaimSweeper
from baton_server.coordination.domain.claims import ClaimState, Mode, ResourceKind
from baton_server.coordination.domain.policy import CoordinationPolicy, Enforcement
from baton_server.execution.domain.sessions import SessionState, SessionTimers
from baton_server.shared.web.security import Limit, RateLimitBuckets
from packages.server.tests.unit.coordination.builders import SOURCE
from packages.server.tests.unit.execution.slices import EXECUTION_BEANS, HOOK_BEANS, Slice
from packages.server.tests.unit.shared.transactions import memory_transactions
from packages.server.tests.web.support import answer, bearer, web_client
from packages.server.tests.web.test_hooks_web import CALLERS, Bridge, fixture_event, session_caller, start

LEASE = dt.timedelta(minutes=10)


def enforcing() -> Slice:
    return Slice(policy=CoordinationPolicy(enforcement=Enforcement.ENFORCE))


class Unlimited(RateLimitBuckets):
    """The rate limits count wall time, which these tests do not let pass: two hours of heartbeats come in
    milliseconds."""

    async def take(self, key: str, limit: Limit) -> int | None:
        return None


@asynccontextmanager
async def serve(world: Slice) -> AsyncIterator[PyFlyTestClient]:
    overrides = {**world.overrides(), RateLimitBuckets: Unlimited()}
    async with web_client(*EXECUTION_BEANS, *HOOK_BEANS, callers=CALLERS, overrides=overrides) as client:
        yield client


@pytest.fixture
def world() -> Slice:
    return enforcing()


@pytest.fixture
async def client(world: Slice) -> AsyncIterator[PyFlyTestClient]:
    async with serve(world) as started:
        yield started


def started(client: PyFlyTestClient, who: str) -> tuple[str, uuid.UUID]:
    """The session's wire id and its id."""
    wire = answer(start(client, who, f"start:{who}"), "startSession", 201)["session"]["id"]
    return wire, decode(wire, "ses")


def edit(
    client: PyFlyTestClient,
    world: Slice,
    who: str,
    session: str,
    path: str,
    *,
    seq: int,
    held: Iterable[dict[str, Any]] = (),
) -> dict[str, Any]:
    """The answer to the agent's pre-edit hook for ``path``, presenting the tokens ``held``."""
    event = fixture_event(
        "PreToolUse.Edit",
        paths=[{"path": path, "op": "modify", "is_dir": False}],
        held_tokens=[{"claim": token["claim"], "fencing_token": token["fencing_token"]} for token in held],
    )
    event["host"]["session_id"] = f"{who}-host"
    event["host"]["tool_use_id"] = f"toolu_{who}{seq:04}"
    event["client"] = {"seq": seq, "time": format_time(world.clock.current), "idempotency_key": f"{who}:{seq}"}
    headers = bearer(who, **{"Idempotency-Key": f"edit:{who}:{seq}"})
    return answer(client.post(f"/v1/sessions/{session}/events", json=event, headers=headers), "postSessionEvent", 200)


def heartbeat(client: PyFlyTestClient, who: str, session: str, *, activity: bool = False) -> dict[str, Any]:
    body = {"activity": activity, "branch": "main"}
    return answer(
        client.post(f"/v1/sessions/{session}/heartbeat", json=body, headers=bearer(who)), "heartbeatSession", 200
    )


def as_the_database_reads_it(world: Slice, session_id: uuid.UUID) -> None:
    """The claims store's lease of the session, as the claims read joins it from the session row."""
    world.claims_store.lease_ends[session_id] = world.state.sessions[session_id].lease_end


def stale(world: Slice, session_id: uuid.UUID) -> None:
    """The session sweeper's tick: a session quiet for 90 seconds turns stale."""
    session = world.state.sessions[session_id]
    session.tick(now=world.clock.current, timers=SessionTimers())
    world.claims_store.stale_sessions.add(session_id)


async def sweep(world: Slice) -> None:
    """The claim sweeper's pass, as it runs every few seconds."""
    with memory_transactions():
        await ClaimSweeper(world.coordination.claims, world.clock).sweep()


async def claim(world: Slice, who: str, session_id: uuid.UUID, pattern: str, mode: Mode = Mode.EXCLUSIVE) -> Any:
    spec = ClaimSpec(kind=ResourceKind.PATH, source_id=SOURCE, patterns=(pattern,), mode=mode)
    return await world.coordination.claims.request(session_caller(who, session_id), spec)


async def test_heartbeats_every_thirty_seconds_for_two_hours_keep_the_claim_and_its_token(
    client: PyFlyTestClient, world: Slice
) -> None:
    """AC-11: with a 10-minute lease, Ana's session holds a claim and sends a heartbeat every 30 seconds for 2 hours;
    every heartbeat answers the lease end 10 minutes on with 600 seconds remaining, and at the end the claim is still
    granted with the token it was granted with."""
    wire, ana = started(client, "ana")
    (granted,) = edit(client, world, "ana", wire, "src/api/users.py", seq=2)["granted"]

    for _ in range(240):
        world.clock.advance(seconds=30)
        beat = heartbeat(client, "ana", wire)
        assert beat["lease_end"] == {"at": format_time(world.clock.current + LEASE), "seconds_remaining": 600}
        as_the_database_reads_it(world, ana)
    await sweep(world)
    again = edit(client, world, "ana", wire, "src/api/users.py", seq=3, held=[granted])

    assert world.clock.current - world.state.sessions[ana].started_at == dt.timedelta(hours=2)
    kept = world.claims_store.rows[decode(granted["claim"], "clm")]
    assert (kept.state, kept.fencing_token) == (ClaimState.GRANTED, granted["fencing_token"])
    assert (again["decision"], again["lost"], again["granted"]) == ("allow", [], [])
    assert again["session"]["lease_end"] == {
        "at": format_time(world.clock.current + LEASE),
        "seconds_remaining": 600,
    }


async def test_the_clis_heartbeats_keep_a_quiet_sessions_claim_and_its_token_through_15_minutes(
    client: PyFlyTestClient, world: Slice, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC-472: Ana's Claude Code session holds src/a.py with the default 10-minute lease, and her agent calls no tool
    from 10:00 to 10:15 while the host runs. The CLI's own heartbeat process beats against this server: time passes
    only while it waits (never past 10:15), and before each beat the session sweeper ticks. baton hears the session at
    least every 30 seconds in that time, and at 10:15, after the claim sweeper's pass, the claim is still granted with
    its token unchanged."""
    ten = world.clock.current
    quarter_past = ten + dt.timedelta(minutes=15)
    wire, ana = started(client, "ana")
    (granted,) = edit(client, world, "ana", wire, "src/a.py", seq=2)["granted"]
    bridge = Bridge(client)
    heard: list[tuple[dt.datetime, int]] = []

    def call(method: str, origin: str, path: str, **rest: Any) -> Response:
        reply = bridge(method, origin, path, **rest)
        if path == f"/v1/sessions/{wire}/heartbeat":
            heard.append((world.clock.current, reply.status))
        return reply

    def wait(seconds: float) -> None:
        world.clock.current = min(world.clock.current + dt.timedelta(seconds=seconds), quarter_past)
        as_the_database_reads_it(world, ana)
        world.state.sessions[ana].tick(now=world.clock.current, timers=SessionTimers())

    monkeypatch.setattr(heartbeat_process, "call", call)
    cache = tmp_path / "session.json"
    cache.write_text(
        json.dumps({"session": wire, "origin": "http://127.0.0.1:8080", "seq": 2, "repo": {"branch": "main"}}),
        encoding="utf-8",
    )
    environment = {"BATON_TOKEN": "ana", "BATON_DATA_DIR": str(tmp_path / "data"), "HOME": str(tmp_path)}

    heartbeat_process.run(cache, os.getpid(), environment, alive=lambda _pid: True, sleep=wait, beats=31)
    await sweep(world)
    again = edit(client, world, "ana", wire, "src/a.py", seq=3, held=[granted])

    assert f"{ten:%H:%M}" == "10:00"
    assert world.clock.current == quarter_past
    assert {status for _, status in heard} == {200}
    moments = [ten, *(at for at, _ in heard), quarter_past]
    gaps = [(later - earlier).total_seconds() for earlier, later in itertools.pairwise(moments)]
    assert heard[0][0] == ten
    assert max(gaps) <= 30, gaps
    assert world.state.sessions[ana].state is SessionState.ACTIVE
    kept = world.claims_store.rows[decode(granted["claim"], "clm")]
    assert (kept.state, kept.fencing_token) == (ClaimState.GRANTED, granted["fencing_token"])
    assert (again["decision"], again["lost"], again["granted"]) == ("allow", [], [])


async def test_a_session_back_from_stale_is_denied_and_told_its_claim_expired_and_who_holds_it_since_when(
    client: PyFlyTestClient, world: Slice
) -> None:
    """AC-14: Ana's claim on src/api/** expires while her session is stale and Ben claims it at 10:42; her next edit of
    src/api/users.py through the hook is denied, the answer lists her claim as lost because it expired, and its text
    says that her claim expired, when, and that Ben holds the path since 10:42."""
    wire, ana = started(client, "ana")
    held = await claim(world, "ana", ana, "src/api/**")
    world.clock.advance(minutes=2)
    stale(world, ana)
    world.clock.advance(minutes=9)
    await sweep(world)
    world.clock.current = world.clock.current.replace(hour=10, minute=42, second=0)
    _, ben = started(client, "ben")
    bens = await claim(world, "ben", ben, "src/api/**")
    world.clock.advance(minutes=3)

    denied = edit(
        client,
        world,
        "ana",
        wire,
        "src/api/users.py",
        seq=2,
        held=[{"claim": encode("clm", held.claim.id), "fencing_token": held.claim.fencing_token}],
    )

    assert denied["decision"] == "deny"
    assert [(lost["claim"], lost["reason"]) for lost in denied["lost"]] == [(encode("clm", held.claim.id), "expired")]
    assert [conflict["claim"] for conflict in denied["conflicts"]] == [encode("clm", bens.claim.id)]
    assert "src/api/users.py is held by Ben (Claude Code on ben-mbp) since 10:42" in denied["text"]
    expired_at = world.claims_store.rows[held.claim.id].ended_at
    assert expired_at is not None
    assert (
        f"your claim on src/api/** ({encode('clm', held.claim.id)}) expired at {expired_at:%H:%M} "
        "and is held by Ben (Claude Code on ben-mbp) now"
    ) in denied["text"]


async def test_a_session_waking_from_sleep_hears_which_lost_claim_ben_holds_and_claims_the_free_file_again(
    client: PyFlyTestClient, world: Slice
) -> None:
    """AC-15: Ana's session held src/a.py and src/b.py and was stale for 20 minutes while Ben claimed src/a.py; at its
    next heartbeat and edit of src/b.py the session is active, the answer lists both claims as expired, src/a.py's as
    held by Ben and src/b.py's as free, and src/b.py is claimed again with a new token."""
    wire, ana = started(client, "ana")
    (first,) = edit(client, world, "ana", wire, "src/a.py", seq=2)["granted"]
    (second,) = edit(client, world, "ana", wire, "src/b.py", seq=3)["granted"]
    world.clock.advance(seconds=90)
    stale(world, ana)
    world.clock.advance(minutes=10)
    await sweep(world)
    bens_wire, ben = started(client, "ben")
    bens = await claim(world, "ben", ben, "src/a.py")
    world.clock.advance(minutes=5)
    heartbeat(client, "ben", bens_wire)
    as_the_database_reads_it(world, ben)
    world.clock.advance(minutes=5)

    heartbeat(client, "ana", wire)
    woke = edit(client, world, "ana", wire, "src/b.py", seq=4, held=[first, second])

    assert woke["session"]["state"] == "active"
    assert sorted((item["claim"], item["reason"]) for item in woke["lost"]) == sorted(
        [(first["claim"], "expired"), (second["claim"], "expired")]
    )
    lost = {item["claim"]: item for item in woke["lost"]}
    assert lost[first["claim"]]["new_holder"] is not None, "src/a.py's lost claim names who holds it now"
    assert lost[first["claim"]]["new_holder"]["member"]["display_name"] == "Ben"
    assert lost[first["claim"]]["free"] is False
    assert (lost[second["claim"]]["new_holder"], lost[second["claim"]]["free"]) == (None, True)
    assert world.claims_store.rows[bens.claim.id].state is ClaimState.GRANTED
    (again,) = woke["granted"]
    assert again["path"] == "src/b.py"
    assert again["fencing_token"] > second["fencing_token"]


async def test_two_agents_editing_a_shared_by_default_file_both_proceed_with_shared_claims() -> None:
    """AC-36: CHANGELOG.md is shared by default and automatic claims are on; Ana's and Ben's agents both edit it, both
    edits proceed, and both sessions hold shared claims on it."""
    world = Slice(policy=CoordinationPolicy(enforcement=Enforcement.ENFORCE, shared_paths=("CHANGELOG.md",)))
    async with serve(world) as client:
        anas_wire, ana = started(client, "ana")
        bens_wire, ben = started(client, "ben")

        first = edit(client, world, "ana", anas_wire, "CHANGELOG.md", seq=2)
        second = edit(client, world, "ben", bens_wire, "CHANGELOG.md", seq=2)

        assert (first["decision"], second["decision"]) == ("allow", "allow")
        assert [g["mode"] for g in first["granted"] + second["granted"]] == ["shared", "shared"]
        live = [c for c in world.claims_store.rows.values() if c.state is ClaimState.GRANTED]
        assert sorted((str(c.holder.session_id), c.mode) for c in live) == sorted(
            [(str(ana), Mode.SHARED), (str(ben), Mode.SHARED)]
        )


async def test_advise_lets_a_conflicting_edit_through_with_a_warning_and_an_intent_claim() -> None:
    """AC-34: Payments advises and Ana holds src/a.py exclusively; Ben's agent's edit of src/a.py through the hook
    proceeds with the conflict answer as a warning, his session holds an intent claim on src/a.py, no second
    exclusive claim exists, and the journal records the edit inside a foreign claim."""
    world = Slice(policy=CoordinationPolicy(enforcement=Enforcement.ADVISE))
    async with serve(world) as client:
        _, ana = started(client, "ana")
        anas = await claim(world, "ana", ana, "src/a.py")
        wire, ben = started(client, "ben")

        warned = edit(client, world, "ben", wire, "src/a.py", seq=2)

        assert warned["decision"] == "warn"
        assert "src/a.py is held by Ana" in warned["text"]
        assert [conflict["claim"] for conflict in warned["conflicts"]] == [encode("clm", anas.claim.id)]
        live = [c for c in world.claims_store.rows.values() if c.state is ClaimState.GRANTED]
        assert sorted((c.holder.session_id == ben, c.mode) for c in live) == [
            (False, Mode.EXCLUSIVE),
            (True, Mode.INTENT),
        ]
        (intent,) = [c for c in live if c.holder.session_id == ben]
        assert [(g["claim"], g["mode"]) for g in warned["granted"]] == [(encode("clm", intent.id), "intent")]
        assert "edit.inside_foreign_claim" in world.types()
