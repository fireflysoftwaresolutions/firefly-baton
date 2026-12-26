"""Which agent host sent a hook payload, from the payload and the environment (ADR 0008 point 3, R12.9).

The hook command that ran is never evidence: VS Code runs Claude Code hook files for Copilot sessions, and one hook
file can fire under several hosts. The rules, in order:

1. Payload signals of both hosts at once: ``unknown``.
2. Payload and environment name different hosts: ``unknown``.
3. Claude Code's payload signals without ``CLAUDECODE=1``: ``unknown``. VS Code hands Copilot's payloads to Claude Code
   hook files in Claude Code's format, so the shape alone never says Claude Code ran the hook.
4. Payload signals of one host: that host, detected by ``payload``.
5. No payload signal, the environment names one host: that host, detected by ``environment``.
6. Otherwise ``unknown``: a host is never guessed. An unknown host is recorded as ``declared``: only the hook's own
   argument names a host.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import NamedTuple

from baton_protocol.hooks.event import DetectedBy, HostKind

_CLAUDE_ONLY_KEYS = frozenset(
    {"prompt_id", "effort", "context_window", "agent_transcript_path", "session_title", "prompt_cache_likely_expired"}
)
_CODEX_ONLY_KEYS = frozenset({"turn_id", "tool_target_is_remote"})
_CLAUDE_ENVIRONMENT = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")
_CODEX_ENVIRONMENT = ("CODEX_HOME", "CODEX_SANDBOX", "CODEX_THREAD_ID")


class Detection(NamedTuple):
    kind: HostKind
    detected_by: DetectedBy


UNKNOWN = Detection("unknown", "declared")


def payload_signals(payload: Mapping[str, object]) -> set[HostKind]:
    """The hosts whose payload shape this payload shows."""
    hosts: set[HostKind] = set()
    keys = set(payload)
    if keys & _CLAUDE_ONLY_KEYS:
        hosts.add("claude-code")
    if keys & _CODEX_ONLY_KEYS:
        hosts.add("codex")
    tool_use_id = payload.get("tool_use_id")
    if isinstance(tool_use_id, str):
        if tool_use_id.startswith("toolu_"):
            hosts.add("claude-code")
        elif tool_use_id.startswith(("exec-", "call_")):
            hosts.add("codex")
    transcript = payload.get("transcript_path")
    if isinstance(transcript, str):
        folder = transcript.replace("\\", "/").lower()
        if "/.claude/projects/" in folder:
            hosts.add("claude-code")
        if "/.codex/sessions/" in folder or ("/sessions/" in folder and "/rollout-" in folder):
            hosts.add("codex")
    return hosts


def environment_signals(environment: Mapping[str, str]) -> set[HostKind]:
    """The hosts whose variables are set in the hook's environment."""
    hosts: set[HostKind] = set()
    if environment.get("CLAUDECODE") == "1" or environment.get(_CLAUDE_ENVIRONMENT[1]):
        hosts.add("claude-code")
    if any(environment.get(name) for name in _CODEX_ENVIRONMENT):
        hosts.add("codex")
    return hosts


def detect_host(payload: Mapping[str, object], environment: Mapping[str, str]) -> Detection:
    """Apply the module's rules to one payload and the hook's environment."""
    shape = payload_signals(payload)
    if len(shape) > 1:
        return UNKNOWN
    variables = environment_signals(environment)
    from_environment = next(iter(variables)) if len(variables) == 1 else None
    if shape:
        from_payload = next(iter(shape))
        if from_environment is not None and from_environment != from_payload:
            return UNKNOWN
        if from_payload == "claude-code" and environment.get("CLAUDECODE") != "1":
            return UNKNOWN
        return Detection(from_payload, "payload")
    if from_environment is not None:
        return Detection(from_environment, "environment")
    return UNKNOWN
