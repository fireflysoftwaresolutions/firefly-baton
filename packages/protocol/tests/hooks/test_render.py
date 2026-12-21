"""What the CLI prints for each canonical event and answer, per host (contracts/hooks.md, C-DX-10)."""

from __future__ import annotations

import json

import pytest

from baton_protocol.hooks import EventName
from baton_protocol.hooks.render import RenderHost, render


@pytest.mark.parametrize("host", ["claude-code", "codex"])
def test_a_deny_places_the_server_text_as_the_permission_reason(host: RenderHost) -> None:
    out = render(host, "edit.intent", "deny", "baton: notes.txt is held by Ana")

    assert json.loads(out) == {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": "baton: notes.txt is held by Ana",
        }
    }


@pytest.mark.parametrize("host", ["claude-code", "codex"])
def test_a_warn_allows_with_the_reason(host: RenderHost) -> None:
    out = render(host, "edit.intent", "warn", "baton: Ben edits this file too")

    assert json.loads(out)["hookSpecificOutput"] == {
        "hookEventName": "PreToolUse",
        "permissionDecision": "allow",
        "permissionDecisionReason": "baton: Ben edits this file too",
    }


def test_an_allow_with_nothing_to_say_prints_an_empty_object() -> None:
    assert render("claude-code", "edit.intent", "allow", "") == "{}"


@pytest.mark.parametrize(
    ("event", "host_event"),
    [("session.start", "SessionStart"), ("turn.start", "UserPromptSubmit"), ("edit.done", "PostToolUse")],
)
def test_context_events_carry_the_text_as_additional_context(event: EventName, host_event: str) -> None:
    out = render("codex", event, "allow", "baton session: ses_01")

    assert json.loads(out) == {
        "hookSpecificOutput": {"hookEventName": host_event, "additionalContext": "baton session: ses_01"}
    }


@pytest.mark.parametrize("event", ["turn.end", "agent.start", "agent.stop", "session.end"])
def test_events_without_an_answer_print_an_empty_object(event: EventName) -> None:
    assert render("claude-code", event, "deny", "ignored text") == "{}"


def test_context_events_without_text_print_an_empty_object() -> None:
    assert render("claude-code", "session.start", "allow", "") == "{}"


def test_the_output_is_ascii_only_with_non_ascii_text_escaped() -> None:
    out = render("claude-code", "edit.intent", "deny", "baton: Ana María holds «src/ä.py»")

    assert out.isascii()
    assert json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"] == "baton: Ana María holds «src/ä.py»"


def test_a_degraded_host_falls_back_to_deny_or_nothing() -> None:
    assert render("claude-code", "edit.intent", "warn", "text", degraded=True) == "{}"
    assert render("claude-code", "edit.done", "allow", "text", degraded=True) == "{}"
    assert (
        json.loads(render("claude-code", "edit.intent", "deny", "no", degraded=True))["hookSpecificOutput"][
            "permissionDecision"
        ]
        == "deny"
    )


def test_a_deny_without_text_still_gives_the_model_a_reason() -> None:
    out = json.loads(render("codex", "edit.intent", "deny", ""))

    assert out["hookSpecificOutput"]["permissionDecisionReason"].startswith("baton:")
