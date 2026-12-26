"""The live board as text for hosts without MCP Apps (docs/design/mcp-app.md "Text fallback"): the EU fee launch
example first, then the software project's conflict and handoff, as the design writes them.

The records are the contract's shapes (``Session``, ``Claim``, ``Conflict``, ``Handoff``, ``InboxItem``); the
renderer is a pure function of them, so each case states what the reader sees line by line.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
from typing import Any

from baton_server.integration.mcp.fallback import BoardView, Waiter, fallback_text, handoff_lines
from packages.server.tests.mcp.support import HOSTILE

NOW = dt.datetime(2026, 1, 14, 9, 42, 5, tzinfo=dt.UTC)
MADRID = "Europe/Madrid"
CONSOLE = "https://baton.acme.example"
LEA = "mbr_01jfb0q4z6x8n2m4k6h8g0f2d1"
BEN = "mbr_01jfb0q4z6x8n2m4k6h8g0f2d2"
ANA = "mbr_01jfb0q4z6x8n2m4k6h8g0f2d3"
CARA = "mbr_01jfb0q4z6x8n2m4k6h8g0f2d4"
NAMES = {LEA: "Lea Park", BEN: "Ben Okafor", ANA: "Ana Ruiz", CARA: "Cara Lind"}
REPORT = "EU fee report.docx"
FEES = "clm_01jfb0q4z6x8n2m4k6h8g0f2d5"
MARKET = "clm_01jfb0q4z6x8n2m4k6h8g0f2d6"


def member(member_id: str) -> dict[str, Any]:
    return {"id": member_id, "display_name": NAMES[member_id]}


def session(
    session_id: str,
    member_id: str,
    host: str,
    state: str = "active",
    *,
    device: dict[str, Any] | None = None,
    source: str | None = None,
    branch: str | None = None,
    activity: str | None = None,
) -> dict[str, Any]:
    return {
        "id": session_id,
        "member": member(member_id),
        "host_kind": host,
        "state": state,
        "device": device or {"id": "dev_x", "kind": "connector", "name": "connector"},
        "place": {"source": {"name": source}, "part": None} if source else None,
        "branch": branch,
        "current_activity": {"title": activity} if activity else None,
    }


def section(label: str) -> dict[str, Any]:
    return {"kind": "doc_part", "document": REPORT, "part": {"label": label}}


def claim(
    claim_id: str,
    session_id: str,
    member_id: str,
    resource: dict[str, Any],
    mode: str = "exclusive",
    state: str = "granted",
    **more: Any,
) -> dict[str, Any]:
    return {
        "id": claim_id,
        "holder": {"member": member(member_id), "your_other_session": False, "session": {"id": session_id}},
        "resource": resource,
        "mode": mode,
        "state": state,
        "lease_end": {"at": "2026-01-14T10:55:00Z", "seconds_remaining": 4400},
        **more,
    }


def eu_fee_launch() -> BoardView:
    chat = session("ses_lea_chat", LEA, "mcp:claude-ai", source=REPORT)
    bens = session(
        "ses_ben_codex",
        BEN,
        "codex",
        device={"id": "dev_b", "kind": "local", "name": "ben-xps"},
        activity="recomputing EU volumes on sales.orders v13",
    )
    anas = session("ses_ana_chat", ANA, "mcp:claude-ai", activity="fact check of EU fee benchmarks (step 6 of 8)")
    caras = session("ses_cara_web", CARA, "claude-code", "stale", device={"id": "dev_c", "kind": "cloud"})
    anas_laptop = session(
        "ses_ana_code", ANA, "claude-code", "idle", device={"id": "dev_a", "kind": "local", "name": "ana-mbp"}
    )
    fees = claim(FEES, "ses_lea_chat", LEA, section("3 Fees by country"))
    market = claim(MARKET, "ses_lea_chat", LEA, section("2 Market size"), mode="advisory")
    waiting = claim(
        "clm_01jfb0q4z6x8n2m4k6h8g0f2d7",
        "ses_ben_codex",
        BEN,
        section("3 Fees by country"),
        state="waiting",
        queue_position=1,
        requested_at="2026-01-14T09:31:00Z",
        reason={"text": "Paste the EU volumes table into the fees section.", "author": member(BEN)},
    )
    caps = claim(
        "clm_01jfb0q4z6x8n2m4k6h8g0f2d8",
        "ses_cara_web",
        CARA,
        {"kind": "path", "patterns": ["src/fees/caps/**"]},
        lease_end={"at": "2026-01-14T09:43:00Z", "seconds_remaining": 55},
    )
    return BoardView(
        now=NOW,
        zone=MADRID,
        project={"name": "EU fee launch", "key": "acme/eu-fee-launch"},
        me=LEA,
        session="ses_lea_chat",
        sessions=[bens, anas, chat, caras, anas_laptop],
        claims=[
            market,
            fees,
            claim(
                "clm_01jfb0q4z6x8n2m4k6h8g0f2d9",
                "ses_ben_codex",
                BEN,
                {"kind": "dataset", "dataset": {"namespace": "sales", "name": "orders"}},
            ),
            waiting,
            claim(
                "clm_01jfb0q4z6x8n2m4k6h8g0f2da", "ses_ana_chat", ANA, {"kind": "named", "named": "question:eu-fees-de"}
            ),
            caps,
        ],
        own=[market, fees],
        waiters=[Waiter(waiting, fees)],
        approvals=[
            {
                "kind": "approval",
                "summary": "Approve step 5, desk research, of EU fee benchmarks: asked by Ana Ruiz, due today at "
                "17:00. 1 finding's source changed (DE fees)",
            }
        ],
        inbox_open=5,
        console=CONSOLE,
    )


def test_the_eu_fee_launch_board_reads_as_the_design_writes_it() -> None:
    lines = fallback_text(eu_fee_launch()).split("\n")
    assert lines[:3] == [
        "baton · EU fee launch (acme/eu-fee-launch) · updated 10:42 CET",
        "Needs you: 2 things.",
        "Ben Okafor waits for 3 Fees by country, a section of EU fee report.docx that you hold; first in line since "
        "10:31.",
    ]
    assert lines[3].startswith("Ben's note: [baton: text by Ben Okafor")
    assert lines[3].endswith("«Paste the EU volumes table into the fees section.»")
    assert lines[4:] == [
        "Options: hand it over (baton_handoff to Ben Okafor with that claim), or answer not yet (baton_answer); Ben "
        "stays first in line.",
        "Approve step 5, desk research, of EU fee benchmarks: asked by Ana Ruiz, due today at 17:00. 1 finding's "
        "source changed (DE fees).",
        "An approval needs its evidence: review it in baton, https://baton.acme.example/inbox",
        f"Your claims (baton_renew, baton_release): {MARKET} 2 Market size, {FEES} 3 Fees by country.",
        "4 more open in your inbox (baton_inbox).",
        "Who works in EU fee launch (4 people, 5 sessions):",
        "- You: Claude, this chat, active, in EU fee report.docx; hold 2 Market size and 3 Fees by country "
        "(advisory, exclusive)",
        "- Ben Okafor: Codex on ben-xps, active, recomputing EU volumes on sales.orders v13; holds Dataset: "
        "sales.orders; waits for 3 Fees by country (first)",
        "- Ana Ruiz: Claude, active, fact check of EU fee benchmarks (step 6 of 8); holds Question: eu-fees-de",
        "- Cara Lind: Claude Code on the web, stale; Cara Lind's claim on src/fees/caps/** lapses at 10:43",
        "1 more session: Ana Ruiz, Claude Code on ana-mbp, idle",
        "Open the board in a host that shows apps, or the console: "
        "https://baton.acme.example/board?project=acme/eu-fee-launch",
    ]


def test_past_five_sessions_and_other_peoples_idle_ones_are_counted() -> None:
    view = eu_fee_launch()
    more = [
        session("ses_ben_code", BEN, "claude-code", device={"id": "dev_m", "kind": "local", "name": "ben-mac"}),
        session("ses_ana_codex", ANA, "codex", device={"id": "dev_n", "kind": "local", "name": "ana-mbp"}),
    ]
    lines = fallback_text(dataclasses.replace(view, sessions=[*view.sessions, *more])).split("\n")
    start = lines.index("Who works in EU fee launch (4 people, 7 sessions):")
    assert [line.split(":", 1)[0] for line in lines[start + 1 : start + 6]] == [
        "- You",
        "- Ben Okafor",
        "- Ana Ruiz",
        "- Ben Okafor",
        "- Ana Ruiz",
    ]
    assert lines[start + 6] == (
        "2 more sessions: Ana Ruiz, Claude Code on ana-mbp, idle; Cara Lind, Claude Code on the web, stale"
    )


def test_a_conflict_and_a_handoff_need_the_reader_in_that_order_within_the_conflict_budget() -> None:
    held = {
        "claim": "clm_ben",
        "holder": {
            "member": member(BEN),
            "your_other_session": False,
            "agent": {"host_kind": "codex"},
            "device": {"id": "dev_b", "kind": "local", "name": "ben-xps"},
        },
        "patterns": ["src/**/*.sql"],
        "mode": "exclusive",
        "granted_at": "2026-01-14T09:05:00Z",
        "lease_end": {"at": "2026-01-14T10:10:00Z", "seconds_remaining": 1680},
        "queue_length": 0,
        "reason": {"text": "fee table migration", "author": member(BEN)},
    }
    mine = claim(
        "clm_01jfb0q4z6x8n2m4k6h8g0f2db",
        "ses_lea_code",
        LEA,
        {"kind": "path", "patterns": ["src/ledger/0043_export_cursor.sql"]},
        state="waiting",
    )
    handoff = {
        "id": "hnd_x",
        "sender": {"member": member(ANA)},
        "claims": [{"id": "clm_1"}, {"id": "clm_2"}],
        "expires_at": "2026-01-15T01:00:00Z",
    }
    view = BoardView(
        now=NOW,
        zone=MADRID,
        project={"name": "Payments", "key": "acme/payments"},
        me=LEA,
        session="ses_lea_code",
        sessions=[session("ses_lea_code", LEA, "claude-code", device={"id": "d", "kind": "local", "name": "lea-mbp"})],
        claims=[mine],
        conflicts=[held],
        waiting_mine=[mine],
        handoffs=[handoff],
        handoff_titles={"hnd_x": ["Refunds API"]},
        inbox_open=1,
        console=CONSOLE,
    )
    lines = fallback_text(view).split("\n")
    assert lines[1] == "Needs you: a conflict and a handoff."
    assert lines[2] == (
        "Conflict: src/ledger/0043_export_cursor.sql is held by Ben Okafor (Codex on ben-xps, src/**/*.sql) since "
        "10:05, until 11:10 (in 28 min)."
    )
    assert lines[3].startswith("Reason: [baton: text by Ben Okafor")
    assert lines[4] == (
        "Nobody waiting. Options: wait (you would be first), ask Ben to hand it over (baton_request_handoff), or pick "
        "other work."
    )
    assert lines[5] == (
        "Handoff for you: from Ana Ruiz, with Refunds API and 2 claims, expires 02:00 (in 15 h). Answer with "
        "baton_handoff_respond (accept with the session that gets the claims, by default Claude Code on lea-mbp; or "
        "decline with a reason)."
    )
    assert len("\n".join(lines[2:5])) <= 600


def test_a_handoff_whose_claims_a_revocation_released_offers_no_session_for_them() -> None:
    """D356: all of Ana's claims left her handoff to a revocation, so it carries none; its line says so, and the answer
    it suggests names no session to get claims."""
    released = [{"id": f"clm_{n}", "state": "released"} for n in range(7)]
    handoff = {
        "id": "hnd_y",
        "sender": {"member": member(ANA)},
        "claims": released,
        "expires_at": "2026-01-15T01:00:00Z",
    }
    view = dataclasses.replace(eu_fee_launch(), handoffs=[handoff], handoff_titles={"hnd_y": ["Refunds API"]})
    assert handoff_lines(view, "Claude Code on lea-mbp") == [
        "Handoff for you: from Ana Ruiz, with Refunds API and 0 claims, 7 released, expires 02:00 (in 15 h). Answer "
        "with baton_handoff_respond (accept, or decline with a reason)."
    ]


def test_nothing_waits_and_text_people_wrote_reaches_the_model_framed() -> None:
    view = eu_fee_launch()
    [waiter] = view.waiters
    hostile = Waiter({**waiter.waiting, "reason": {"text": HOSTILE, "author": member(BEN)}}, waiter.held)
    text = fallback_text(dataclasses.replace(view, waiters=[hostile], approvals=[]))
    assert "‮" not in text
    assert text.count("[baton: text by Ben Okafor") == 1
    quiet = fallback_text(dataclasses.replace(view, waiters=[], approvals=[], inbox_open=0))
    assert quiet.split("\n")[1] == "Nothing waits for you."
    assert len(fallback_text(eu_fee_launch())) <= 2000
