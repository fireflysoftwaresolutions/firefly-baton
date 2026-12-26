"""``host.cloud`` (contracts/hooks.md, "Cloud sessions"): a hook running in Claude Code on the web or one of its cloud
sessions says so, ``CLAUDE_CODE_REMOTE=true`` in its environment, and the field is omitted everywhere else."""

from __future__ import annotations

import json

import pytest

from baton_protocol.hooks import Client, HookEvent, Repo
from baton_protocol.hooks.parse import ParseContext, parse_payload

CONTEXT = ParseContext(
    root="/home/user/payments",
    repo=Repo(remote="github.com/acme/payments", branch="main", head=None),
    client=Client(seq=1, idempotency_key="unassigned"),
    case_insensitive=False,
    exists=lambda _: True,
)


START = {
    "session_id": "00000000-0000-4000-8000-000000000001",
    "transcript_path": "/root/.claude/projects/-home-user-payments/00000000-0000-4000-8000-000000000001.jsonl",
    "cwd": "/home/user/payments",
    "hook_event_name": "SessionStart",
    "source": "startup",
}
"""Claude Code's SessionStart payload, as a cloud session's VM gives it."""


def started(environment: dict[str, str]) -> HookEvent:
    """The event of ``START`` in a hook Claude Code ran, ``CLAUDECODE=1`` with ``environment``."""
    parsed = parse_payload(START, {"CLAUDECODE": "1", **environment}, CONTEXT, declared="claude-code")
    assert isinstance(parsed, HookEvent), parsed
    return parsed


def test_a_claude_code_hook_in_a_cloud_says_it_runs_there() -> None:
    event = started({"CLAUDE_CODE_REMOTE": "true"})

    assert event.host.cloud is True
    assert event.to_json()["host"]["cloud"] is True  # type: ignore[index]
    assert HookEvent.from_json(json.loads(json.dumps(event.to_json()))) == event


@pytest.mark.parametrize(
    "environment",
    [{}, {"CLAUDE_CODE_REMOTE": "false"}, {"CLAUDE_CODE_REMOTE": "1"}],
    ids=["unset", "false", "not true"],
)
def test_a_hook_outside_a_cloud_omits_the_field(environment: dict[str, str]) -> None:
    event = started(environment)

    assert event.host.cloud is False
    assert "cloud" not in event.to_json()["host"]  # type: ignore[operator]


def test_reading_refuses_a_cloud_that_is_not_a_boolean() -> None:
    wire = started({"CLAUDE_CODE_REMOTE": "true"}).to_json()
    wire["host"]["cloud"] = "true"  # type: ignore[index]

    with pytest.raises(ValueError, match=r"host\.cloud"):
        HookEvent.from_json(wire)
