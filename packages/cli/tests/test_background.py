"""The background processes: the heartbeat (UC-6), the ordered replay (R8.11) and the detached start (ADR 0022)."""

from __future__ import annotations

import io
import itertools
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from baton_cli_testing.fake_server import FakeServer, Recorded, Reply

from baton_cli.context import Context
from baton_cli.credentials import CredentialStore
from baton_cli.heartbeat import run
from baton_cli.hook.buffer import BufferedEvent, OutageBuffer
from baton_cli.hook.cache import SessionCache
from baton_cli.hook.entry import process_alive
from baton_cli.hook.host import HostWatch, find_host, own_start
from baton_cli.hook.origin import Login, remember_login
from baton_cli.hook.secrets import device_item, session_item
from baton_cli.hook.spawn import spawn_detached
from baton_cli.replay import MAX_EVENTS, build_batch
from baton_cli.replay import main as replay_main

SESSION = "ses_01jfb0q4z6x8n2m4k6h8g0f2d4"


@pytest.fixture
def live(sandbox: dict[str, str], server: FakeServer) -> SessionCache:
    data = Path(sandbox["BATON_DATA_DIR"])
    remember_login(data, Login(origin=server.origin, organization_id="org_1", organization_slug="acme", device_id="d"))
    store = CredentialStore(sandbox)
    store.set(device_item(server.origin), "btn_dev_secret", expires_in=None)
    store.set(session_item(server.origin, SESSION), "btn_ses_secret", expires_in=60)
    cache = SessionCache.open(data, "codex", "host-1")
    cache.update(
        lambda d: d.update(session=SESSION, origin=server.origin, seq=4, repo={"root": "/r", "branch": "main"})
    )
    return cache


def _beats(server: FakeServer, *replies: Reply) -> list[Recorded]:
    seen: list[Recorded] = []
    queue = list(replies)

    def handle(request: Recorded) -> Reply:
        seen.append(request)
        return queue.pop(0) if len(queue) > 1 else queue[0]

    server.routes[("POST", f"/v1/sessions/{SESSION}/heartbeat")] = handle
    return seen


def test_the_heartbeat_renews_with_the_session_token_and_reports_activity(
    live: SessionCache, server: FakeServer, sandbox: dict[str, str]
) -> None:
    """AC-472 (in part: no 15-minute hold): A session keeps sending heartbeats while its agent thinks."""
    seen = _beats(server, Reply(204))
    sleeps: list[float] = []

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        if len(sleeps) == 1:
            live.update(lambda data: data.update(seq=5))  # a hook ran between the beats

    run(live.path, os.getpid(), sandbox, sleep=sleep, beats=3)

    assert [request.body for request in seen] == [
        {"activity": False, "branch": "main"},
        {"activity": True, "branch": "main"},
        {"activity": False, "branch": "main"},
    ]
    assert seen[0].headers["authorization"] == "Bearer btn_ses_secret"
    assert len(sleeps) == 3
    assert all(29.0 < seconds <= 30.0 for seconds in sleeps), sleeps  # what is left of 30 s after each beat


def test_a_beat_that_takes_time_still_starts_the_next_one_within_30_seconds(
    live: SessionCache, server: FakeServer, sandbox: dict[str, str]
) -> None:
    """AC-472 (in part: no 15-minute hold): baton hears from the session at least every 30 seconds while its agent
    thinks, even when each beat takes the server half a second to answer: the wait after a beat is what is left of
    the 30 seconds. The gaps are read where the requests arrive, so they carry the requests' own transit, a
    millisecond or so."""
    arrived: list[float] = []
    slept: list[float] = []

    def handle(request: Recorded) -> Reply:
        arrived.append(time.monotonic() + sum(slept))  # the fake sleeps take no time: add what they stood for
        return Reply(204, delay=0.5)

    server.routes[("POST", f"/v1/sessions/{SESSION}/heartbeat")] = handle

    run(live.path, os.getpid(), sandbox, sleep=slept.append, beats=3)

    gaps = [later - earlier for earlier, later in itertools.pairwise(arrived)]
    assert len(gaps) == 2
    assert all(gap <= 30.05 for gap in gaps), gaps


def test_a_blank_baton_token_leaves_the_heartbeat_on_the_session_token(
    live: SessionCache, server: FakeServer, sandbox: dict[str, str]
) -> None:
    seen = _beats(server, Reply(204))

    run(live.path, os.getpid(), {**sandbox, "BATON_TOKEN": "  "}, sleep=lambda _: None, beats=1)

    assert seen[0].headers["authorization"] == "Bearer btn_ses_secret"


def test_the_heartbeat_stops_when_the_host_process_is_gone(
    live: SessionCache, server: FakeServer, sandbox: dict[str, str]
) -> None:
    seen = _beats(server, Reply(204))

    assert run(live.path, 999_999, sandbox, alive=lambda pid: False, sleep=lambda s: None, beats=5) == 0
    assert seen == []


@pytest.mark.parametrize("status", [404, 401, 403])
def test_the_heartbeat_stops_when_the_server_ended_the_session_or_the_token(
    live: SessionCache, server: FakeServer, sandbox: dict[str, str], status: int
) -> None:
    seen = _beats(server, Reply(status, {"type": "x"}))

    run(live.path, os.getpid(), sandbox, sleep=lambda s: None, beats=5)

    assert len(seen) == 1


def test_a_session_token_past_its_12_hours_beats_on_with_the_device_token_until_a_new_one_is_stored(
    live: SessionCache, server: FakeServer, sandbox: dict[str, str]
) -> None:
    """macOS and Windows keep a session token past its 12 hours: its 401 token-expired makes the heartbeat beat again
    with the device token, which may renew its device's own sessions (C-BE-12), so an idle session's leases never
    expire while its host runs; the session token the hook stores at its next event takes over again."""
    seen: list[Recorded] = []

    def handle(request: Recorded) -> Reply:
        seen.append(request)
        if request.headers["authorization"] == "Bearer btn_ses_secret":
            return Reply(401, {"type": "https://baton.firefly.dev/problems/token-expired", "status": 401})
        return Reply(204)

    server.routes[("POST", f"/v1/sessions/{SESSION}/heartbeat")] = handle
    sleeps: list[float] = []

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        if len(sleeps) == 2:  # a hook ran, started the session again and stored its new token
            CredentialStore(sandbox).set(session_item(server.origin, SESSION), "btn_ses_renewed", expires_in=60)

    run(live.path, os.getpid(), sandbox, sleep=sleep, beats=3)

    assert [request.headers["authorization"] for request in seen] == [
        "Bearer btn_ses_secret",
        "Bearer btn_dev_secret",  # the same beat, again with the device token
        "Bearer btn_dev_secret",  # the expired token is never sent again
        "Bearer btn_ses_renewed",
    ]


def test_a_session_that_ended_on_the_server_stops_the_heartbeat_and_is_recorded_as_ended(
    live: SessionCache, server: FakeServer, sandbox: dict[str, str]
) -> None:
    """ADR 0037 decision 3: the next hook starts a new session; the cache says this one ended, so a later 401
    token-revoked for it counts as an ended session too, and never as a lost device."""
    seen = _beats(server, Reply(409, {"type": "https://baton.firefly.dev/problems/session-ended", "status": 409}))

    run(live.path, os.getpid(), sandbox, sleep=lambda s: None, beats=5)

    assert len(seen) == 1
    assert SessionCache.open(live.path.parents[1], "codex", "host-1").data.get("server_ended") == SESSION


def test_the_heartbeat_stops_when_the_session_ended(
    live: SessionCache, server: FakeServer, sandbox: dict[str, str]
) -> None:
    seen = _beats(server, Reply(204))
    live.update(lambda data: data.update(ended=True))

    run(live.path, os.getpid(), sandbox, sleep=lambda s: None, beats=5)

    assert seen == []


def test_an_unreachable_server_is_retried_at_the_next_interval(
    live: SessionCache, server: FakeServer, sandbox: dict[str, str]
) -> None:
    seen = _beats(server, Reply(503), Reply(204))
    replays: list[str] = []

    run(live.path, os.getpid(), sandbox, sleep=lambda s: None, beats=2, replay=replays.append)

    assert len(seen) == 2
    assert replays == [server.origin]


def test_the_heartbeat_follows_the_real_host_and_stops_within_one_beat_after_it_ends(
    live: SessionCache, server: FakeServer, sandbox: dict[str, str]
) -> None:
    host = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)
    seen = _beats(server, Reply(204))

    def sleep(_: float) -> None:  # the host ends during the first interval
        assert host.stdin is not None
        host.stdin.close()
        host.wait(timeout=30)

    code = run(live.path, host.pid, sandbox, sleep=sleep, beats=5)

    assert (code, len(seen)) == (0, 1)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows reuses process ids and never reparents")
def test_a_process_that_started_after_the_heartbeat_never_passes_for_its_host() -> None:
    """A host starts before its heartbeat: a process with its id that started later took a reused id."""
    later = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)
    try:
        assert HostWatch(later.pid).alive() is False
        assert HostWatch(os.getpid()).alive() is True
    finally:
        assert later.stdin is not None
        later.stdin.close()
        later.wait(timeout=30)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows reuses process ids and never reparents")
def test_a_process_that_started_after_the_hook_never_passes_for_its_host_even_before_the_heartbeat() -> None:
    """A process can take the host's id between the hook finding the host and the heartbeat starting: it started
    after the hook, whose start the heartbeat gets, so it is not the host; a process that started before is."""
    hook_started = own_start()  # this test's process stands for the hook
    later = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)
    watch = (
        "import sys; from baton_cli.hook.host import HostWatch; "
        "print(HostWatch(int(sys.argv[1]), hook_started=int(sys.argv[2])).alive())"
    )
    try:
        answers = [  # each heartbeat starts after the later process did
            subprocess.run(
                [sys.executable, "-c", watch, str(pid), str(hook_started)], capture_output=True, text=True, check=True
            ).stdout.strip()
            for pid in (later.pid, os.getpid())
        ]

        assert answers == ["False", "True"]
    finally:
        assert later.stdin is not None
        later.stdin.close()
        later.wait(timeout=30)


def test_the_host_is_found_past_shells_launchers_and_python() -> None:
    table = {40: (30, "python3.13"), 30: (20, "/Users/dev/.local/bin/baton"), 20: (10, "bash"), 10: (1, "codex")}

    assert find_host(40, table.get) == 10
    assert find_host(10, table.get) == 10
    assert find_host(77, table.get) == 77


def _record(local_key: str, seq: int, event: str = "edit.done", server_session: str | None = None) -> BufferedEvent:
    wire: dict[str, Any] = {"v": 1, "event": event, "client": {"seq": seq, "idempotency_key": f"{local_key}:{seq}"}}
    return BufferedEvent(local_key=local_key, server_session=server_session, event=wire, at=time.time())


def test_a_batch_keeps_local_order_and_sends_a_never_seen_session_with_its_start() -> None:
    records = [
        _record("local-a", 1, "session.start"),
        _record("local-a", 2),
        _record(SESSION, 3, server_session=SESSION),
        _record("local-a", 3),
    ]

    batch, taken = build_batch(records, "f" * 64, {"dropped_events": 2})

    assert taken == 4
    sessions = batch["sessions"]
    assert [entry["local_key"] for entry in sessions] == ["local-a", SESSION]
    start = sessions[0].get("start")
    assert start is not None
    assert start["event"] == "session.start"
    assert [event["client"]["seq"] for event in sessions[0]["events"]] == [2, 3]
    assert sessions[1].get("server_session") == SESSION
    assert batch.get("gap") == {"dropped_events": 2}


def test_a_batch_holds_at_most_500_events() -> None:
    _, taken = build_batch([_record("local-a", seq) for seq in range(1, 1201)], "f" * 64, None)

    assert taken == MAX_EVENTS


def test_replay_sends_every_batch_empties_the_buffer_and_adopts_the_server_session(
    sandbox: dict[str, str], server: FakeServer
) -> None:
    data = Path(sandbox["BATON_DATA_DIR"])
    remember_login(data, Login(origin=server.origin, organization_id="org_1", organization_slug="acme", device_id="d"))
    CredentialStore(sandbox).set(device_item(server.origin), "btn_dev_secret", expires_in=None)
    cache = SessionCache.open(data, "claude-code", "h-2")
    cache.update(lambda d: d.update(local_key="local-a", origin=server.origin))
    buffer = OutageBuffer(data, "org_1")
    for seq in range(1, 601):
        buffer.append(_record("local-a", seq, "session.start" if seq == 1 else "edit.done"), now=time.time())
    sent: list[Recorded] = []

    def accept(request: Recorded) -> Reply:
        sent.append(request)
        count = sum(len(entry["events"]) + (1 if entry.get("start") else 0) for entry in request.body["sessions"])
        return Reply(
            200,
            {
                "accepted": count,
                "duplicates": 0,
                "sessions": [{"local_key": "local-a", "session": SESSION}],
                "conflicts_after_outage": [],
                "not_applied": [],
            },
        )

    server.routes[("POST", "/v1/replay")] = accept
    out = io.StringIO()

    code = replay_main(Context(dict(sandbox), out=out, err=io.StringIO()), origin=None)

    assert code == 0
    assert len(sent) == 2
    assert buffer.pending(now=time.time()) == []
    assert "Replayed 600 events" in out.getvalue()
    assert SessionCache.open(data, "claude-code", "h-2").session == SESSION
    assert sent[0].headers["authorization"] == "Bearer btn_dev_secret"
    assert len(sent[0].body["install_id_hash"]) == 64


def test_a_replay_that_fails_keeps_the_buffer(sandbox: dict[str, str], server: FakeServer) -> None:
    data = Path(sandbox["BATON_DATA_DIR"])
    remember_login(data, Login(origin=server.origin, organization_id="org_1", organization_slug="acme", device_id="d"))
    CredentialStore(sandbox).set(device_item(server.origin), "btn_dev_secret", expires_in=None)
    OutageBuffer(data, "org_1").append(_record("local-a", 1), now=time.time())
    server.routes[("POST", "/v1/replay")] = Reply(
        403, {"type": "https://baton.firefly.dev/problems/device-revoked", "title": "Device revoked", "status": 403}
    )

    code = replay_main(Context(dict(sandbox), out=io.StringIO(), err=io.StringIO()), origin=None)

    assert code == 2
    assert len(OutageBuffer(data, "org_1").pending(now=time.time())) == 1


def test_a_detached_process_outlives_its_parent_session(tmp_path: Path) -> None:
    marker = tmp_path / "alive"
    started = spawn_detached(
        [sys.executable, "-c", f"import pathlib, time; pathlib.Path({str(marker)!r}).touch(); time.sleep(5)"]
    )

    assert started is not None
    pid, broke_away = started
    try:
        deadline = time.monotonic() + 5
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert marker.exists()
        assert broke_away
        assert process_alive(pid)
        if sys.platform != "win32":
            assert os.getsid(pid) != os.getsid(0)
    finally:
        os.kill(pid, 15)
