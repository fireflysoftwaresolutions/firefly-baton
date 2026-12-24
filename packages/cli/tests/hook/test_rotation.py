"""The device token rotates at most once a day, one rotation at a time per device (ADR 0009 decision 3, C-BE-11).

Two rotations of one token that race make the server revoke the whole token family and end the device's sessions,
so two hooks that start at once must rotate once between them, and both go on with the new token.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from baton_cli_testing.fake_server import FakeServer, Recorded, Reply

from baton_cli.cli import run
from baton_cli.context import Context
from baton_cli.credentials import CredentialStore
from baton_cli.hook import rotation
from baton_cli.hook.entry import START_BUDGET
from baton_cli.hook.origin import Login, remember_login
from baton_cli.hook.outage import SKIP_SECONDS, OutageWindow
from baton_cli.hook.secrets import device_item, read_secret

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "hosts"
OLD, NEW = "btn_dev_old", "btn_dev_rotated"
_HOLD = """
import sys
from pathlib import Path
from baton_cli.hook.files import FileLock
with FileLock(Path(sys.argv[1]), timeout=5):
    sys.stdout.write("held\\n")
    sys.stdout.flush()
    sys.stdin.read()
"""
STARTED = {
    "session": {"id": "ses_01jfb0q4z6x8n2m4k6h8g0f2d4", "project": {"id": "prj_1", "key": "acme/demo"}},
    "answer": {"decision": "allow", "text": "", "coordinated": False},
    "briefing": {},
    "resumed": False,
    "lost_claims": [],
}


def _device(server: FakeServer, sandbox: dict[str, str], *, rotated_ago: float) -> Path:
    data = Path(sandbox["BATON_DATA_DIR"])
    remember_login(data, Login(origin=server.origin, organization_id="org_1", organization_slug="acme", device_id="d"))
    CredentialStore(sandbox).set(device_item(server.origin), OLD, expires_in=None)
    rotation.record(data, server.origin, now=time.time() - rotated_ago)
    return data


def _rotating(server: FakeServer) -> list[Recorded]:
    rotations: list[Recorded] = []
    lock = threading.Lock()

    def rotate(request: Recorded) -> Reply:
        with lock:
            rotations.append(request)
            count = len(rotations)
        return Reply(200, {"token": NEW if count == 1 else f"{NEW}_{count}", "token_info": {}}, delay=0.5)

    server.routes[("POST", "/v1/tokens/current:rotate")] = rotate
    server.routes[("POST", "/v1/sessions")] = Reply(201, STARTED)
    return rotations


def _launcher() -> list[str]:
    script = Path(sys.executable).parent / ("baton.exe" if os.name == "nt" else "baton")
    return [str(script)] if script.exists() else [sys.executable, "-m", "baton_cli"]


def test_two_hooks_starting_at_once_rotate_the_device_token_once_and_both_use_the_new_one(
    server: FakeServer, sandbox: dict[str, str], tmp_path: Path
) -> None:
    _device(server, sandbox, rotated_ago=2 * 24 * 3600)
    rotations = _rotating(server)
    environment = {**os.environ, **sandbox, "CLAUDECODE": "1"}
    hooks = []
    for name in ("one", "two"):
        payload = json.loads((FIXTURES / "claude-code-2.1.353" / "SessionStart.json").read_bytes())
        payload.update(session_id=f"host-{name}", cwd=str(tmp_path))
        hooks.append(
            subprocess.Popen(
                [*_launcher(), "hook", "claude-code", "session-start"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                env=environment,
            )
        )
        hooks[-1].stdin.write(json.dumps(payload).encode())
    for hook in hooks:  # a hook reads its payload to the end: closing both lets them run at the same time
        hook.stdin.close()
    for hook in hooks:
        hook.wait(timeout=20)

    starts = [request for request in server.requests if request.path == "/v1/sessions"]
    assert len(rotations) == 1  # a second rotation of the same token would revoke the whole family
    assert rotations[0].headers["authorization"] == f"Bearer {OLD}"
    assert [request.headers["authorization"] for request in starts] == [f"Bearer {NEW}", f"Bearer {NEW}"]
    assert read_secret(device_item(server.origin), sandbox) == NEW


def test_a_token_rotated_within_the_day_is_used_as_it_is(server: FakeServer, sandbox: dict[str, str]) -> None:
    """AC-488: Each token kind has its lifetime."""
    data = _device(server, sandbox, rotated_ago=3600)
    rotations = _rotating(server)

    token = rotation.rotate_if_due(data, server.origin, OLD, sandbox, now=time.time(), budget=1.5)

    assert (token, rotations) == (OLD, [])


def test_a_device_without_a_rotation_record_starts_its_day_now(server: FakeServer, sandbox: dict[str, str]) -> None:
    """A device signed in before rotation existed rotates a day after its first use here, never at once."""
    data = Path(sandbox["BATON_DATA_DIR"])
    rotations = _rotating(server)

    first = rotation.rotate_if_due(data, server.origin, OLD, sandbox, now=time.time(), budget=1.5)
    later = rotation.rotate_if_due(data, server.origin, OLD, sandbox, now=time.time() + 25 * 3600, budget=1.5)

    assert (first, later, len(rotations)) == (OLD, NEW, 1)


@contextlib.contextmanager
def _held_elsewhere(data: Path, origin: str, environment: dict[str, str]) -> Iterator[None]:
    """The rotation lock held by another process, as a ``baton`` command rotating against a silent server holds it
    for its whole call; it lets go when the test closes its input."""
    _, lock = rotation._paths(data, origin)
    holder = subprocess.Popen(
        [sys.executable, "-c", _HOLD, str(lock)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        env={**os.environ, **environment},
    )
    try:
        assert holder.stdout is not None
        assert holder.stdout.readline() == b"held\n"
        yield
    finally:
        assert holder.stdin is not None
        holder.stdin.close()
        holder.wait(timeout=10)


def test_a_session_start_hook_ends_within_its_start_budget_while_another_process_holds_the_rotation_lock(
    server: FakeServer, sandbox: dict[str, str], tmp_path: Path
) -> None:
    """The lock waits only as long as the hook's rotation budget: past it, the hook starts its session with the token
    it has, which stays valid, instead of waiting out a CLI command's whole rotation."""
    data = _device(server, sandbox, rotated_ago=2 * 24 * 3600)
    rotations = _rotating(server)
    payload = json.loads((FIXTURES / "claude-code-2.1.353" / "SessionStart.json").read_bytes())
    payload.update(session_id="host-waiting", cwd=str(tmp_path))
    command = [*_launcher(), "hook", "claude-code", "session-start"]

    with _held_elsewhere(data, server.origin, sandbox):
        started = time.monotonic()
        subprocess.run(
            command,
            input=json.dumps(payload).encode(),
            env={**os.environ, **sandbox, "CLAUDECODE": "1"},
            capture_output=True,
            timeout=30,
            check=True,
        )
        took = time.monotonic() - started

    starts = [request for request in server.requests if request.path == "/v1/sessions"]
    assert took < START_BUDGET, f"the session-start hook took {took:.2f} s with the rotation lock held elsewhere"
    assert (rotations, [request.headers["authorization"] for request in starts]) == ([], [f"Bearer {OLD}"])


def test_mcp_headers_waits_for_the_rotation_lock_no_longer_than_a_hook_would(
    server: FakeServer, sandbox: dict[str, str], tmp_path: Path
) -> None:
    """The host runs the header helper within its own timeout, as it runs a hook, so its rotation gets a hook's
    budget, the lock's wait included."""
    data = _device(server, sandbox, rotated_ago=2 * 24 * 3600)
    rotations = _rotating(server)
    server.routes[("POST", "/v1/sessions")] = Reply(
        201, {**STARTED, "session_token": {"token": "btn_ses_mcp", "token_info": {}}}
    )
    out = io.StringIO()

    with _held_elsewhere(data, server.origin, sandbox):
        started = time.monotonic()
        environment = {**sandbox, "CLAUDE_CODE_MCP_SERVER_URL": f"{server.origin}/mcp"}  # the host's own session
        code = run(["mcp-headers"], Context(environment, out=out, err=io.StringIO(), cwd=str(tmp_path)))
        took = time.monotonic() - started

    assert (code, json.loads(out.getvalue()), rotations) == (0, {"Authorization": "Bearer btn_ses_mcp"}, [])
    assert took < START_BUDGET, f"mcp-headers took {took:.2f} s with the rotation lock held elsewhere"


@pytest.mark.parametrize("failed_ago", [0.0, SKIP_SECONDS + 1], ids=["skip", "probe"])
def test_no_rotation_is_sent_while_the_outage_window_keeps_the_network_off(
    server: FakeServer, sandbox: dict[str, str], failed_ago: float
) -> None:
    """During an outage each use would otherwise pay a rotation's whole budget before the event skips the network;
    the probe after the skip is the delivery's, never the rotation's."""
    data = _device(server, sandbox, rotated_ago=2 * 24 * 3600)
    rotations = _rotating(server)
    now = time.time()
    OutageWindow(data, server.origin).failed(now=now - failed_ago)

    token = rotation.rotate_if_due(data, server.origin, OLD, sandbox, now=now, budget=1.5)

    assert (token, rotations) == (OLD, [])


def test_a_rotation_baton_does_not_answer_opens_the_outage_window(server: FakeServer, sandbox: dict[str, str]) -> None:
    data = _device(server, sandbox, rotated_ago=2 * 24 * 3600)
    server.routes[("POST", "/v1/tokens/current:rotate")] = Reply(200, {"token": NEW}, delay=3.0)
    now = time.time()

    token = rotation.rotate_if_due(data, server.origin, OLD, sandbox, now=now, budget=0.3)

    assert (token, OutageWindow(data, server.origin).state(now=now)) == (OLD, "skip")
