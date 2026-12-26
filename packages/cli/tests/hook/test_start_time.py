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
from baton_cli.hook.entry import AFTER_NETWORK, EVENT_BUDGET
from baton_cli.hook.outage import OutageWindow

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


PAST_THE_NETWORK_STARTS = 5.0
"""What a hook may spend outside its network wait, in starts of this machine's own Python: the interpreter's own
start and the answer take about 2 of them; a start-up counted on top of the budget adds the 100 ms kept out of it
(``AFTER_NETWORK``), 7 more where Python starts in 14 ms, as on an idle Mac."""
PYTHON_STARTS = 3.6
"""The outage budget in starts of this machine's own Python: 50 ms where it starts in 14 ms, as on an idle Mac."""


@pytest.mark.skipif(shutil.which("git") is None, reason="the hook resolves the repository with git")
def test_a_hook_gives_up_on_a_silent_server_within_its_budget_from_process_start(
    server: FakeServer, sandbox: dict[str, str], tmp_path: Path
) -> None:
    """AC-483: NFR-4: the hook call as the host times it (process start to exit) ends within 1.5 s when baton never
    answers, so the start-up and the repository facts before the network call come out of the budget, not on top of it.

    The network gives up 100 ms before the budget ends (``AFTER_NETWORK``), which leaves the interpreter's own start
    and the answer after it. That part is counted in starts of this machine's own Python, timed in the same loop, so
    a machine busy with other work slows both alike.
    """
    environment, payload = _prepared(server, sandbox, tmp_path)
    server.routes[("POST", f"/v1/sessions/{SESSION}/events")] = Reply(200, ANSWER, delay=5.0)  # accepts, never answers
    command = [*_launcher(), "hook", "claude-code", "pre-tool"]
    window = OutageWindow(Path(sandbox["BATON_DATA_DIR"]), server.origin)

    hook: list[float] = []
    bare: list[float] = []
    answers: list[dict[str, str]] = []
    for attempt in range(3):
        window.recovered()  # each call meets the silent server, never the outage window the last one opened
        started = time.monotonic()
        subprocess.run([sys.executable, "-c", "pass"], env=environment, capture_output=True, timeout=20, check=True)
        bare.append(time.monotonic() - started)
        started = time.monotonic()
        run = subprocess.run(
            command, input=_fresh(payload, attempt), env=environment, capture_output=True, timeout=20, check=True
        )
        hook.append(time.monotonic() - started)
        answers.append(json.loads(run.stdout)["hookSpecificOutput"])

    past_the_network = statistics.median(hook) - (EVENT_BUDGET - AFTER_NETWORK)
    starts = past_the_network / statistics.median(bare)
    assert {
        (answer["permissionDecision"], "baton unreachable" in answer["permissionDecisionReason"]) for answer in answers
    } == {("allow", True)}
    assert starts < PAST_THE_NETWORK_STARTS, (
        f"the hook ran {past_the_network * 1000:.0f} ms ({starts:.1f} Python starts) past its network wait: "
        f"hook {[round(t * 1000) for t in hook]} ms, python -c pass {[round(t * 1000) for t in bare]} ms"
    )


ANSWER_DELAY = 0.100
PAST_THE_ANSWER_STARTS = 14.3
"""What a hook may spend beyond baton's answer time, in starts of this machine's own Python: 200 ms (NFR-4) where
Python starts in 14 ms, as on an idle Mac."""


@pytest.mark.skipif(shutil.which("git") is None, reason="the hook resolves the repository with git")
def test_a_hook_whose_server_answers_in_100_ms_ends_within_200_ms_more(
    server: FakeServer, sandbox: dict[str, str], tmp_path: Path
) -> None:
    """AC-483: NFR-4: a hook call ends within its network time plus 200 ms, counted from process start to exit as
    the host times it; the 200 ms are counted in starts of this machine's own Python, so a busy machine slows both
    alike."""
    environment, payload = _prepared(server, sandbox, tmp_path)
    server.routes[("POST", f"/v1/sessions/{SESSION}/events")] = Reply(200, ANSWER, delay=ANSWER_DELAY)
    command = [*_launcher(), "hook", "claude-code", "pre-tool"]
    subprocess.run(command, input=payload, env=environment, capture_output=True, timeout=20, check=True)  # warm caches

    hook: list[float] = []
    bare: list[float] = []
    for attempt in range(5):
        started = time.monotonic()
        subprocess.run([sys.executable, "-c", "pass"], env=environment, capture_output=True, timeout=20, check=True)
        bare.append(time.monotonic() - started)
        started = time.monotonic()
        run = subprocess.run(
            command, input=_fresh(payload, attempt), env=environment, capture_output=True, timeout=20, check=True
        )
        hook.append(time.monotonic() - started)
        assert json.loads(run.stdout) == {}, "the answer is baton's allow, not an outage's"

    starts = (statistics.median(hook) - ANSWER_DELAY) / statistics.median(bare)
    assert starts < PAST_THE_ANSWER_STARTS, (
        f"the hook ran {(statistics.median(hook) - ANSWER_DELAY) * 1000:.0f} ms ({starts:.1f} Python starts) past "
        f"baton's answer time: hook {[round(t * 1000) for t in hook]} ms, "
        f"python -c pass {[round(t * 1000) for t in bare]} ms"
    )


def _outage(server: FakeServer, sandbox: dict[str, str], tmp_path: Path) -> tuple[dict[str, str], bytes]:
    """A live session and an outage of a moment ago: the next calls skip the network for 30 seconds."""
    environment, payload = _prepared(server, sandbox, tmp_path)
    OutageWindow(Path(sandbox["BATON_DATA_DIR"]), server.origin).failed(now=time.time())
    command = [*_launcher(), "hook", "claude-code", "pre-tool"]
    subprocess.run(command, input=payload, env=environment, capture_output=True, timeout=20, check=True)  # warm caches
    return environment, payload


def _fresh(payload: bytes, attempt: int) -> bytes:
    fresh = json.loads(payload)
    fresh["tool_use_id"] = f"toolu_01Outage{attempt:016d}"  # a new tool use each time: no dedupe answer
    return json.dumps(fresh).encode()


@pytest.mark.skipif(shutil.which("git") is None, reason="the hook resolves the repository with git")
def test_during_an_outage_the_hooks_decision_comes_within_50_ms_of_its_start(
    server: FakeServer, sandbox: dict[str, str], tmp_path: Path
) -> None:
    """AC-40 (D412): the decision within 50 ms of the hook's start, on top of the interpreter's own start; the hook
    says when it answered under BATON_DEBUG, which is what an end-to-end check reads (OQ-133).

    Counted in starts of this machine's own Python, as the other budgets here: 50 ms is 3.6 starts of 14 ms."""
    environment, payload = _outage(server, sandbox, tmp_path)
    environment["BATON_DEBUG"] = "1"
    command = [*_launcher(), "hook", "claude-code", "pre-tool"]

    decisions: list[float] = []
    bare: list[float] = []
    for attempt in range(7):
        started = time.monotonic()
        subprocess.run([sys.executable, "-c", "pass"], env=environment, capture_output=True, timeout=20, check=True)
        bare.append(time.monotonic() - started)
        run = subprocess.run(
            command, input=_fresh(payload, 50 + attempt), env=environment, capture_output=True, timeout=20, check=True
        )
        lines = [line for line in run.stderr.decode().splitlines() if line.startswith(ANSWERED)]
        decisions.append(float(lines[-1].removeprefix(ANSWERED).split()[0]) / 1000)

    starts = statistics.median(decisions) / statistics.median(bare)
    assert server.requests == []
    assert starts < PYTHON_STARTS, (
        f"the decision took {starts:.1f} Python starts: {[round(t * 1000, 1) for t in decisions]} ms from the "
        f"hook's start, python -c pass {[round(t * 1000) for t in bare]} ms"
    )


ANSWERED = "baton debug: answered in "


@pytest.mark.skipif(shutil.which("git") is None, reason="the hook resolves the repository with git")
def test_during_an_outage_a_hook_loads_neither_the_network_nor_git(
    server: FakeServer, sandbox: dict[str, str], tmp_path: Path
) -> None:
    """What keeps an outage call short, whatever the machine: no HTTP client, no TLS, and no git process."""
    environment, payload = _outage(server, sandbox, tmp_path)

    run = subprocess.run(
        [sys.executable, "-X", "importtime", "-m", "baton_cli", "hook", "claude-code", "pre-tool"],
        input=_fresh(payload, 99),
        env=environment,
        capture_output=True,
        timeout=20,
        check=True,
    )

    loaded = {line.split("|")[-1].strip() for line in run.stderr.decode().splitlines() if "|" in line}
    assert sorted(loaded & {"http.client", "ssl", "subprocess"}) == []
    assert server.requests == []


@pytest.mark.skipif(shutil.which("git") is None, reason="the hook resolves the repository with git")
def test_during_an_outage_a_hook_answers_from_the_buffer_within_50_ms(
    server: FakeServer, sandbox: dict[str, str], tmp_path: Path
) -> None:
    """NFR-4: after a failure, the calls of the next 30 seconds skip the network and answer in under 50 ms, as the
    host times them (process start to exit), with the event buffered.

    Counted in starts of this machine's own Python, timed in the same loop, so a machine busy with other work slows
    both alike: an idle Mac starts it in 14 ms, which makes the 50 ms budget 3.6 starts.
    """
    environment, payload = _outage(server, sandbox, tmp_path)
    command = [*_launcher(), "hook", "claude-code", "pre-tool"]

    hook: list[float] = []
    bare: list[float] = []
    for attempt in range(7):
        started = time.monotonic()
        subprocess.run([sys.executable, "-c", "pass"], env=environment, capture_output=True, timeout=20, check=True)
        bare.append(time.monotonic() - started)
        started = time.monotonic()
        subprocess.run(
            command, input=_fresh(payload, attempt), env=environment, capture_output=True, timeout=20, check=True
        )
        hook.append(time.monotonic() - started)

    starts = statistics.median(hook) / statistics.median(bare)
    assert server.requests == []  # the network was skipped
    assert starts < PYTHON_STARTS, (
        f"an outage call took {starts:.1f} Python starts: hook {[round(t * 1000) for t in hook]} ms, "
        f"python -c pass {[round(t * 1000) for t in bare]} ms"
    )
