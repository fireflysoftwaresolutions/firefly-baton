"""Totals per agent kind on the running server and PostgreSQL 17 (R36.2, AC-129): a session's time counts to the host
kind of the agent its start resolved, read from identity's agents.

Ana, Ben and Cara each run a Claude Code and a Codex session in Payments and send one prompt from each through the
hook endpoint, as their CLIs do. The hooks record each session's interval with its agent; the test then moves each
interval to 09:00 to 09:05 UTC on a day 10 days back, so the day is past the 7-day replay bound and Lea, their lead,
may read others' time in it.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from baton_protocol.ids import encode
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_direct_record import checked
from packages.server.tests.mcp import conftest as served
from packages.server.tests.mcp.conftest import Member, Running, add_member
from packages.server.tests.mcp.support import http

pytestmark = pytest.mark.asyncio(loop_scope="module")

port, application, organization = served.port, served.application, served.organization
issue, start_session = served.issue, served.start_session

HOSTS = Path(__file__).resolve().parents[3] / "cli" / "tests" / "fixtures" / "hosts"
PROMPTS = {
    "claude-code": HOSTS / "claude-code-2.1.353" / "UserPromptSubmit.event.json",
    "codex": HOSTS / "codex-cli-0.177.4" / "UserPromptSubmit.event.json",
}


async def prompt(
    application: Running, organization: Organization, token: str, session_id: uuid.UUID, host: str
) -> None:
    """One recorded prompt of the host's CLI, sent to the session's hook endpoint."""
    event = json.loads(PROMPTS[host].read_text(encoding="utf-8"))
    event["repo"]["remote"] = f"github.com/{organization.slug}/repo"
    event["client"].update(seq=1, idempotency_key=f"{session_id}:1")
    async with http(token) as rest:
        answer = await rest.post(
            f"{application.url}/v1/sessions/{encode('ses', session_id)}/events",
            json=event,
            headers={"Idempotency-Key": uuid.uuid4().hex},
        )
    assert answer.status_code in (200, 201), answer.text


async def payments_month(
    baton: Any,
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
) -> tuple[str, str]:
    """Ana's, Ben's and Cara's Claude Code and Codex sessions, each with one prompt, moved to a final day: answers the
    month they fall in and a token of Lea, their lead."""
    ana = Member(organization.member_id, organization.device_id, organization.agent_id)
    people = [ana, await add_member(baton, organization, "Ben"), await add_member(baton, organization, "Cara")]
    lea = await add_member(baton, organization, "Lea")
    sessions: list[uuid.UUID] = []
    for person in people:
        token = await issue(organization, member=person)
        for host in PROMPTS:
            session_id = await start_session(token, organization, host_kind=host, project_id=organization.project_id)
            await prompt(application, organization, token, session_id, host)
            sessions.append(session_id)
    async with baton.transaction("baton_app", organization.id) as connection:
        today = (await connection.fetchval("SELECT now()")).astimezone(dt.UTC).date()
        start = dt.datetime.combine(today - dt.timedelta(days=10), dt.time(9), tzinfo=dt.UTC)
        counted = await connection.fetch(
            "SELECT session_id, count(*) AS intervals FROM active_intervals WHERE org_id = $1 GROUP BY session_id",
            organization.id,
        )
        assert {row["session_id"]: row["intervals"] for row in counted} == dict.fromkeys(sessions, 1)
        await connection.execute(
            "UPDATE active_intervals SET period = tstzrange($2, $3), last_event_at = $2 WHERE org_id = $1",
            organization.id,
            start,
            start + dt.timedelta(minutes=5),
        )
    return f"{start:%Y-%m}", await issue(organization, member=lea)


async def test_a_lead_reads_each_agent_kinds_total_over_three_people_from_the_hooks_sessions_on_postgresql(
    baton: Any,
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
) -> None:
    """AC-129 on PostgreSQL 17: Lea reads Payments' month grouped by agent kind and gets Claude Code's and Codex's
    totals, 5 wall minutes and 15 agent minutes each over all three people, within the project's 5 and 30."""
    month, leas = await payments_month(baton, application, organization, issue, start_session)

    async with http(leas) as rest:
        read = await rest.get(
            f"{application.url}/v1/accounting/time",
            params={
                "scope": "project",
                "id": encode("prj", organization.project_id),
                "group_by": "agent_kind",
                "month": month,
            },
        )
    figures = checked(read, "accountingTime", 200)

    assert (figures["wall_minutes"], figures["agent_minutes"], figures["contributors"], figures["suppressed"]) == (
        5.0,
        30.0,
        3,
        None,
    )
    assert figures["groups"] == [
        {"key": "claude-code", "wall_minutes": 5.0, "agent_minutes": 15.0, "suppressed": None},
        {"key": "codex", "wall_minutes": 5.0, "agent_minutes": 15.0, "suppressed": None},
    ]


async def test_a_leads_export_holds_the_months_total_and_each_agent_kinds_on_postgresql(
    baton: Any,
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
) -> None:
    """AC-130 on PostgreSQL 17: Lea's JSON export of the same month holds the totals her time read shows: the month's
    5 wall and 30 agent minutes over all three people, and Claude Code's and Codex's, from the hooks' sessions."""
    month, leas = await payments_month(baton, application, organization, issue, start_session)
    project = encode("prj", organization.project_id)

    async with http(leas) as rest:
        answered = await rest.get(
            f"{application.url}/v1/accounting/export", params={"scope": "project", "id": project, "month": month}
        )
    rows = checked(answered, "accountingExport", 200)["rows"]

    assert [
        (row["group"], row["key"], row["wall_minutes"], row["agent_minutes"], row["suppressed"])
        for row in rows
        if row["group"] in ("total", "agent_kind")
    ] == [
        ("total", month, 5.0, 30.0, None),
        ("agent_kind", "claude-code", 5.0, 15.0, None),
        ("agent_kind", "codex", 5.0, 15.0, None),
    ]
