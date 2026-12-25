"""The report tools within 64 KiB, as ADR 0038 caps every MCP answer's structured content, against the running server
(contracts/mcp.md: ``baton_team_view``, ``baton_project_overview``, ``baton_standup``).

The Field research team has grown to a few hundred people: its view, its project's overview with hundreds of
milestones and the standup of a day with hundreds of session notes all pass 64 KiB. Each answer lists what fits, in
the order the report gives, cut from the end, with each authored text in its frame as it is sent; its text says how
many it left out and how to narrow the read.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.integration.mcp.answers import framed_for_agents
from baton_server.integration.mcp.tools.reports import fit_overview, fit_standup, overview_text
from baton_server.integration.mcp.tools.status import STRUCTURED_LIMIT, structured_size
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import Running, add_member
from packages.server.tests.mcp.support import connected, text_of
from packages.server.tests.mcp.test_reports import join_team, rest

pytestmark = pytest.mark.asyncio(loop_scope="module")

MODERN = "2026-07-28"
WITHIN = "to keep the answer within 64 KiB"
PEOPLE = 400
DESCRIPTION = "Interview five regions.\nCode each with two readers.\nSum it up for the review.\n" * 3
"""A milestone's description of many short lines, which grows by a quote mark on each in its frame."""


async def team_of_many(baton: Any, organization: Organization) -> list[uuid.UUID]:
    await join_team(baton, organization)
    names = [f"Researcher {n:03d} of the field survey" for n in range(PEOPLE)]
    return [(await add_member(baton, organization, display_name)).member_id for display_name in names]


async def call(application: Running, token: str, tool: str, arguments: dict[str, Any]) -> tuple[dict[str, Any], str]:
    async with connected(application.url, token, MODERN) as client:
        answer = await client.call_tool(tool, arguments)
    assert not answer.is_error, text_of(answer)
    return dict(answer.structured_content or {}), text_of(answer)


async def test_a_large_teams_view_lists_the_people_that_fit_and_says_how_many_are_not_listed(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    await team_of_many(baton, organization)
    token = await issue(organization)
    team = encode("team", organization.team_id)
    viewed, text = await call(application, token, "baton_team_view", {"team": team})
    expected = framed_for_agents(await rest(application, token, f"/v1/reports/team?team={team}"))
    assert structured_size(expected) > STRUCTURED_LIMIT
    assert structured_size(viewed) <= STRUCTURED_LIMIT
    rows = viewed["rows"]
    assert 0 < len(rows) < len(expected["rows"])
    assert viewed == {**expected, "rows": expected["rows"][: len(rows)]}  # the first people, in name order
    missing = len(expected["rows"]) - len(rows)
    assert f"{missing} more people are not listed, {WITHIN}" in text.splitlines()[1]
    assert "the team's page in the baton console lists everyone" in text


async def test_a_large_projects_overview_lists_what_fits_and_says_how_many_milestones_are_not_listed(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    await join_team(baton, organization)
    async with baton.transaction("baton_app", organization.id) as connection:
        for n in range(400):
            text_id = uuid.uuid4()
            await connection.execute(
                "INSERT INTO texts (org_id, id, field, author_member_id, body, salt, commitment) VALUES ($1, $2, "
                "'description', $3, $4, substring(sha256('salt'::bytea) FROM 1 FOR 16), sha256('commitment'::bytea))",
                organization.id,
                text_id,
                organization.member_id,
                DESCRIPTION,
            )
            await connection.execute(
                "INSERT INTO baton.milestones (org_id, id, project_id, name, description_text_id) "
                "VALUES ($1, $2, $3, $4, $5)",
                organization.id,
                uuid.uuid4(),
                organization.project_id,
                f"Survey wave {n:03d}: interviews, coding and the regional summary of the field desk",
                text_id,
            )
    token = await issue(organization)
    project = encode("prj", organization.project_id)
    overview, text = await call(application, token, "baton_project_overview", {"project": project})
    expected = framed_for_agents(await rest(application, token, f"/v1/reports/project-overview?project={project}"))
    assert structured_size(expected) > STRUCTURED_LIMIT
    assert structured_size(overview) <= STRUCTURED_LIMIT
    milestones = overview["milestones"]
    assert 0 < len(milestones) < len(expected["milestones"])
    assert overview == {**expected, "milestones": expected["milestones"][: len(milestones)]}
    missing = len(expected["milestones"]) - len(milestones)
    assert f"{missing} more milestones are not listed, {WITHIN}" in text.splitlines()[1]
    assert "the project's Overview in the baton console lists them all" in text


def overview_in_flight(runs: int) -> dict[str, Any]:
    """A project's overview as its REST answer gives it, with ``runs`` runs in flight and every list else empty."""
    project = {"id": "prj_01jfb0q4z6x8n2m4k6h8g0f2d4", "key": "FIELD", "name": "Field research", "status": "active"}
    return {
        "project": {**project, "priority": "normal", "health": "on_track", "health_reason": None, "time_zone": "UTC"},
        "milestones": [],
        "open_by_state": {},
        "open_by_person": [],
        "unassigned_items": 0,
        "unassigned_steps": 0,
        "overdue_items": 0,
        "blocked_items": 0,
        "over_limit_columns": [],
        "take_requests_waiting": [],
        "step_approvals_waiting": [],
        "runs_active": [f"run_01jfb0q4z6x8n2m4k6h{n:07d}" for n in range(runs)],
        "needs_new_responsible": [],
        "live_sessions": runs,
        "latest_status": None,
    }


async def test_a_project_with_many_runs_in_flight_lists_the_runs_that_fit_and_says_how_many_are_not_listed() -> None:
    """Every other list is empty: the runs in flight alone pass 64 KiB, so they are the list cut."""
    report = overview_in_flight(2100)
    assert structured_size(framed_for_agents(report)) > STRUCTURED_LIMIT
    overview = dict(report)
    cut = fit_overview(overview)
    assert structured_size(framed_for_agents(overview)) <= STRUCTURED_LIMIT
    runs = overview["runs_active"]
    assert 0 < len(runs) < 2100
    assert overview == {**report, "runs_active": report["runs_active"][: len(runs)]}
    text = overview_text(overview, 6000, cut)
    assert f"{2100 - len(runs)} more active runs are not listed, {WITHIN}" in text.splitlines()[1]


async def test_a_large_standup_lists_the_entries_that_fit_and_says_how_to_narrow_it(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    people = await team_of_many(baton, organization)
    async with baton.transaction("baton_app", organization.id) as connection:
        for member in people:
            text_id = uuid.uuid4()
            await connection.execute(
                "INSERT INTO texts (org_id, id, field, author_member_id, body, salt, commitment) VALUES ($1, $2, "
                "'outcome', $3, $4, substring(sha256('salt'::bytea) FROM 1 FOR 16), sha256('commitment'::bytea))",
                organization.id,
                text_id,
                member,
                "Coded the second wave of interviews and drafted the regional summary for the review on Monday.",
            )
            await connection.execute(
                "INSERT INTO baton.session_log_lines (org_id, id, project_id, member_id, outcome_text_id, at) "
                "VALUES ($1, $2, $3, $4, $5, now())",
                organization.id,
                uuid.uuid4(),
                organization.project_id,
                member,
                text_id,
            )
    token = await issue(organization)
    since = (dt.datetime.now(dt.UTC) - dt.timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    standup, text = await call(application, token, "baton_standup", {"since": since})
    expected = framed_for_agents(await rest(application, token, f"/v1/reports/standup?since={since}"))
    assert structured_size(expected) > STRUCTURED_LIMIT
    assert structured_size(standup) <= STRUCTURED_LIMIT
    entries = standup["entries"]
    assert 0 < len(entries) < len(expected["entries"])
    assert standup == {**expected, "entries": expected["entries"][: len(entries)]}
    missing = len(expected["entries"]) - len(entries)
    assert f"{missing} more entries are not listed, {WITHIN}" in text.splitlines()[1]
    assert "narrow it to a project, a person or a team, or a later since" in text


LISTS = ("closed", "started", "blocked", "results", "handoffs")
"""The lists of a standup entry that name ids its titles describe."""


def entry(number: int, closed: list[str], **others: list[str]) -> dict[str, Any]:
    member = {"id": f"mbr_01jfb0q4z6x8n2m4k6h8g{number:05d}", "display_name": f"Researcher {number:03d}"}
    lists = {"closed": closed, "started": [], "blocked": [], "results": [], "handoffs": [], **others}
    return {"member": member, "project": None, **lists, "session_lines": []}


def title(ref: str) -> dict[str, Any]:
    return {"kind": "item", "title": f"Interview {ref} " + "x" * 150, "item_state": "done"}


async def test_a_cut_standup_keeps_the_titles_of_the_entries_it_lists_and_only_those() -> None:
    """The titles of the entries left out make room too, and the first entries keep theirs, whichever list names
    the id: the first entry has one in each list besides what it closed."""
    refs = [f"T-{n:012d}" for n in range(600)]
    others = {
        "started": ["T-started00001"],
        "blocked": ["T-blocked00001"],
        "results": ["res_01jfb0q4z6x8n2m4k6h8g0f2d4"],
        "handoffs": ["hof_01jfb0q4z6x8n2m4k6h8g0f2d4"],
    }
    firsts = [ref for named in others.values() for ref in named]
    report = {
        "since": "2026-12-18T17:00:00+01:00",
        "time_zone": "Europe/Madrid",
        "entries": [entry(0, refs[:3], **others)] + [entry(n, refs[n * 3 : n * 3 + 3]) for n in range(1, 200)],
        "titles": {ref: title(ref) for ref in refs + firsts},
    }
    fitted, missing = fit_standup(report)
    kept = fitted["entries"]
    assert structured_size(fitted) <= STRUCTURED_LIMIT
    assert kept
    assert missing == 200 - len(kept)
    assert kept == report["entries"][: len(kept)]
    assert fitted["titles"] == {ref: report["titles"][ref] for ref in refs[: len(kept) * 3] + firsts}
    # The cut keeps as many entries as fit: one more would pass the ceiling.
    one_more = report["entries"][: len(kept) + 1]
    named = {ref for one in one_more for key in LISTS for ref in one[key]}
    larger = {**report, "entries": one_more, "titles": {ref: report["titles"][ref] for ref in named}}
    assert structured_size(larger) > STRUCTURED_LIMIT
