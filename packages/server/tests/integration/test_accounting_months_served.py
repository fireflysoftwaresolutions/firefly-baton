"""The accounting reads by calendar month on the running server and PostgreSQL 17 (D986, C-SN-07, C-SN-08): the month
follows the organization's time zone, read from identity's organization, and a step counts in the month of its close,
read from execution's run steps. Madrid's November starts at 23:00 UTC on October 31, so a step closed at 23:30 UTC
that day is November's there, and October's in UTC.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from collections.abc import Callable
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from asyncpg import Range

from baton_protocol.ids import decode, encode
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp import conftest as served
from packages.server.tests.mcp.conftest import Running
from packages.server.tests.mcp.support import http

pytestmark = pytest.mark.asyncio(loop_scope="module")

port, application, organization = served.port, served.application, served.organization
issue, start_session = served.issue, served.start_session


def utc(day: int, hour: int, minute: int = 0) -> dt.datetime:
    return dt.datetime(2026, 10, day, hour, minute, tzinfo=dt.UTC)


async def finished_run(
    baton: Any,
    application: Running,
    organization: Organization,
    token: str,
    session_id: uuid.UUID,
    estimate: int,
    times: tuple[dt.datetime, dt.datetime, dt.datetime],
    worked: tuple[dt.datetime, dt.datetime],
) -> tuple[str, uuid.UUID]:
    """A done run of one research step, started through the server; its step starts and closes and the run ends at
    ``times``, and the step's active time is ``worked``, all written as the server would have recorded them."""
    async with http(token) as rest:
        started = await rest.post(
            f"{application.url}/v1/runs",
            json={
                "goal": "Desk research on heat pump subsidies",
                "project": encode("prj", organization.project_id),
                "session": encode("ses", session_id),
                "steps": [{"name": "Compare the regional programmes", "estimate_minutes": estimate}],
            },
        )
    assert started.status_code == 201, started.text
    run = started.json()["id"]
    opened, closed, ended = times
    async with baton.transaction("baton_app", organization.id) as connection:
        step = await connection.fetchval(
            "SELECT id FROM run_steps WHERE org_id = $1 AND run_id = $2", organization.id, decode(run, "run")
        )
        await connection.execute(
            "UPDATE run_steps SET state = 'done', evidence = $5, started_at = $3, closed_at = $4 "
            "WHERE org_id = $1 AND id = $2",
            organization.id,
            step,
            opened,
            closed,
            json.dumps({"glyph": "✓", "text_id": None, "result_ids": []}),
        )
        await connection.execute(
            "UPDATE progress_runs SET state = 'done', ended_at = $3 WHERE org_id = $1 AND id = $2",
            organization.id,
            decode(run, "run"),
            ended,
        )
        await connection.execute(
            "INSERT INTO active_intervals (org_id, id, session_id, member_id, agent_id, project_id, step_id, "
            "period, last_event_at) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)",
            organization.id,
            uuid.uuid4(),
            session_id,
            organization.member_id,
            organization.agent_id,
            organization.project_id,
            step,
            Range(worked[0], worked[1], lower_inc=True, upper_inc=False),
            worked[1] - dt.timedelta(minutes=5),
        )
    return run, step


async def test_a_step_closed_after_madrids_midnight_counts_in_madrids_november(
    baton: Any,
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
) -> None:
    """October and November 2026 are final: the reader's own work carries numbers. The step closed at 23:30 UTC on
    October 31 is November's row in Madrid, with its run; the step closed at 22:30 UTC, and its run, are October's.
    The time report puts the second step's 20 minutes on November 1 and the first step's on October 31."""
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute("UPDATE organizations SET time_zone = 'Europe/Madrid' WHERE id = $1", organization.id)
    token = await issue(organization)
    session_id = await start_session(token, organization, project_id=organization.project_id)
    # 22:00 to 22:30 UTC on October 31: 23:30 in Madrid, October
    first, collect = await finished_run(
        baton,
        application,
        organization,
        token,
        session_id,
        20,
        (utc(31, 22), utc(31, 22, 30), utc(31, 22, 40)),
        (utc(31, 22), utc(31, 22, 20)),
    )
    # started at 23:45 in Madrid (October), closed at 00:30 on November 1 there (23:30 UTC): November
    run, compare = await finished_run(
        baton,
        application,
        organization,
        token,
        session_id,
        40,
        (utc(31, 22, 45), utc(31, 23, 30), utc(31, 23, 45)),
        (utc(31, 23, 5), utc(31, 23, 25)),
    )
    project = encode("prj", organization.project_id)

    async with http(token) as rest:
        estimates = {
            month: await rest.get(
                f"{application.url}/v1/accounting/estimates", params={"project": project, "month": month}
            )
            for month in ("2026-10", "2026-11")
        }
        times = {
            month: await rest.get(
                f"{application.url}/v1/accounting/time",
                params={"scope": "project", "id": project, "group_by": "day", "month": month},
            )
            for month in ("2026-10", "2026-11")
        }

    assert all(answer.status_code == 200 for answer in (*estimates.values(), *times.values()))
    rows = {month: answer.json()["rows"] for month, answer in estimates.items()}
    assert [(row["ref"], row["actual_minutes"], row["ratio"]) for row in rows["2026-10"]] == [
        (f"step:{encode('stp', collect)}", 20.0, 1.0),
        (f"run:{first}", 20.0, None),  # the run has no estimate of its own
    ]
    assert [(row["ref"], row["actual_minutes"], row["ratio"]) for row in rows["2026-11"]] == [
        (f"step:{encode('stp', compare)}", 20.0, 0.5),
        (f"run:{run}", 20.0, None),
    ]
    assert estimates["2026-11"].json()["final_from"] == "2026-12-07T23:00:00.000000Z"  # Madrid's December 1, + 7 days
    november, october = times["2026-11"].json(), times["2026-10"].json()
    assert (november["from"], november["to"]) == ("2026-10-31T23:00:00.000000Z", "2026-11-30T23:00:00.000000Z")
    assert [(g["key"], g["wall_minutes"]) for g in november["groups"]] == [("2026-11-01", 20.0)]
    assert [(g["key"], g["wall_minutes"]) for g in october["groups"]] == [("2026-10-31", 20.0)]


async def test_yesterday_counts_only_the_readers_own_time_until_the_replay_bound_passes(
    baton: Any,
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
) -> None:
    """D1019: a replayed event up to 7 days late can still add to an ended day, so yesterday in Madrid is a group of
    the reader's own 20 minutes, "the day is not final", by the database's clock."""
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute("UPDATE organizations SET time_zone = 'Europe/Madrid' WHERE id = $1", organization.id)
        now: dt.datetime = await connection.fetchval("SELECT now()")
    madrid = ZoneInfo("Europe/Madrid")
    yesterday = now.astimezone(madrid).date() - dt.timedelta(days=1)
    start = dt.datetime.combine(yesterday, dt.time(10), tzinfo=madrid)
    token = await issue(organization)
    session_id = await start_session(token, organization, project_id=organization.project_id)
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO active_intervals (org_id, id, session_id, member_id, agent_id, project_id, period, "
            "last_event_at) VALUES ($1, $2, $3, $4, $5, $6, $7, $8)",
            organization.id,
            uuid.uuid4(),
            session_id,
            organization.member_id,
            organization.agent_id,
            organization.project_id,
            Range(start, start + dt.timedelta(minutes=20), lower_inc=True, upper_inc=False),
            start + dt.timedelta(minutes=15),
        )

    async with http(token) as rest:
        read = await rest.get(
            f"{application.url}/v1/accounting/time",
            params={
                "scope": "project",
                "id": encode("prj", organization.project_id),
                "group_by": "day",
                "month": f"{yesterday:%Y-%m}",
            },
        )

    assert read.status_code == 200, read.text
    assert [(g["key"], g["wall_minutes"], g["suppressed"]) for g in read.json()["groups"]] == [
        (yesterday.isoformat(), 20.0, "the day is not final")
    ]
