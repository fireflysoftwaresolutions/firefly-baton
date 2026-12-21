"""The simulated hosts deliver the recorded payloads as Claude Code and Codex do, and obey the answers as they do.

A recorder stands in for ``baton`` on the machine's PATH; the answers it prints are the DevEx engineer's recorded
answer fixtures, and the hook tables are the plugin manifests of contracts/packaging.md.
"""

from __future__ import annotations

import json
import os
import secrets
import sys
from pathlib import Path
from typing import Any

import pytest

from e2e.harness.cli import ClientMachine, scripts_directory
from e2e.harness.hosts import FixtureSet, HookTable, HostKind, SimulatedHost
from e2e.harness.paths import HOST_FIXTURES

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


def simulated(kind: HostKind, recorder: Recorder, tmp_path: Path, *, timeout: float = 5.0) -> SimulatedHost:
    machine = ClientMachine(
        tmp_path / "machine",
        "http://127.0.0.1:9",
        device_token=f"btn_dev_{secrets.token_hex(8)}",
        extra=recorder.environment(),
    )
    root = tmp_path / "Ana María" / "payments"
    (root / "src" / "api").mkdir(parents=True)
    (root / "src" / "api" / "users.py").write_text("def refund():\n    return 0\n", encoding="utf-8")
    return SimulatedHost(kind, machine, root, hooks=plugin_table(kind, timeout=timeout))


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


def test_codex_creates_a_file_with_an_add_patch(recorder: Recorder, tmp_path: Path) -> None:
    host = simulated("codex", recorder, tmp_path)
    call = host.create("src/api/new.py", "x = 1\n")
    patch = json.loads(recorder.runs()[0]["stdin"])["tool_input"]["command"]
    assert f"*** Add File: {host.root / 'src' / 'api' / 'new.py'}" in patch
    assert (call.applied, (host.root / "src/api/new.py").read_text(encoding="utf-8")) == (True, "x = 1\n")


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
