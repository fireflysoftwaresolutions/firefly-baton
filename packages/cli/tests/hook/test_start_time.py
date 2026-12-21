"""The hook start path: light imports and the network reached within 100 ms of process start (ADR 0008, NFR-3).

lint-imports rule 6 checks the module-level imports; these tests run the real ``baton hook`` process and check what
it loads before its network call and how long it takes to get there.
"""

from __future__ import annotations

import json
import os
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

import pytest
from baton_cli_testing.fake_server import FakeServer, Reply

from baton_cli.hook.cache import SessionCache

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "hosts"
SESSION = "ses_01jfb0q4z6x8n2m4k6h8g0f2d4"
HEAVY = ("httpx", "keyring", "platformdirs", "baton_sdk", "argparse")
ANSWER = {
    "decision": "allow",
    "text": "",
    "conflicts": [],
    "options": [],
    "granted": [],
    "lost": [],
    "notices": [],
    "lessons": [],
    "session": None,
    "policy": None,
    "coordinated": True,
}


def _launcher() -> list[str]:
    script = Path(sys.executable).parent / ("baton.exe" if os.name == "nt" else "baton")
    return [str(script)] if script.exists() else [sys.executable, "-m", "baton_cli"]


def _prepared(server: FakeServer, sandbox: dict[str, str], tmp_path: Path) -> tuple[dict[str, str], bytes]:
    """A live session in the cache and an environment token, so the hook goes straight to the event call."""
    repository = tmp_path / "repo"
    repository.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repository, check=True)
    payload = json.loads((FIXTURES / "claude-code-2.1.353" / "PreToolUse.Edit.json").read_bytes())
    payload["cwd"] = str(repository)
    payload["tool_input"]["file_path"] = str(repository / "notes.txt")
    cache = SessionCache.open(Path(sandbox["BATON_DATA_DIR"]), "claude-code", payload["session_id"])
    cache.update(lambda data: data.update(session=SESSION, origin=server.origin, coordinated=True))
    server.routes[("POST", f"/v1/sessions/{SESSION}/events")] = Reply(200, ANSWER)
    environment = {
        **os.environ,
        **sandbox,
        "BATON_TOKEN": "btn_svc_test",
        "BATON_URL": server.origin,
        "CLAUDECODE": "1",
    }
    environment.pop("PYTHON_KEYRING_BACKEND", None)
    return environment, json.dumps(payload).encode()


def test_the_hook_loads_nothing_heavy_before_its_network_call(
    server: FakeServer, sandbox: dict[str, str], tmp_path: Path
) -> None:
    environment, payload = _prepared(server, sandbox, tmp_path)

    run = subprocess.run(
        [sys.executable, "-X", "importtime", "-m", "baton_cli", "hook", "claude-code", "pre-tool"],
        input=payload,
        env=environment,
        capture_output=True,
        timeout=20,
        check=True,
    )

    loaded = {line.split("|")[-1].strip().split(".")[0] for line in run.stderr.decode().splitlines() if "|" in line}
    assert json.loads(run.stdout) == {}
    assert len(server.requests) == 1
    assert sorted(name for name in HEAVY if name in loaded) == []


@pytest.mark.skipif(shutil.which("git") is None, reason="the hook resolves the repository with git")
def test_the_hook_reaches_the_network_within_100_ms_of_starting(
    server: FakeServer, sandbox: dict[str, str], tmp_path: Path
) -> None:
    environment, payload = _prepared(server, sandbox, tmp_path)
    command = [*_launcher(), "hook", "claude-code", "pre-tool"]
    subprocess.run(command, input=payload, env=environment, capture_output=True, timeout=20, check=True)  # warm caches

    delays: list[float] = []
    for attempt in range(5):
        fresh = json.loads(payload)
        fresh["tool_use_id"] = f"toolu_01StartTime{attempt:013d}"  # a new tool use each time: no dedupe answer
        arrivals = len(server.arrivals)
        started = time.monotonic()
        subprocess.run(
            command, input=json.dumps(fresh).encode(), env=environment, capture_output=True, timeout=20, check=True
        )
        delays.append(server.arrivals[arrivals] - started)

    median = statistics.median(delays)
    assert median < 0.100, f"median {median * 1000:.0f} ms from process start to the network call: {delays}"
