"""Projects, milestones, notes, sources and corpora, teams, your work profile, agents and organization surfaces from
the CLI (R21, R42, R58, R59, ADR 0042, ADR 0045), against the contract-checked server."""

from __future__ import annotations

import argparse
import re
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from baton_cli_testing import golden
from baton_cli_testing.cli import MEMBER, PROJECT, SESSION, Baton, git_folder, signed_in

import baton_cli as cli_package
from baton_cli.cli import _parser

if TYPE_CHECKING:
    from baton_cli_testing.contract import ApiServer

TEAM = {"id": "team_01jfb0q4z6x8n2m4k6h8g0f2d4", "name": "Research", "archived": False, "version": 3}
ANA = {"id": MEMBER, "display_name": "Ana Ruiz"}
CORPUS = "src_01jfb0q4z6x8n2m4k6h8g0f2d4"
AGENT = "agt_01jfb0q4z6x8n2m4k6h8g0f2d4"


@pytest.fixture
def baton(sandbox: dict[str, str], api: ApiServer, tmp_path: Path) -> Baton:
    api.answer("resolveProject", {"project": {"id": PROJECT, "key": "acme/market-study"}, "coordinated": True})
    return signed_in(sandbox, api.origin, git_folder(tmp_path / "market-study"))


def test_creating_a_project_inside_an_agent_session_is_refused_before_anything_is_sent(
    baton: Baton, api: ApiServer
) -> None:
    baton.env["CLAUDECODE"] = "1"

    code, _, err = baton("project", "create", "acme/market-study", "--team", "Research")

    assert code == 2
    assert "outside the agent session" in err
    assert api.requests == []


def test_a_project_is_created_for_the_team_named(baton: Baton, api: ApiServer) -> None:
    api.answer("listTeams", {"items": [TEAM]})
    api.answer("createProject", {"key": "acme/market-study", "team": {"id": TEAM["id"], "name": "Research"}})

    code, out, _ = baton("project", "create", "acme/market-study", "--team", "research", "--name", "EU market study")

    assert code == 0
    assert api.calls("createProject")[0].body == {
        "key": "acme/market-study",
        "name": "EU market study",
        "team": TEAM["id"],
    }
    assert out == "Created project acme/market-study for the Research team.\n"


def test_project_set_changes_the_priority_and_no_command_changes_the_policy(baton: Baton, api: ApiServer) -> None:
    """AC-514 (in part: the CLI's half): ``baton project set`` sets the priority against the version it read, and no
    command of the CLI changes the project's policy, which only the console's editor does."""
    api.answer("getProject", {"id": PROJECT, "key": "acme/market-study", "version": 7})
    api.answer("updateProject", {"id": PROJECT, "key": "acme/market-study", "priority": "high", "version": 8})

    code, out, _ = baton("project", "set", "acme/market-study", "--priority", "high")

    assert code == 0
    [update] = api.calls("updateProject")
    assert update.body == {"priority": "high"}
    assert update.headers.get("if-match") == '"7"'
    assert out == "Changed acme/market-study (version 8).\n"

    def commands_of(parser: argparse.ArgumentParser, prefix: str) -> Iterator[str]:
        for action in parser._actions:
            if isinstance(action, argparse._SubParsersAction):
                for name, child in action.choices.items():
                    yield f"{prefix} {name}"
                    yield from commands_of(child, f"{prefix} {name}")

    commands = list(commands_of(_parser(), "baton"))
    assert "baton project set" in commands
    assert [name for name in commands if "polic" in name or "claim-rules" in name] == []
    sources = Path(cli_package.__file__).parent.rglob("*.py")
    assert [path.name for path in sources if re.search(r"put_(project_)?polic", path.read_text(encoding="utf-8"))] == []


def test_the_project_overview_prints_what_a_lead_reads(baton: Baton, api: ApiServer) -> None:
    """AC-333 (in part: the CLI's half against a fake API): the overview is read for the project named."""
    api.answer(
        "reportProjectOverview",
        {
            "project": {"id": PROJECT, "key": "acme/market-study", "name": "EU market study"},
            "milestones": [{"name": "Draft to client", "due_date": "2027-01-15", "items_done": 3, "items_total": 8}],
            "open_by_state": {"ready": 4, "in_progress": 2, "blocked": 1},
            "unassigned_items": 2,
            "unassigned_steps": 1,
            "overdue_items": 1,
            "blocked_items": 1,
            "live_sessions": 2,
        },
    )

    code, out, _ = baton("project", "overview")

    assert code == 0
    golden.check("project-overview", out)
    assert f"project={PROJECT}" in api.calls("reportProjectOverview")[0].path


def test_a_milestone_named_in_words_is_closed_against_its_version(baton: Baton, api: ApiServer) -> None:
    milestone = {"id": "mst_01jfb0q4z6x8n2m4k6h8g0f2d4", "name": "Draft to client", "version": 5}
    api.answer("listMilestones", {"items": [milestone]})
    api.answer("getMilestone", milestone)
    api.answer("transitionMilestone", {**milestone, "state": "done"})

    code, out, _ = baton("milestone", "close", "draft to client")

    assert code == 0
    assert api.calls("transitionMilestone")[0].body == {"event": "close", "base_version": 5}
    assert out == "Milestone Draft to client is done.\n"


def test_a_note_section_is_written_against_the_version_read(baton: Baton, api: ApiServer) -> None:
    api.answer("getNote", {"sections": [{"section": "current_state", "text": {"text": "old"}, "version": 6}]})
    api.answer("updateNoteSection", {"section": "current_state", "text": {"text": "new"}, "version": 7})

    code, out, _ = baton("note", "set", "current_state", "--text", "Sources gathered", "--reason", "end of day")

    sent = api.calls("updateNoteSection")[0]
    assert code == 0
    assert sent.path == f"/v1/projects/{PROJECT}/note/sections/current_state"
    assert sent.headers["if-match"] == '"6"'
    assert sent.body == {"text": "Sources gathered", "reason": "end of day"}
    assert out == "Saved the section current_state (version 7).\n"


@pytest.mark.parametrize(
    "written",
    ["reports/2026", "reports/2026/", r"reports\2026", "reports\\2026\\", "./reports/2026"],
    ids=["posix", "trailing-slash", "windows", "windows-trailing", "dot"],
)
def test_a_source_part_is_sent_as_a_wire_path_whatever_the_platform_wrote(
    baton: Baton, api: ApiServer, written: str
) -> None:
    api.answer(
        "bindSource",
        {"path_prefix": "reports/2026", "source": {"display_url": "https://acme.sharepoint.com/sites/research"}},
    )

    code, _, _ = baton(
        "source", "bind", "https://acme.sharepoint.com/sites/research", "--kind", "documents", "--prefix", written
    )

    assert code == 0
    assert api.calls("bindSource")[0].body == {
        "url": "https://acme.sharepoint.com/sites/research",
        "kind": "documents",
        "path_prefix": "reports/2026",
    }


def _corpus_binding(api: ApiServer) -> None:
    api.answer(
        "listBindings",
        [
            {
                "source": {
                    "id": "src_01jfb0q4z6x8n2m4k6h8g0f2zz",
                    "kind": "documents",
                    "normalized_url": "https://x.test/a",
                    "display_url": "https://x.test/a",
                }
            },
            {
                "source": {
                    "id": CORPUS,
                    "kind": "corpus",
                    "normalized_url": "urn:baton:corpus:market-sources",
                    "display_url": "urn:baton:corpus:market-sources",
                }
            },
        ],
    )


def test_a_corpus_entry_is_added_by_corpus_name_with_the_time_of_the_call(baton: Baton, api: ApiServer) -> None:
    """AC-279 (in part: the CLI's half against a fake API): the corpus entry is sent with the time of the call."""
    _corpus_binding(api)
    api.answer("addCorpusEntry", {"id": "cpe_01jfb0q4z6x8n2m4k6h8g0f2d4", "added_in_version": 4})

    code, out, _ = baton(
        "corpus",
        "add",
        "market-sources",
        "https://example.org/eu-heat-pumps-2026",
        "--title",
        "EU heat pump subsidies 2026",
    )

    sent = api.calls("addCorpusEntry")[0]
    assert code == 0
    assert sent.path == f"/v1/sources/{CORPUS}/corpus-entries"
    assert sent.body["uri"] == "https://example.org/eu-heat-pumps-2026"
    assert sent.body["title"] == "EU heat pump subsidies 2026"
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", sent.body["retrieved_at"])
    assert out == "Added cpe_01jfb0q4z6x8n2m4k6h8g0f2d4 to market-sources (corpus version 4).\n"


def test_a_corpus_entry_is_a_uri_or_a_result_and_never_both(baton: Baton, api: ApiServer) -> None:
    code, _, err = baton(
        "corpus", "add", CORPUS, "https://example.org/a", "--result", "res_01jfb0q4z6x8n2m4k6h8g0f2d4", "--title", "t"
    )

    assert code == 2
    assert "one of them" in err
    assert api.requests == []


def test_an_unknown_corpus_name_exits_4_and_says_where_to_look(baton: Baton, api: ApiServer) -> None:
    _corpus_binding(api)

    code, _, err = baton("corpus", "ls", "interviews")

    assert code == 4
    assert "baton source ls" in err


def test_the_team_view_prints_each_person_with_load_and_availability(baton: Baton, api: ApiServer) -> None:
    api.answer("listTeams", {"items": [TEAM]})
    api.answer(
        "reportTeam",
        {
            "team": {"id": TEAM["id"], "name": "Research"},
            "rows": [
                {
                    "member": ANA,
                    "role": "lead",
                    "capabilities": ["research", "writing"],
                    "load": {"open": 3, "capacity": 5},
                },
                {
                    "member": {"id": "mbr_01jfb0q4z6x8n2m4k6h8g0fben", "display_name": "Ben Ortiz"},
                    "role": "member",
                    "capabilities": [],
                    "load": {"open": 1, "capacity": 4},
                    "availability": {"away": True, "until": "2027-01-06"},
                },
            ],
        },
    )

    code, out, _ = baton("team", "show", "Research")

    assert code == 0
    golden.check("team-show", out)


@pytest.mark.parametrize(
    ("command", "operation"),
    [(("project", "overview"), "reportProjectOverview"), (("team", "show", "Research"), "reportTeam")],
)
def test_the_reports_of_the_present_refuse_as_of_before_anything_is_sent(
    command: tuple[str, ...], operation: str, baton: Baton, api: ApiServer, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, _ = baton(*command, "--as-of=1204330")

    assert code == 2
    assert out == ""
    assert "unrecognized arguments: --as-of=1204330" in capsys.readouterr().err  # argparse writes to sys.stderr
    assert api.calls(operation) == []


def test_team_membership_needs_the_admin_token_and_says_how_to_get_it(baton: Baton, api: ApiServer) -> None:
    api.answer("listTeams", {"items": [TEAM]})

    code, _, err = baton("team", "add", "Research", MEMBER, "--lead")

    assert code == 2
    assert "baton login --admin" in err
    assert api.calls("addTeamMember") == []

    api.answer("addTeamMember", {"role": "lead"})
    code, _, _ = baton.with_admin_token()("team", "add", "Research", MEMBER, "--lead")

    sent = api.calls("addTeamMember")[0]
    assert code == 0
    assert sent.headers["authorization"] == "Bearer btn_adm_secret"
    assert sent.path == f"/v1/teams/{TEAM['id']}/members/{MEMBER}"
    assert sent.body == {"role": "lead"}


def test_an_away_period_is_recorded_for_the_signed_in_person(baton: Baton, api: ApiServer) -> None:
    api.answer("getMe", {"member": ANA})
    api.answer(
        "addAwayPeriod", {"id": "awy_01jfb0q4z6x8n2m4k6h8g0f2d4", "starts_on": "2026-12-24", "ends_on": "2027-01-06"}
    )

    code, out, _ = baton("me", "away", "add", "2026-12-24", "2027-01-06", "--note", "holidays")

    assert code == 0
    assert api.calls("addAwayPeriod")[0].path == f"/v1/members/{MEMBER}/away-periods"
    assert api.calls("addAwayPeriod")[0].body == {
        "starts_on": "2026-12-24",
        "ends_on": "2027-01-06",
        "note": "holidays",
    }
    assert out == "Away from 2026-12-24 to 2027-01-06 (awy_01jfb0q4z6x8n2m4k6h8g0f2d4).\n"


def test_away_periods_are_listed_with_the_text_of_their_note(baton: Baton, api: ApiServer) -> None:
    api.answer("getMe", {"member": ANA})
    api.answer(
        "listAwayPeriods",
        {
            "items": [
                {
                    "id": "awy_01jfb0q4z6x8n2m4k6h8g0f2d4",
                    "starts_on": "2026-12-24",
                    "ends_on": "2027-01-06",
                    "note": {"text": "holidays", "author": ANA},
                },
                {"id": "awy_01jfb0q4z6x8n2m4k6h8g0f2d5", "starts_on": "2027-02-10", "ends_on": "2027-02-12"},
            ],
            "next_cursor": None,
        },
    )

    code, out, _ = baton("me", "away", "ls")

    assert code == 0
    golden.check("away-ls", out)


def test_agent_set_changes_the_sessions_own_agent_with_its_session_token(baton: Baton, api: ApiServer) -> None:
    """AC-279 (in part: the CLI's half against a fake API, without the console confirmation): the agent's capabilities
    are sent as the session's own agent's."""
    baton.in_agent_session()
    api.answer("getSession", {"id": SESSION, "agent": {"id": AGENT, "host_kind": "claude-code"}})
    api.answer("listAgents", {"items": [{"id": AGENT, "host_kind": "claude-code", "version": 2}]})
    api.answer("updateAgent", {"id": AGENT, "host_kind": "claude-code", "capabilities": ["research", "writing"]})

    code, out, _ = baton("agent", "set", "--capabilities", "research, writing")

    sent = api.calls("updateAgent")[0]
    assert code == 0
    assert sent.headers["authorization"] == "Bearer btn_ses_secret"
    assert sent.headers["if-match"] == '"2"'
    assert sent.body == {"capabilities": ["research", "writing"]}
    assert out == f"Agent {AGENT} (claude-code): capabilities research, writing.\n"


def test_switching_a_surface_on_keeps_the_others_and_uses_the_admin_token(baton: Baton, api: ApiServer) -> None:
    surfaces = {"claude_connectors": False, "chatgpt_app": True, "api_tokens": False}
    api.answer("getOrganization", {"name": "Acme", "surfaces": surfaces, "version": 9})
    api.answer("updateOrganization", {"name": "Acme", "surfaces": {**surfaces, "claude_connectors": True}})

    code, out, _ = baton.with_admin_token()(
        "org", "surface", "claude-connectors", "on", "--reason", "The team works from Claude."
    )

    sent = api.calls("updateOrganization")[0]
    assert code == 0
    assert sent.headers["authorization"] == "Bearer btn_adm_secret"
    assert sent.headers["if-match"] == '"9"'
    assert sent.body["surfaces"] == {"claude_connectors": True, "chatgpt_app": True, "api_tokens": False}
    assert sent.body["reason"] == "The team works from Claude."
    assert out == "claude-connectors is on for Acme.\n"


@pytest.mark.parametrize(
    ("reason", "says"),
    [
        ((), "the following arguments are required: --reason"),
        (("--reason", "on"), "a change of surfaces needs --reason of at least 10 characters, saying why"),
    ],
)
def test_switching_a_surface_without_a_reason_is_refused_before_anything_is_sent(
    baton: Baton, api: ApiServer, capsys: pytest.CaptureFixture[str], reason: tuple[str, ...], says: str
) -> None:
    code, _, err = baton.with_admin_token()("org", "surface", "claude-connectors", "on", *reason)

    assert code == 2
    assert says in err + capsys.readouterr().err
    assert api.requests == []


def test_the_note_prints_each_section_with_its_version_and_text(baton: Baton, api: ApiServer) -> None:
    api.answer(
        "getNote",
        {
            "sections": [
                {
                    "section": "purpose",
                    "text": {"text": "Size the EU heat pump market for the 2027 plan."},
                    "version": 2,
                },
                {"section": "current_state", "text": {"text": "Sources gathered; drafting chapter 2."}, "version": 7},
                {
                    "section": "other-open-questions",
                    "title": "Open questions",
                    "text": {"text": "Is Spain in scope?"},
                    "version": 1,
                },
            ]
        },
    )

    code, out, _ = baton("note", "show")

    assert code == 0
    golden.check("note-show", out)
