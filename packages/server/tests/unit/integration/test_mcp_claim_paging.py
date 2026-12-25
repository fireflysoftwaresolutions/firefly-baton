"""The MCP board, who and status answers stay within the structured content's 64 KiB (ADR 0038, overview.md
"Performance budgets") however many live claims and sessions a project holds: their lists are cut from the end, the
longest first, and the text says how many more there are."""

from __future__ import annotations

import json
from typing import Any

import pytest

from baton_server.integration.mcp.answers import framed_for_agents
from baton_server.integration.mcp.tools.status import (
    PER_SESSION,
    STRUCTURED_LIMIT,
    Listing,
    board_text,
    fit,
    fit_who,
    structured_size,
    who_text,
)
from baton_server.shared.kernel.text import frame

CHECKS = ("Checks before Friday's review of the German market figures:\n" + "- recounted\n" * 40)[:500]
"""A reason of many short lines, within ``Claim.reason``'s 500 characters: its frame adds a quote mark to each."""


def _claim(index: int) -> dict[str, Any]:
    return {
        "id": f"clm_{index:026}",
        "state": "granted",
        "mode": "exclusive",
        "resource": {"kind": "path", "patterns": [f"data/table-{index}/**"]},
        "lease_end": {"at": "2026-12-22T10:00:00Z", "seconds_remaining": 600},
        "holder": {"member": {"display_name": "Ana Ruiz"}, "note": "x" * 900},
    }


def _session(index: int) -> dict[str, Any]:
    return {
        "id": f"ses_{index:026}",
        "member": {"display_name": "Ben Ode"},
        "host_kind": "claude-code",
        "state": "active",
        "branch": "main",
        "note": "y" * 500,
    }


def _bytes(body: Any) -> int:
    return len(json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode())


def test_a_board_of_many_claims_and_sessions_is_cut_to_the_ceiling_keeping_each_lists_order() -> None:
    claims = [_claim(index) for index in range(500)]
    sessions = [_session(index) for index in range(300)]
    body: dict[str, Any] = {"cursor": "7", "sessions": list(sessions), "claims": list(claims), "my_conflicts": []}
    assert _bytes(body) > 600_000
    cut = fit(body, ("sessions", "claims", "my_conflicts"))
    assert _bytes(body) <= STRUCTURED_LIMIT
    assert structured_size(body) == _bytes(body)
    assert body["claims"] == claims[: len(body["claims"])], "the claims kept are the first of the page"
    assert body["sessions"] == sessions[: len(body["sessions"])]
    assert cut == {"sessions": 300 - len(body["sessions"]), "claims": 500 - len(body["claims"]), "my_conflicts": 0}
    assert len(body["claims"]) >= 20, "both lists keep a share: the longest is cut first"
    assert len(body["sessions"]) >= 20


def test_a_body_within_the_ceiling_is_not_cut() -> None:
    body: dict[str, Any] = {"sessions": [_session(1)], "claims": [_claim(1), _claim(2)]}
    before = json.dumps(body)
    assert fit(body, ("sessions", "claims")) == {"sessions": 0, "claims": 0}
    assert json.dumps(body) == before


def test_the_board_text_says_how_many_sessions_and_claims_are_not_listed() -> None:
    body = {"cursor": "7", "changed": True, "sessions": [_session(1)] * 40, "claims": [_claim(1)] * 25}
    text = board_text(body, 6000, Listing(40, 300), Listing(25, 500, more=True))
    first = text.splitlines()[0]
    assert first == (
        "Board at position 7: 300 live sessions, 500 or more claims; 260 more sessions and 475 or more claims "
        "are not listed, to keep the answer within 64 KiB."
    )


def test_an_uncut_board_text_counts_what_it_lists() -> None:
    body = {"cursor": "7", "changed": False, "sessions": [_session(1)], "claims": [_claim(1), _claim(2)]}
    assert board_text(body, 6000, Listing(1, 1), Listing(2, 2)).splitlines()[0] == (
        "Board at position 7: 1 live sessions, 2 claims, unchanged."
    )


def test_who_keeps_a_few_claims_per_session_and_names_the_rest() -> None:
    rows = [{"session": _session(index), "claims": [_claim(n) for n in range(70)]} for index in range(300)]
    body: dict[str, Any] = {"sessions": rows, "path_holders": []}
    listed = fit_who(body)
    assert _bytes(body) <= STRUCTURED_LIMIT
    assert all(len(row["claims"]) <= PER_SESSION for row in body["sessions"])
    assert listed.shown == len(body["sessions"])
    assert listed.total == 300
    text = who_text(body, None, 6000, listed, {row["session"]["id"]: 70 for row in rows})
    lines = text.splitlines()
    assert lines[0] == f"300 live sessions; {300 - listed.shown} more are not listed, to keep the answer within 64 KiB."
    assert f"  ({70 - PER_SESSION} more claims of this session)" in lines


def _reasoned(index: int) -> dict[str, Any]:
    reason = {"text": CHECKS, "author": {"display_name": "Ana Ruiz"}, "framed": frame(CHECKS, "Ana Ruiz", None, 500)}
    return {**_claim(index), "reason": reason}


@pytest.mark.parametrize("listed", ["sessions", "path_holders"])
def test_who_fits_as_it_is_sent_with_reasons_of_many_lines(listed: str) -> None:
    """Each reason's frame adds a quote mark to each of its lines, so the answer is longer sent than written: the
    sessions, and the holders of the path, are cut until it fits as it is sent, keeping as many as fit, in order."""
    entries: list[dict[str, Any]] = (
        [{"session": _session(index), "run_step": None, "claims": [_reasoned(index)]} for index in range(80)]
        if listed == "sessions"
        else [_reasoned(index) for index in range(80)]
    )
    body: dict[str, Any] = {"sessions": [], "path_holders": [], listed: list(entries)}
    fit_who(body)
    kept = body[listed]
    assert _bytes(framed_for_agents(body)) <= STRUCTURED_LIMIT
    assert 0 < len(kept) < len(entries)
    assert kept == entries[: len(kept)]
    assert _bytes(framed_for_agents({**body, listed: entries[: len(kept) + 1]})) > STRUCTURED_LIMIT, "as many as fit"
