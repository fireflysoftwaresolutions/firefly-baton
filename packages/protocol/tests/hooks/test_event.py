"""The canonical hook event: its wire form (contracts/hooks.md, openapi.yaml HookEvent) and its validation."""

from __future__ import annotations

import json
from typing import Any, cast

import pytest

from baton_protocol.hooks import (
    Client,
    Done,
    HeldToken,
    HookEvent,
    Host,
    InvalidEventError,
    Move,
    PathEntry,
    Repo,
    Tool,
    Usage,
)

HEAD = "3cff637466e3a1b2c3d4e5f60718293a4b5c6d7e"


def _edit_intent() -> HookEvent:
    return HookEvent(
        event="edit.intent",
        host=Host(
            kind="claude-code",
            detected_by="payload",
            event_name="PreToolUse",
            session_id="eb6a40b4-c653-47cf-8c41-c0d38782d622",
            tool_use_id="toolu_013MofFNMLiBKEWQBZ92MDWd",
            permission_mode="bypassPermissions",
            model="claude-haiku-5-5",
        ),
        repo=Repo(remote="github.com/acme/payments", branch="main", head=HEAD),
        tool=Tool(name="Edit", kind="modify"),
        paths=(PathEntry(path="notes.txt", op="modify"),),
        held_tokens=(HeldToken(claim="clm_01jfb0q4z6x8n2m4k6h8g0f2d4", fencing_token=1042),),
        client=Client(seq=17, idempotency_key="ses_01jfb0q4z6x8n2m4k6h8g0f2d4:17", time="2026-12-21T10:02:03.120000Z"),
    )


def test_the_wire_form_matches_the_contract_example() -> None:
    wire = _edit_intent().to_json()

    assert wire == {
        "v": 1,
        "event": "edit.intent",
        "host": {
            "kind": "claude-code",
            "version": None,
            "detected_by": "payload",
            "event_name": "PreToolUse",
            "session_id": "eb6a40b4-c653-47cf-8c41-c0d38782d622",
            "agent_id": None,
            "agent_type": None,
            "tool_use_id": "toolu_013MofFNMLiBKEWQBZ92MDWd",
            "turn_id": None,
            "source": None,
            "permission_mode": "bypassPermissions",
            "model": "claude-haiku-5-5",
        },
        "repo": {"remote": "github.com/acme/payments", "branch": "main", "head": HEAD},
        "tool": {"name": "Edit", "kind": "modify"},
        "paths": [{"path": "notes.txt", "op": "modify", "is_dir": False}],
        "held_tokens": [{"claim": "clm_01jfb0q4z6x8n2m4k6h8g0f2d4", "fencing_token": 1042}],
        "done": None,
        "usage": None,
        "client": {
            "seq": 17,
            "time": "2026-12-21T10:02:03.120000Z",
            "idempotency_key": "ses_01jfb0q4z6x8n2m4k6h8g0f2d4:17",
        },
    }


def test_optional_counters_appear_only_when_they_carry_something() -> None:
    event = _edit_intent()
    counted = HookEvent(**{**_fields(event), "outside_count": 2, "unknown_keys": ("a", "b")})

    assert "outside_count" not in event.to_json()
    assert "unknown_keys" not in event.to_json()
    assert counted.to_json()["outside_count"] == 2
    assert counted.to_json()["unknown_keys"] == ["a", "b"]


def test_a_done_record_uses_from_and_to_for_moves() -> None:
    done = Done(
        outcome="ok",
        duration_ms=2,
        content_hashes={"b.py": "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"},
        moves=(Move(source="a.py", target="b.py"),),
    )

    assert done.to_json() == {
        "outcome": "ok",
        "duration_ms": 2,
        "content_hashes": {"b.py": "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"},
        "moves": [{"from": "a.py", "to": "b.py"}],
    }


def test_the_wire_form_survives_a_round_trip_through_json() -> None:
    event = HookEvent(
        **{
            **_fields(_edit_intent()),
            "event": "edit.done",
            "done": Done(outcome="error", duration_ms=None, content_hashes={}, moves=()),
            "usage": Usage(model="m", input_tokens=3, output_tokens=None),
            "outside_count": 1,
        }
    )

    text = json.dumps(event.to_json())

    assert HookEvent.from_json(json.loads(text)) == event


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        pytest.param({"v": 2}, "v", id="unknown-version"),
        pytest.param({"event": "edit.maybe"}, "event", id="unknown-event"),
        pytest.param({"host": "claude-code"}, "host", id="host-not-an-object"),
        pytest.param({"client": {"seq": 0, "idempotency_key": "k"}}, "client.seq", id="seq-below-one"),
        pytest.param({"client": {"seq": True, "idempotency_key": "k"}}, "client.seq", id="seq-is-a-boolean"),
        pytest.param({"tool": {"name": "Edit", "kind": "rename"}}, "tool.kind", id="unknown-tool-kind"),
        pytest.param({"paths": [{"path": "a", "op": "touch"}]}, "paths[0].op", id="unknown-path-op"),
        pytest.param({"surprise": 1}, "surprise", id="unknown-field"),
    ],
)
def test_reading_refuses_what_the_contract_does_not_allow(change: dict[str, Any], reason: str) -> None:
    wire = {**_edit_intent().to_json(), **change}

    with pytest.raises(InvalidEventError) as raised:
        HookEvent.from_json(wire)

    assert reason in str(raised.value)


def test_reading_refuses_a_missing_session_id() -> None:
    wire = _edit_intent().to_json()
    host = dict(cast(dict[str, object], wire["host"]))
    del host["session_id"]

    with pytest.raises(InvalidEventError, match=r"host\.session_id"):
        HookEvent.from_json({**wire, "host": host})


def _fields(event: HookEvent) -> dict[str, Any]:
    return {name: getattr(event, name) for name in event.__dataclass_fields__}
