"""Handoff answers, the inbox, lessons, session lines and the team's reports from the CLI (R27, R29, R31, R35, R37),
against the contract-checked server."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import parse_qs, urlsplit

import pytest
from baton_cli_testing import golden
from baton_cli_testing.cli import MEMBER, PROJECT, SESSION, Baton, git_folder, signed_in

from baton_cli.hook.cache import SessionCache

if TYPE_CHECKING:
    from baton_cli_testing.contract import ApiServer

HANDOFF = "hof_01jfb0q4z6x8n2m4k6h8g0f2d4"
CLAIM = "clm_01jfb0q4z6x8n2m4k6h8g0f2d4"
ANA = {"id": MEMBER, "display_name": "Ana Ruiz"}
BEN = {"id": "mbr_01jfb0q4z6x8n2m4k6h8g0fben", "display_name": "Ben Ortiz"}


@pytest.fixture
def baton(sandbox: dict[str, str], api: ApiServer, tmp_path: Path) -> Baton:
    api.answer("resolveProject", {"project": {"id": PROJECT, "key": "acme/market-study"}, "coordinated": True})
    return signed_in(sandbox, api.origin, git_folder(tmp_path / "market-study"))


def carried_claim() -> dict[str, Any]:
    return {
        "id": CLAIM,
        "resource": {"kind": "path", "project": PROJECT, "patterns": ["chapters/2/**"]},
        "resource_key": "chapters/2/**",
        "mode": "exclusive",
        "fencing_token": 3107,
    }


def test_accepting_a_handoff_into_an_agent_session_gives_that_session_the_new_tokens(
    baton: Baton, api: ApiServer
) -> None:
    cache = SessionCache.open(baton.data, "claude-code", "host-session-1")
    cache.update(lambda data: data.update(session=SESSION, held=[]))
    api.answer("acceptHandoff", {"id": HANDOFF, "state": "accepted", "claims": [carried_claim()]})

    code, out, _ = baton("handoff", "accept", HANDOFF, "--session", SESSION)

    assert code == 0
    assert api.calls("acceptHandoff")[0].body == {"session": SESSION}
    assert out == f"Accepted {HANDOFF}: 1 claims with new tokens in {SESSION}.\n"
    held = SessionCache.open(baton.data, "claude-code", "host-session-1").data["held"]
    assert held == [{"claim": CLAIM, "fencing_token": 3107, "mode": "exclusive", "patterns": ["chapters/2/**"]}]
    stored = json.loads((baton.data / "claims.json").read_text(encoding="utf-8"))
    assert stored[CLAIM]["fencing_token"] == 3107


def test_an_accept_keeps_no_claim_a_revocation_released_from_the_handoff(baton: Baton, api: ApiServer) -> None:
    """The handoff names the claim a lost device released before the accept, in state released with its old token
    (D356): it moved nowhere, so the accept neither counts it nor keeps it for the CLI or the session's hooks."""
    cache = SessionCache.open(baton.data, "claude-code", "host-session-1")
    cache.update(lambda data: data.update(session=SESSION, held=[]))
    released = {
        **carried_claim(),
        "id": "clm_01jfb0q4z6x8n2m4k6h8g0f2d5",
        "resource_key": "chapters/3/**",
        "state": "released",
        "fencing_token": 2900,
    }
    api.answer("acceptHandoff", {"id": HANDOFF, "state": "accepted", "claims": [carried_claim(), released]})

    code, out, _ = baton("handoff", "accept", HANDOFF, "--session", SESSION)

    assert code == 0
    assert out == f"Accepted {HANDOFF}: 1 claims with new tokens in {SESSION}.\n"
    held = cast(list[dict[str, Any]], SessionCache.open(baton.data, "claude-code", "host-session-1").data["held"])
    assert [entry["claim"] for entry in held] == [CLAIM]
    stored = json.loads((baton.data / "claims.json").read_text(encoding="utf-8"))
    assert list(stored) == [CLAIM]


def released_claims(count: int) -> list[dict[str, Any]]:
    return [
        {**carried_claim(), "id": f"clm_01jfb0q4z6x8n2m4k6h8g0f2e{number}", "state": "released"}
        for number in range(count)
    ]


def test_the_handoff_list_counts_released_claims_apart_from_those_it_carries(baton: Baton, api: ApiServer) -> None:
    """A pending handoff whose claims a revocation released carries none of them: the row counts them apart, as the
    console's Inbox and the MCP texts do."""
    handoffs = [
        {
            "id": HANDOFF,
            "state": "proposed",
            "receiver": {"kind": "member", "member": ANA},
            "claims": released_claims(7),
        },
        {
            "id": "hof_01jfb0q4z6x8n2m4k6h8g0f2d5",
            "state": "proposed",
            "receiver": {"kind": "member", "member": ANA},
            "claims": [{**carried_claim(), "state": "granted"}, *released_claims(1)],
            "items": ["T-01jfb0q4z6x8"],
        },
    ]
    api.answer("listHandoffs", {"items": handoffs, "next_cursor": None})

    code, out, _ = baton("handoff", "ls")

    assert code == 0
    assert [re.split(r" {2,}", line)[-1] for line in out.splitlines()] == [
        "0 claims, 7 released, 0 items",
        "1 claims, 1 released, 1 items",
    ]


def test_a_handoff_shows_each_claim_in_its_state(baton: Baton, api: ApiServer) -> None:
    """The claims a revocation released stay named in the handoff; the claim table says which ones they are."""
    released = {**carried_claim(), "id": "clm_01jfb0q4z6x8n2m4k6h8g0f2d5", "resource_key": "chapters/3/**"}
    claims = [{**carried_claim(), "state": "granted"}, {**released, "state": "released"}]
    api.answer("getHandoff", {"id": HANDOFF, "state": "proposed", "receiver": {"kind": "member"}, "claims": claims})

    code, out, _ = baton("handoff", "show", HANDOFF)

    assert code == 0
    assert [re.split(r" {2,}", line) for line in out.splitlines()[1:]] == [
        [CLAIM, "exclusive", "chapters/2/**", "granted"],
        ["clm_01jfb0q4z6x8n2m4k6h8g0f2d5", "exclusive", "chapters/3/**", "released"],
    ]


def test_accepting_with_park_sends_no_session(baton: Baton, api: ApiServer) -> None:
    parked = {**carried_claim(), "lease_class": "parked"}
    api.answer(
        "acceptHandoff",
        {"id": HANDOFF, "state": "accepted", "claims": [parked], "claims_parked_until": "2026-12-23T10:00:00Z"},
    )

    code, out, _ = baton("handoff", "accept", HANDOFF, "--park")

    assert code == 0
    assert api.calls("acceptHandoff")[0].body == {"park": True}
    assert out == (
        f"Accepted {HANDOFF}: 1 claims parked until a session of yours in the project adopts them "
        "(they lapse at 2026-12-23 10:00).\n"
    )
    assert not (baton.data / "claims.json").exists()


def test_accepting_without_a_place_lets_baton_choose_your_live_session_and_says_which(
    baton: Baton, api: ApiServer
) -> None:
    other = "ses_01jfb0q4z6x8n2m4k6h8g0f2d9"
    api.answer(
        "acceptHandoff",
        {"id": HANDOFF, "state": "accepted", "claims": [carried_claim()], "accepting_session": other},
    )

    code, out, _ = baton("handoff", "accept", HANDOFF)

    assert code == 0
    assert api.calls("acceptHandoff")[0].body == {}
    assert api.calls("startSession") == []
    assert out == f"Accepted {HANDOFF}: 1 claims with new tokens in {other}, your live session in the project.\n"
    stored = json.loads((baton.data / "claims.json").read_text(encoding="utf-8"))
    assert stored[CLAIM]["fencing_token"] == 3107


def test_accepting_without_a_live_session_parks_the_claims_and_says_so(baton: Baton, api: ApiServer) -> None:
    parked = {**carried_claim(), "lease_class": "parked"}
    api.answer(
        "acceptHandoff",
        {
            "id": HANDOFF,
            "state": "accepted",
            "claims": [parked],
            "accepting_session": None,
            "claims_parked_until": "2026-12-23T10:00:00Z",
        },
    )

    code, out, _ = baton("handoff", "accept", HANDOFF)

    assert code == 0
    assert api.calls("acceptHandoff")[0].body == {}
    assert out == (
        f"Accepted {HANDOFF}: 1 claims parked until a session of yours in the project adopts them "
        "(they lapse at 2026-12-23 10:00).\n"
    )


def test_declining_a_handoff_needs_a_reason_the_sender_can_read(baton: Baton, api: ApiServer) -> None:
    code, _, err = baton("handoff", "decline", HANDOFF, "--reason", "no")

    assert code == 2
    assert "at least 10 characters" in err
    assert api.calls("declineHandoff") == []


def test_proposing_a_handoff_still_needs_a_receiver(baton: Baton, api: ApiServer) -> None:
    code, _, err = baton("handoff", "--state", "drafted chapter 2")

    assert code == 2
    assert "--to" in err
    assert api.requests == []


def test_the_inbox_lists_what_waits(baton: Baton, api: ApiServer) -> None:
    api.answer(
        "listInbox",
        {
            "items": [
                {
                    "id": "inb_01jfb0q4z6x8n2m4k6h8g0f2d4",
                    "kind": "handoff",
                    "created_at": "2026-12-21T09:15:00Z",
                    "summary": "Ben Ortiz hands you chapter 2",
                },
                {
                    "id": "inb_01jfb0q4z6x8n2m4k6h8g0f2d5",
                    "kind": "request",
                    "created_at": "2026-12-21T10:40:00Z",
                    "summary": "Lea Park asks to take DOC-4d2kq8m1x0a2",
                },
            ]
        },
    )

    code, out, _ = baton("inbox")

    assert code == 0
    golden.check("inbox", out)
    assert "done=false" in api.calls("listInbox")[0].path


def test_the_inbox_refuses_as_of_since_it_keeps_no_history(
    baton: Baton, api: ApiServer, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, _ = baton("inbox", "--as-of=2026-12-20T17:00:00Z")

    assert code == 2
    assert out == ""
    assert "unrecognized arguments: --as-of=2026-12-20T17:00:00Z" in capsys.readouterr().err
    assert api.calls("listInbox") == []


def test_a_lesson_is_recorded_with_its_anchors_for_the_current_project(baton: Baton, api: ApiServer) -> None:
    api.answer("createLesson", {"id": "L-ii8rb5fz6m8w", "title": "Check the survey weighting before charting"})

    code, out, _ = baton(
        "lesson",
        "add",
        "Check the survey weighting before charting",
        "--kind",
        "data",
        "--prevent",
        "run the weighting check first",
        "--activity",
        "analysis",
        "--file",
        "surveys/**",
    )

    assert code == 0
    assert api.calls("createLesson")[0].body == {
        "title": "Check the survey weighting before charting",
        "kind": "data",
        "severity": "medium",
        "prevention": "run the weighting check first",
        "anchors": {"files": ["surveys/**"], "activities": ["analysis"]},
        "scope": {"kind": "project", "project": PROJECT},
    }
    assert out == "Recorded L-ii8rb5fz6m8w: Check the survey weighting before charting.\n"


def test_a_repeat_of_a_lesson_counts_with_its_evidence(baton: Baton, api: ApiServer) -> None:
    api.answer("recurLesson", {"id": "L-ii8rb5fz6m8w", "occurrences": 3})

    code, out, _ = baton("lesson", "recur", "L-ii8rb5fz6m8w", "--evidence", "the Q3 chart used raw counts again")

    assert code == 0
    assert api.calls("recurLesson")[0].body == {"evidence": "the Q3 chart used raw counts again"}
    assert out == "L-ii8rb5fz6m8w happened again: 3 times now.\n"


def test_the_standup_lists_each_persons_closed_started_and_session_lines(baton: Baton, api: ApiServer) -> None:
    """AC-501 (in part: the plain form): A view comes in four forms."""
    api.answer(
        "reportStandup",
        {
            "since": "2026-12-20T09:00:00Z",
            "time_zone": "Europe/Madrid",
            "entries": [
                {
                    "member": ANA,
                    "closed": ["DOC-4d2kq8m1x0a1"],
                    "started": ["DOC-4d2kq8m1x0a2"],
                    "blocked": [],
                    "results": ["res_01jfb0q4z6x8n2m4k6h8g0f2d4"],
                    "handoffs": [],
                    "session_lines": [{"outcome": {"text": "Interviewed 3 installers"}, "at": "2026-12-20T16:00:00Z"}],
                },
                {
                    "member": BEN,
                    "closed": [],
                    "started": [],
                    "blocked": ["DOC-4d2kq8m1x0a3"],
                    "results": [],
                    "handoffs": [HANDOFF],
                    "session_lines": [],
                },
            ],
        },
    )

    code, out, _ = baton("standup", "--since", "2026-12-20T09:00:00Z", "--tz", "Europe/Madrid")

    assert code == 0
    golden.check("standup", out)
    path = api.calls("reportStandup")[0].path
    assert "since=2026-12-20T09%3A00%3A00Z" in path
    assert "tz=Europe%2FMadrid" in path


def test_the_standup_prints_the_reports_json_and_batons_own_markdown(baton: Baton, api: ApiServer) -> None:
    """AC-501 (in part: the CLI's two other forms): ``--json`` prints the report the plain form lists, parseable, and
    ``--markdown`` prints baton's own Markdown of the same report as it comes, for a handoff note to take."""
    report = {
        "since": "2026-12-23T00:00:00Z",
        "time_zone": "UTC",
        "entries": [
            {
                "member": ANA,
                "closed": ["DOC-4d2kq8m1x0a1"],
                "started": [],
                "blocked": [],
                "results": [],
                "handoffs": [],
                "session_lines": [],
            }
        ],
    }
    markdown = "## Ana Ruiz\n\n- Closed: DOC-4d2kq8m1x0a1\n"
    for answer in (report, report):
        api.answer("reportStandup", answer)
    api.answer("reportStandup", markdown, raw=True)
    code, plain, _ = baton("standup", "--since", "2026-12-23T00:00:00Z")
    json_code, as_json, _ = baton("standup", "--since", "2026-12-23T00:00:00Z", "--json")
    markdown_code, as_markdown, _ = baton("standup", "--since", "2026-12-23T00:00:00Z", "--markdown")

    assert (code, json_code, markdown_code) == (0, 0, 0)
    assert "DOC-4d2kq8m1x0a1" in plain
    assert json.loads(as_json)["entries"][0]["closed"] == ["DOC-4d2kq8m1x0a1"]
    assert as_markdown == markdown
    assert parse_qs(urlsplit(api.calls("reportStandup")[-1].path).query).get("format") == ["markdown"]


def test_the_standup_names_each_id_with_the_title_the_report_gives_it(baton: Baton, api: ApiServer) -> None:
    """Each id comes with its title when the report's titles name it; an id it does not name stays as it is."""
    result = "res_01jfb0q4z6x8n2m4k6h8g0f2d4"
    api.answer(
        "reportStandup",
        {
            "since": "2026-12-20T09:00:00Z",
            "time_zone": "UTC",
            "entries": [
                {
                    "member": ANA,
                    "closed": ["DOC-4d2kq8m1x0a1", "DOC-4d2kq8m1x0a2"],
                    "started": [],
                    "blocked": [],
                    "results": [result],
                    "handoffs": [HANDOFF],
                    "session_lines": [],
                }
            ],
            "titles": {
                "DOC-4d2kq8m1x0a1": {
                    "kind": "item",
                    "title": "Desk research",
                    "item_type": "task",
                    "item_state": "done",
                },
                result: {"kind": "result", "title": "Churn drivers", "result_kind": "finding"},
                HANDOFF: {
                    "kind": "handoff",
                    "title": None,
                    "handoff_state": "proposed",
                    "sender": ANA,
                    "receiver": BEN,
                    "receiver_team": None,
                },
            },
        },
    )

    code, out, _ = baton("standup", "--since", "2026-12-20T09:00:00Z")

    assert code == 0
    assert out.splitlines()[1:] == [
        "  closed DOC-4d2kq8m1x0a1 Desk research, DOC-4d2kq8m1x0a2",
        f"  results {result} Churn drivers",
        f"  handoffs {HANDOFF}",
    ]


def test_the_standup_of_a_team_asks_for_that_team_and_prints_its_people(baton: Baton, api: ApiServer) -> None:
    """--team names one of two teams by name: the standup is asked for that team's id, and the people the server
    keeps for it are the ones printed."""
    payments = {"id": "team_01jfb0q4z6x8n2m4k6h8g0fpay", "name": "Payments", "archived": False, "version": 1}
    research = {"id": "team_01jfb0q4z6x8n2m4k6h8g0fres", "name": "Research", "archived": False, "version": 1}
    api.answer("listTeams", {"items": [payments, research], "next_cursor": None})
    api.answer(
        "reportStandup",
        {
            "since": "2026-12-20T09:00:00Z",
            "time_zone": "UTC",
            "entries": [
                {
                    "member": BEN,
                    "closed": [],
                    "started": ["DOC-4d2kq8m1x0a3"],
                    "blocked": [],
                    "results": [],
                    "handoffs": [],
                    "session_lines": [],
                }
            ],
        },
    )

    code, out, _ = baton("standup", "--since", "2026-12-20T09:00:00Z", "--team", "research")

    assert code == 0
    assert parse_qs(urlsplit(api.calls("reportStandup")[0].path).query).get("team") == [research["id"]]
    assert out.splitlines() == ["Ben Ortiz", "  started DOC-4d2kq8m1x0a3"]


def test_a_report_in_markdown_is_batons_own_text(baton: Baton, api: ApiServer) -> None:
    api.answer("reportProject", "# acme/market-study: last 7 days\n\nHealth: on track\n", raw=True)

    code, out, _ = baton("report", "--markdown")

    assert code == 0
    assert out.startswith("# acme/market-study: last 7 days")
    assert "days=7" in api.calls("reportProject")[0].path


def test_a_session_line_written_by_hand_names_the_project_and_the_branch_when_it_is_code(
    baton: Baton, api: ApiServer
) -> None:
    """AC-496: A member writes a session line by hand."""
    api.answer("writeSessionLogLine", {"outcome": {"text": "Interviewed 3 installers"}})

    code, out, _ = baton("log", "Interviewed 3 installers")

    assert code == 0
    assert api.calls("writeSessionLogLine")[0].body == {
        "project": PROJECT,
        "outcome": "Interviewed 3 installers",
        "branch": "main",
    }
    assert out == "Logged: Interviewed 3 installers\n"
