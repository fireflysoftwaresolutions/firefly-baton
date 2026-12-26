"""The simulated hosts deliver the recorded payloads as Claude Code and Codex do, and obey the answers as they do.

A recorder stands in for ``baton`` on the machine's PATH; the answers it prints are the DevEx engineer's recorded
answer fixtures, and the hook tables are the plugin manifests of contracts/packaging.md.
"""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import shutil
import signal
import subprocess
import sys
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any

import pytest

from e2e.harness import processes
from e2e.harness.cli import ClientMachine, scripts_directory
from e2e.harness.hosts import FixtureSet, HookTable, HostKind, SimulatedHost
from e2e.harness.paths import HOST_FIXTURES
from e2e.harness.tests.servers import http_server
from e2e.harness.waiting import eventually

RECORDER = Path(__file__).with_name("recorder.py")
CLAUDE_DENY = (HOST_FIXTURES / "claude-code-2.1.353" / "PreToolUse.Edit.answer.deny.json").read_text(encoding="utf-8")
CODEX_DENY = (HOST_FIXTURES / "codex-cli-0.177.4" / "PreToolUse.apply_patch.update.answer.deny.json").read_text(
    encoding="utf-8"
)
WORDS = {
    "SessionStart": "session-start",
    "UserPromptSubmit": "prompt",
    "PreToolUse": "pre-tool",
    "PostToolUse": "post-tool",
    "Stop": "stop",
    "SessionEnd": "session-end",
}


def plugin_table(host: HostKind, *, timeout: float = 5.0) -> HookTable:
    """The hook manifest of contracts/packaging.md for ``host``."""
    hooks: dict[str, list[dict[str, Any]]] = {}
    for event, word in WORDS.items():
        if host == "claude-code":
            hook: dict[str, Any] = {"type": "command", "command": "baton", "args": ["hook", host, word]}
        else:
            hook = {
                "type": "command",
                "command": f"baton hook codex {word}",
                "commandWindows": f"baton hook codex {word}",
            }
        hook.update({"timeout": timeout, "onFailure": "continue"})
        group: dict[str, Any] = {"hooks": [hook]}
        if event in {"PreToolUse", "PostToolUse"}:
            group["matcher"] = "Edit|Write|MultiEdit|NotebookEdit" if host == "claude-code" else "^apply_patch$"
        hooks[event] = [group]
    return HookTable.from_document(host, {"hooks": hooks})


class Recorder:
    def __init__(self, root: Path) -> None:
        self.bin = root / "bin"
        self.bin.mkdir()
        self.record = root / "record.jsonl"
        self.behavior = root / "behavior.json"
        self.answer({})
        if sys.platform == "win32":
            (self.bin / "baton.cmd").write_text(f'@"{sys.executable}" "{RECORDER}" %*\r\n', encoding="utf-8")
        else:
            launcher = self.bin / "baton"
            launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{RECORDER}" "$@"\n', encoding="utf-8")
            launcher.chmod(0o755)

    def answer(self, behavior: dict[str, dict[str, Any]]) -> None:
        self.behavior.write_text(json.dumps(behavior), encoding="utf-8")

    def runs(self) -> list[dict[str, Any]]:
        if not self.record.exists():
            return []
        return [json.loads(line) for line in self.record.read_text(encoding="utf-8").splitlines()]

    def environment(self) -> dict[str, str]:
        path = os.pathsep.join([str(self.bin), str(scripts_directory()), os.environ.get("PATH", "")])
        return {"PATH": path, "E2E_RECORD": str(self.record), "E2E_BEHAVIOR": str(self.behavior)}


@pytest.fixture
def recorder(tmp_path: Path) -> Recorder:
    return Recorder(tmp_path)


def simulated(
    kind: HostKind, recorder: Recorder, tmp_path: Path, *, timeout: float = 5.0, from_plugin: bool = False
) -> SimulatedHost:
    """A host in a fresh checkout; ``from_plugin`` runs the plugin manifest's hooks instead of the contract table."""
    machine = ClientMachine(
        tmp_path / "machine",
        "http://127.0.0.1:9",
        device_token=f"btn_dev_{secrets.token_hex(8)}",
        extra=recorder.environment(),
    )
    root = tmp_path / "Ana María" / "payments"
    (root / "src" / "api").mkdir(parents=True)
    (root / "src" / "api" / "users.py").write_text("def refund():\n    return 0\n", encoding="utf-8")
    return SimulatedHost(kind, machine, root, hooks=None if from_plugin else plugin_table(kind, timeout=timeout))


def test_claude_code_runs_the_plugin_command_without_a_shell(recorder: Recorder, tmp_path: Path) -> None:
    host = simulated("claude-code", recorder, tmp_path)
    host.start()
    run = recorder.runs()[0]
    payload = json.loads(run["stdin"])
    assert run["argv"] == ["hook", "claude-code", "session-start"]
    assert (payload["cwd"], payload["session_id"], payload["source"]) == (str(host.root), host.session_id, "startup")
    assert (run["env"]["CLAUDECODE"], run["env"]["CLAUDE_PROJECT_DIR"]) == ("1", str(host.root))


def test_the_transcript_path_is_rebound_to_this_machine(recorder: Recorder, tmp_path: Path) -> None:
    host = simulated("claude-code", recorder, tmp_path)
    host.start()
    transcript = json.loads(recorder.runs()[0]["stdin"])["transcript_path"]
    assert transcript.startswith(str(host.machine.home / ".claude" / "projects"))
    assert transcript.endswith(f"{host.session_id}.jsonl")
    assert "/Users/dev" not in transcript


def test_recorded_fields_reach_the_hook_unchanged(recorder: Recorder, tmp_path: Path) -> None:
    host = simulated("claude-code", recorder, tmp_path)
    host.edit("src/api/users.py", "return 0", "return 1")
    sent = json.loads(recorder.runs()[0]["stdin"])
    recorded = FixtureSet.load("claude-code").payload("PreToolUse.Edit")
    assert {key: sent[key] for key in ("model", "effort", "context_window")} == {
        key: recorded[key] for key in ("model", "effort", "context_window")
    }
    assert sent["tool_input"]["file_path"] == str(host.root / "src" / "api" / "users.py")


def test_an_edit_the_hook_denies_is_not_applied(recorder: Recorder, tmp_path: Path) -> None:
    recorder.answer({"pre-tool": {"stdout": CLAUDE_DENY}})
    host = simulated("claude-code", recorder, tmp_path)
    call = host.edit("src/api/users.py", "return 0", "return 1")
    assert (call.applied, (host.root / "src/api/users.py").read_text(encoding="utf-8")) == (
        False,
        "def refund():\n    return 0\n",
    )
    assert "held by Ana" in call.reason
    assert [run["argv"][2] for run in recorder.runs()] == ["pre-tool"]  # no post-tool hook after a refusal


def test_an_allowed_edit_changes_the_file_and_reports_the_same_tool_call(recorder: Recorder, tmp_path: Path) -> None:
    host = simulated("claude-code", recorder, tmp_path)
    call = host.edit("src/api/users.py", "return 0", "return 1")
    pre, post = (json.loads(run["stdin"]) for run in recorder.runs())
    assert (call.applied, (host.root / "src/api/users.py").read_text(encoding="utf-8")) == (
        True,
        "def refund():\n    return 1\n",
    )
    assert (post["hook_event_name"], post["tool_use_id"]) == ("PostToolUse", pre["tool_use_id"])
    assert post["tool_response"]["filePath"] == str(host.root / "src" / "api" / "users.py")


def test_a_hook_that_outlives_its_timeout_lets_the_edit_run(recorder: Recorder, tmp_path: Path) -> None:
    recorder.answer({"pre-tool": {"seconds": 3, "stdout": CLAUDE_DENY}})
    host = simulated("claude-code", recorder, tmp_path, timeout=0.5)
    call = host.edit("src/api/users.py", "return 0", "return 1")
    assert (call.applied, call.pre[0].completed.timed_out) == (True, True)
    assert call.pre[0].completed.seconds < 3


def test_exit_code_two_blocks_the_edit_with_its_stderr(recorder: Recorder, tmp_path: Path) -> None:
    recorder.answer({"pre-tool": {"exit": 2, "stdout": ""}})
    host = simulated("claude-code", recorder, tmp_path)
    assert host.edit("src/api/users.py", "return 0", "return 1").applied is False


def test_codex_runs_hooks_through_a_shell_with_the_patch_paths(recorder: Recorder, tmp_path: Path) -> None:
    recorder.answer({"pre-tool": {"stdout": CODEX_DENY}})
    host = simulated("codex", recorder, tmp_path)
    call = host.edit("src/api/users.py", "return 0", "return 1")
    run = recorder.runs()[0]
    patch = json.loads(run["stdin"])["tool_input"]["command"]
    assert run["argv"] == ["hook", "codex", "pre-tool"]
    assert f"*** Update File: {host.root / 'src' / 'api' / 'users.py'}" in patch
    assert (run["env"]["CODEX_THREAD_ID"], call.applied) == (host.session_id, False)


def test_an_edit_names_its_file_as_the_agent_wrote_it(recorder: Recorder, tmp_path: Path) -> None:
    """An agent on Windows may name the file in another case, with a lowercase drive letter: the hook gets that
    text, not the harness's own path, while the file edited is the same one."""
    recorder.answer({"pre-tool": {"stdout": CODEX_DENY}})
    named = "c:\\Users\\Ana María\\payments\\Src\\API\\Users.py"
    for kind in ("codex", "claude-code"):
        host = simulated(kind, recorder, tmp_path / kind)
        host.edit("src/api/users.py", "return 0", "return 1", as_named=named)
    codex, claude = (json.loads(run["stdin"])["tool_input"] for run in recorder.runs())
    assert f"*** Update File: {named}\n" in codex["command"]
    assert claude["file_path"] == named


def test_codex_creates_a_file_with_an_add_patch(recorder: Recorder, tmp_path: Path) -> None:
    host = simulated("codex", recorder, tmp_path)
    call = host.create("src/api/new.py", "x = 1\n")
    patch = json.loads(recorder.runs()[0]["stdin"])["tool_input"]["command"]
    assert f"*** Add File: {host.root / 'src' / 'api' / 'new.py'}" in patch
    assert (call.applied, (host.root / "src/api/new.py").read_text(encoding="utf-8")) == (True, "x = 1\n")


# contracts/packaging.md (the Claude Code JSON) and contracts/hooks.md (the Codex timeouts): event → word, timeout.
CONTRACT_HOOKS: dict[HostKind, dict[str, tuple[str, float]]] = {
    "claude-code": {
        "SessionStart": ("session-start", 10),
        "UserPromptSubmit": ("prompt", 5),
        "PreToolUse": ("pre-tool", 5),
        "PostToolUse": ("post-tool", 5),
        "Stop": ("stop", 5),
        "SessionEnd": ("session-end", 3),
        "SubagentStart": ("subagent-start", 5),
        "SubagentStop": ("subagent-stop", 5),
    },
    "codex": {
        "SessionStart": ("session-start", 5),
        "UserPromptSubmit": ("prompt", 5),
        "PreToolUse": ("pre-tool", 5),
        "PostToolUse": ("post-tool", 5),
        "Stop": ("stop", 5),
        "SessionEnd": ("session-end", 1),
        "SubagentStart": ("subagent-start", 5),
        "SubagentStop": ("subagent-stop", 5),
    },
}
EDIT_MATCHERS: dict[HostKind, str] = {"claude-code": "Edit|Write|MultiEdit|NotebookEdit", "codex": "^apply_patch$"}


def _shipped(host: HostKind) -> dict[str, tuple[str | None, str, tuple[str, ...] | None, str | None, float]]:
    return {
        command.event: (command.matcher, command.command, command.args, command.windows_command, command.timeout)
        for command in HookTable.from_plugin(host).commands
    }


def test_the_claude_code_plugin_declares_the_contract_hooks() -> None:
    expected = {
        event: (
            EDIT_MATCHERS["claude-code"] if event in {"PreToolUse", "PostToolUse"} else None,
            "baton",
            ("hook", "claude-code", word),
            None,
            timeout,
        )
        for event, (word, timeout) in CONTRACT_HOOKS["claude-code"].items()
    }
    assert _shipped("claude-code") == expected


def test_codex_runs_the_hooks_baton_hooks_install_writes_with_the_absolute_launcher() -> None:
    launcher = shutil.which("baton", path=str(scripts_directory()))
    assert launcher is not None
    expected = {}
    for event, (word, timeout) in CONTRACT_HOOKS["codex"].items():
        text = f"{Path(launcher).resolve()} hook codex {word}"
        matcher = EDIT_MATCHERS["codex"] if event in {"PreToolUse", "PostToolUse"} else None
        expected[event] = (matcher, text, None, text, timeout)
    assert _shipped("codex") == expected  # D312: the Codex plugin ships no hooks


def test_a_simulated_host_runs_its_plugins_hooks_by_default(recorder: Recorder, tmp_path: Path) -> None:
    host = simulated("claude-code", recorder, tmp_path, from_plugin=True)
    host.start()
    assert [run["argv"] for run in recorder.runs()] == [["hook", "claude-code", "session-start"]]


def test_the_matchers_select_edits_only(tmp_path: Path) -> None:
    claude, codex = plugin_table("claude-code"), plugin_table("codex")
    selected = {
        tool: len(claude.for_event("PreToolUse", tool))
        for tool in ("Edit", "Write", "NotebookEdit", "Read", "Bash", "TodoWrite")
    }
    assert selected == {"Edit": 1, "Write": 1, "NotebookEdit": 1, "Read": 0, "Bash": 0, "TodoWrite": 0}
    assert (len(codex.for_event("PreToolUse", "apply_patch")), len(codex.for_event("PreToolUse", "shell"))) == (1, 0)


def test_a_session_start_export_reaches_the_agents_shell(recorder: Recorder, tmp_path: Path) -> None:
    recorder.answer({"session-start": {"env_line": 'export BATON_SESSION="ses_01jfb0q4z6x8n2m4k6h8g0f2d4"'}})
    host = simulated("claude-code", recorder, tmp_path)
    host.start()
    assert host.bash_environment()["BATON_SESSION"] == "ses_01jfb0q4z6x8n2m4k6h8g0f2d4"


def test_the_hook_runs_in_the_checkout_with_the_machines_baton_settings(recorder: Recorder, tmp_path: Path) -> None:
    host = simulated("codex", recorder, tmp_path)
    host.start()
    run = recorder.runs()[0]
    assert (run["cwd"], run["env"]["BATON_TOKEN"]) == (str(host.root), host.machine.device_token)
    assert run["env"]["BATON_DATA_DIR"] == str(host.machine.data_dir)


def test_a_host_closes_only_a_session_that_is_still_open(recorder: Recorder, tmp_path: Path) -> None:
    host = simulated("claude-code", recorder, tmp_path)
    host.close()  # never started: nothing to end
    host.start()
    host.end()
    host.close()  # the scenario ended it itself
    host.start(source="resume")
    host.close()
    host.close()  # closed once
    assert [run["argv"][-1] for run in recorder.runs()] == [
        "session-start",
        "session-end",
        "session-start",
        "session-end",
    ]


SESSION = "ses_01jfb0q4z6x8n2m4k6h8g0f2d4"


def _session_server(paths: list[str]) -> type[BaseHTTPRequestHandler]:
    """baton as far as one session goes: it starts, takes heartbeats and ends; ``paths`` keeps what was sent."""

    class SessionServer(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.rfile.read(int(self.headers.get("content-length") or 0))
            paths.append(self.path)
            if self.path == "/v1/sessions":
                self._answer(201, {"session": {"id": SESSION, "project": {"key": "acme/payments"}}, "answer": {}})
            elif self.path.startswith(f"/v1/sessions/{SESSION}"):
                self._answer(204, None)
            else:
                self._answer(404, {"type": "about:blank", "status": 404})

        def _answer(self, status: int, body: object) -> None:
            data = b"" if body is None else json.dumps(body).encode("utf-8")
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, format: str, *args: Any) -> None:
            return

    return SessionServer


def _running(pid: int) -> bool:
    """Whether ``pid`` is a live process (a zombie is not), as the system's own process list says."""
    if processes.IS_WINDOWS:
        command = ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"]
        return f'"{pid}"' in subprocess.run(command, capture_output=True, text=True, check=False).stdout
    state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, check=False)
    return state.stdout.strip()[:1] not in ("", "Z")


def _heartbeat_pid(machine: ClientMachine) -> int | None:
    """The heartbeat's process id from the data directory's ``sessions/…pid``, written while it runs (hooks.md)."""
    for path in (machine.data_dir / "sessions").glob("*.pid"):
        text = path.read_text(encoding="utf-8").strip()
        if text.isdigit():
            return int(text)
    return None


def test_a_host_that_closes_ends_its_session_and_its_heartbeat_with_it(tmp_path: Path) -> None:
    """The suite's host is pytest, a Python process that the heartbeat walks past as a launcher of the hook, so a
    host the suite left open kept its heartbeat beating after the run, long after its server was gone."""
    paths: list[str] = []
    with http_server(_session_server(paths)) as port:
        token = f"btn_dev_{secrets.token_hex(8)}"
        machine = ClientMachine(tmp_path / "machine", f"http://127.0.0.1:{port}", device_token=token)
        root = tmp_path / "payments"
        root.mkdir()
        host = SimulatedHost("claude-code", machine, root)
        host.start()
        heartbeat = eventually(lambda: _heartbeat_pid(machine), timeout=10.0, what="the session's heartbeat to start")
        try:
            assert _running(heartbeat)
            host.close()
            eventually(lambda: True if not _running(heartbeat) else None, timeout=5.0, what="the heartbeat to stop")
        finally:
            if _running(heartbeat):
                if processes.IS_WINDOWS:
                    subprocess.run(["taskkill", "/F", "/PID", str(heartbeat)], capture_output=True, check=False)
                else:
                    with contextlib.suppress(ProcessLookupError):
                        os.kill(heartbeat, signal.SIGTERM)
    assert f"/v1/sessions/{SESSION}:end" in paths
