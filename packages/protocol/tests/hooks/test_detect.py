"""Host detection from the payload and the environment, never from the hook that ran (ADR 0008, R12.9)."""

from __future__ import annotations

import pytest

from baton_protocol.hooks.detect import detect_host

CLAUDE_PRE_TOOL = {
    "session_id": "00000000-0000-4000-8000-000000000001",
    "transcript_path": "/Users/dev/.claude/projects/-Users-dev-src-demo/00000000-0000-4000-8000-000000000001.jsonl",
    "cwd": "/Users/dev/src/demo",
    "hook_event_name": "PreToolUse",
    "tool_name": "Edit",
    "tool_input": {"file_path": "/Users/dev/src/demo/notes.txt"},
    "tool_use_id": "toolu_01Fixture0000000000000001",
}
CODEX_PRE_TOOL = {
    "session_id": "00000000-0000-7000-8000-000000000005",
    "turn_id": "00000000-0000-7000-8000-000000000006",
    "transcript_path": "/Users/dev/.codex/sessions/2026/12/21/rollout-2026-12-21T13-18-53-x.jsonl",
    "cwd": "/Users/dev/src/demo",
    "hook_event_name": "PreToolUse",
    "tool_name": "apply_patch",
    "tool_input": {"command": "*** Begin Patch\n*** End Patch"},
    "tool_use_id": "exec-00000000-0000-4000-8000-000000000007",
    "tool_target_is_remote": False,
}
CLAUDE_ENV = {"CLAUDECODE": "1", "CLAUDE_CODE_ENTRYPOINT": "cli"}
CODEX_ENV = {"CODEX_THREAD_ID": "00000000-0000-7000-8000-000000000005"}
BARE = {"session_id": "s", "hook_event_name": "PreToolUse", "tool_name": "Edit", "tool_input": {}}


def test_a_claude_code_payload_is_detected_from_its_shape() -> None:
    assert detect_host(CLAUDE_PRE_TOOL, CLAUDE_ENV) == ("claude-code", "payload")


def test_a_codex_payload_is_detected_from_its_shape() -> None:
    assert detect_host(CODEX_PRE_TOOL, CODEX_ENV) == ("codex", "payload")


def test_the_payload_wins_over_the_hook_that_ran() -> None:
    """AC-145 (in part: no Copilot payload): The host is read from the payload."""
    assert detect_host(CODEX_PRE_TOOL, {}) == ("codex", "payload")


def test_payload_and_environment_that_disagree_give_unknown() -> None:
    assert detect_host(CLAUDE_PRE_TOOL, CODEX_ENV) == ("unknown", "declared")


def test_a_shapeless_payload_falls_back_to_the_environment() -> None:
    assert detect_host(BARE, CLAUDE_ENV) == ("claude-code", "environment")


def test_a_shapeless_payload_without_a_host_environment_is_never_guessed() -> None:
    # VS Code runs Claude Code hook files for Copilot sessions: such a payload must stay unknown.
    assert detect_host(BARE, {"VSCODE_PID": "4242"}) == ("unknown", "declared")


def test_both_hosts_in_the_environment_leave_the_decision_to_the_payload() -> None:
    both = {**CLAUDE_ENV, "CODEX_HOME": "/Users/dev/.codex"}

    assert detect_host(CLAUDE_PRE_TOOL, both) == ("claude-code", "payload")
    assert detect_host(BARE, both) == ("unknown", "declared")


def test_mixed_shape_signals_give_unknown() -> None:
    mixed = {**CLAUDE_PRE_TOOL, "turn_id": "t-1"}

    assert detect_host(mixed, CLAUDE_ENV) == ("unknown", "declared")


@pytest.mark.parametrize(
    "transcript",
    [
        "C:\\Users\\dev\\.claude\\projects\\x\\00000000.jsonl",
        "/home/dev/.claude/projects/-home-dev-repo/s.jsonl",
    ],
)
def test_a_claude_transcript_folder_is_a_claude_signal_on_every_platform(transcript: str) -> None:
    payload = {"session_id": "s", "hook_event_name": "SessionStart", "transcript_path": transcript}

    assert detect_host(payload, {}) == ("claude-code", "payload")


def test_a_codex_rollout_transcript_is_a_codex_signal() -> None:
    payload = {
        "session_id": "s",
        "hook_event_name": "SessionStart",
        "transcript_path": "C:\\probe\\codex\\sessions\\2026\\11\\15\\rollout-<id>.jsonl",
    }

    assert detect_host(payload, {}) == ("codex", "payload")
