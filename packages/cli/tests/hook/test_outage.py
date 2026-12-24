"""Working while baton is unreachable (UC-11, R8.10, NFR-9): the buffer, the outage window, the fail policy."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from baton_cli.hook.buffer import MAX_AGE_SECONDS, BufferedEvent, OutageBuffer
from baton_cli.hook.outage import OutageWindow
from baton_cli.hook.policy import FAIL_OPEN_TEXT, offline_answer
from baton_protocol.hooks import Client, HookEvent, Host, PathEntry, Tool

NOW = 1_800_000_000.0


def _event(seq: int, *paths: str, event: str = "edit.intent") -> HookEvent:
    return HookEvent(
        event=event,  # type: ignore[arg-type]
        host=Host(kind="codex", detected_by="payload", event_name="PreToolUse", session_id="h-1"),
        client=Client(seq=seq, idempotency_key=f"ses_1:{seq}", outage=True),
        tool=Tool(name="apply_patch", kind="patch") if paths else None,
        paths=tuple(PathEntry(path=path, op="modify") for path in paths),
    )


def _buffered(seq: int, *, local_key: str = "local-1", at: float = NOW) -> BufferedEvent:
    return BufferedEvent(local_key=local_key, server_session="ses_1", event=_event(seq, "a.py").to_json(), at=at)


def test_events_come_back_in_the_order_they_were_buffered(tmp_path: Path) -> None:
    buffer = OutageBuffer(tmp_path, "org_1")
    for seq in range(1, 2_501):
        assert buffer.append(_buffered(seq), now=NOW)

    pending = buffer.pending(now=NOW)

    assert [record.event["client"]["seq"] for record in pending] == list(range(1, 2_501))  # type: ignore[index]
    assert len(list((tmp_path / "buffer" / "org_1").glob("segment-*.jsonl"))) == 3


def test_a_buffer_line_holds_the_canonical_event_and_no_token(tmp_path: Path) -> None:
    buffer = OutageBuffer(tmp_path, "org_1")
    buffer.append(_buffered(1), now=NOW)

    line = next((tmp_path / "buffer" / "org_1").glob("segment-*.jsonl")).read_text(encoding="utf-8")

    assert json.loads(line)["event"] == _event(1, "a.py").to_json()
    assert "btn_" not in line


def test_acknowledged_events_are_removed_and_the_rest_stay_in_order(tmp_path: Path) -> None:
    buffer = OutageBuffer(tmp_path, "org_1")
    for seq in range(1, 1_201):
        buffer.append(_buffered(seq), now=NOW)

    buffer.acknowledge(1_100)

    assert [record.event["client"]["seq"] for record in buffer.pending(now=NOW)] == list(range(1_101, 1_201))  # type: ignore[index]
    buffer.acknowledge(100)
    assert buffer.pending(now=NOW) == []


def test_a_full_buffer_counts_what_it_drops_as_a_gap(tmp_path: Path) -> None:
    buffer = OutageBuffer(tmp_path, "org_1", max_events=3)
    for seq in range(1, 6):
        buffer.append(_buffered(seq), now=NOW)

    assert len(buffer.pending(now=NOW)) == 3
    assert buffer.gap() == {"dropped_events": 2, "from_seq": 4, "to_seq": 5}


def test_a_buffer_over_its_size_limit_stops_writing(tmp_path: Path) -> None:
    buffer = OutageBuffer(tmp_path, "org_1", max_bytes=600)

    written = [buffer.append(_buffered(seq), now=NOW) for seq in range(1, 10)]

    assert written[0]
    assert not written[-1]
    assert buffer.gap() is not None


def test_events_older_than_seven_days_are_dropped(tmp_path: Path) -> None:
    buffer = OutageBuffer(tmp_path, "org_1")
    buffer.append(_buffered(1, at=NOW), now=NOW)

    assert len(buffer.pending(now=NOW + MAX_AGE_SECONDS - 1)) == 1
    assert buffer.pending(now=NOW + MAX_AGE_SECONDS + 1) == []


def test_after_a_failure_the_network_is_skipped_for_thirty_seconds_then_probed(tmp_path: Path) -> None:
    window = OutageWindow(tmp_path, "https://baton.acme.dev")
    assert window.state(now=NOW) == "online"

    window.failed(now=NOW)

    assert window.state(now=NOW + 29) == "skip"
    assert window.state(now=NOW + 31) == "probe"
    window.recovered()
    assert window.state(now=NOW + 32) == "online"


def test_the_outage_warning_comes_first_and_then_at_most_every_ten_minutes(tmp_path: Path) -> None:
    window = OutageWindow(tmp_path, "https://baton.acme.dev")
    window.failed(now=NOW)

    shown = [window.warn_due(now=NOW + offset) for offset in (0, 5, 599, 601, 700)]

    assert shown == [True, False, False, True, False]


def test_fail_open_allows_with_the_warning() -> None:
    decision, text = offline_answer(_event(1, "src/a.py"), {"fail": "open"}, project="acme/payments", warn=True)

    assert (decision, text) == ("allow", FAIL_OPEN_TEXT)


def test_without_a_cached_policy_the_hook_fails_open() -> None:
    assert offline_answer(_event(1, "src/a.py"), None, project=None, warn=False) == ("allow", "")


POLICY = {
    "fail": "closed",
    "kinds_needing_claims": ["path", "item"],
    "exempt_paths": ["uv.lock", "**/node_modules/**"],
    "path_case": "insensitive",
    "fail_closed_contact": "ops@acme.example",
}


def test_fail_closed_denies_edits_of_paths_that_need_claims() -> None:
    """AC-38 (in part: the 1.5-second bound): Fail closed pauses covered edits only."""
    decision, text = offline_answer(_event(1, "uv.lock", "src/a.py"), POLICY, project="acme/payments", warn=False)

    assert decision == "deny"
    assert text == (
        "baton is unreachable and acme/payments requires a claim; edits are paused. Ask an admin: ops@acme.example"
    )


@pytest.mark.parametrize("paths", [("uv.lock",), ("web/node_modules/x/index.js",), ("UV.LOCK",)])
def test_fail_closed_allows_exempt_paths(paths: tuple[str, ...]) -> None:
    """AC-38 (in part: the 1.5-second bound): Fail closed pauses covered edits only."""
    assert offline_answer(_event(1, *paths), POLICY, project="acme/payments", warn=False)[0] == "allow"


def test_fail_closed_allows_when_paths_need_no_claims() -> None:
    policy = {**POLICY, "kinds_needing_claims": ["item"]}

    assert offline_answer(_event(1, "src/a.py"), policy, project="acme/payments", warn=False)[0] == "allow"


def test_fail_closed_never_blocks_events_that_are_not_edits() -> None:
    assert offline_answer(_event(1, event="turn.start"), POLICY, project="acme/payments", warn=False)[0] == "allow"
