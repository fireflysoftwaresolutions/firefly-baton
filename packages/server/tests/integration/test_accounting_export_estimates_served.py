"""A project's accounting export holds its estimates on the running server and PostgreSQL 17 (R36.6, R36.3): after
the time rows, one estimate row per row the estimates read answers the reader for the project and month, in its
order and with its figures, so the file holds what the accounting view shows (AC-130). Ana works the steps; Lea, of
the same team, reads beside her: Ana's own time is hers to see, and Lea sees one person's time only withheld.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import decode, encode
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_accounting_months_served import (
    closed_step,
    ended_run,
    estimate_rows,
    months_back,
    started_run,
    worked,
)
from packages.server.tests.integration.test_direct_record import checked
from packages.server.tests.mcp import conftest as served
from packages.server.tests.mcp.conftest import Running, add_member
from packages.server.tests.mcp.support import http

pytestmark = pytest.mark.asyncio(loop_scope="module")

port, application, organization = served.port, served.application, served.organization
issue, start_session = served.issue, served.start_session

FEWER = "fewer than 3 people"
NOT_FINAL = "the month is not final"
PAST_RETENTION = "past retention"
TIME_ONLY = ("kind_of_work", "estimate_minutes", "actual_minutes", "ratio")


async def exported(
    application: Running, token: str, month: str, scope: str, scope_id: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The reader's export of the scope's month, checked against the contract: its time rows, each with the estimate
    columns null, then its estimate rows, which come after every time row."""
    async with http(token) as rest:
        answered = await rest.get(
            f"{application.url}/v1/accounting/export", params={"scope": scope, "id": scope_id, "month": month}
        )
    rows: list[dict[str, Any]] = checked(answered, "accountingExport", 200)["rows"]
    groups = [row["group"] for row in rows]
    cut = groups.index("estimate") if "estimate" in groups else len(rows)
    time, estimates = rows[:cut], rows[cut:]
    assert all(row["group"] != "estimate" for row in time)
    assert all(row[name] is None for row in time for name in TIME_ONLY)
    assert all(row["group"] == "estimate" for row in estimates)
    return time, estimates


def as_exported(rows: list[dict[str, Any]], project: str) -> list[dict[str, Any]]:
    """The estimates read's rows as a project's export holds them."""
    return [
        {
            "scope": "project",
            "id": project,
            "group": "estimate",
            "key": row["ref"],
            "wall_minutes": None,
            "agent_minutes": None,
            "kind_of_work": row["kind_of_work"],
            "estimate_minutes": row["estimate_minutes"],
            "actual_minutes": row["actual_minutes"],
            "ratio": row["ratio"],
            "suppressed": row["suppressed"],
        }
        for row in rows
    ]


def figures(rows: list[dict[str, Any]]) -> list[tuple[str, int | None, float | None, float | None, str | None]]:
    return [
        (row["key"], row["estimate_minutes"], row["actual_minutes"], row["ratio"], row["suppressed"]) for row in rows
    ]


async def test_a_projects_export_of_a_final_month_holds_the_estimate_rows_the_estimates_read_answers_on_postgresql(
    baton: Any,
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
) -> None:
    """The organization keeps 3 months, so the month 2 months back is final and the reads answer it. That month Ana
    worked 20 minutes on the comparison step, estimated at 20, of a run started in it, and 30 minutes on the rules
    step, estimated at 30, of a run started 4 months back, which retention is removing. Ana's export of the project's
    month holds, after its time rows, the estimate rows her estimates read answers: the comparison step and its run
    at 20 minutes, ratio 1.0, and the rules step and its run "past retention", with no share. Lea's export holds hers:
    the comparison rows withheld, "fewer than 3 people", since they are Ana's time alone, and the same "past
    retention" rows."""
    async with baton.transaction("baton_app", organization.id) as connection:
        now: dt.datetime = await connection.fetchval("SELECT now()")
        await connection.execute("UPDATE organizations SET retention_months = 3 WHERE id = $1", organization.id)
    final, old = months_back(now, 2), months_back(now, 4)

    def on(day: int, hour: int, minute: int = 0) -> dt.datetime:
        return dt.datetime.combine(final.replace(day=day), dt.time(hour, minute), tzinfo=dt.UTC)

    token = await issue(organization)
    lea = await issue(organization, member=await add_member(baton, organization, "Lea"))
    session_id = await start_session(token, organization, project_id=organization.project_id)
    compare, (comparing,) = await started_run(
        application,
        organization,
        token,
        session_id,
        estimate_minutes=20,
        steps=[{"name": "Compare the regional programmes", "estimate_minutes": 20}],
    )
    await worked(baton, organization, session_id, comparing, on(2, 9, 40), 20)
    await closed_step(baton, organization, comparing, on(2, 10))
    await ended_run(baton, organization, compare, on(2, 12))
    rules, (reading,) = await started_run(
        application,
        organization,
        token,
        session_id,
        estimate_minutes=30,
        steps=[{"name": "Read the programme's rules", "estimate_minutes": 30}],
    )
    await worked(baton, organization, session_id, reading, on(3, 9, 30), 30)
    await closed_step(baton, organization, reading, on(3, 10))
    await ended_run(baton, organization, rules, on(3, 12))
    async with baton.transaction("baton_app", organization.id) as connection:
        for run, started in ((compare, on(2, 8)), (rules, dt.datetime.combine(old, dt.time(8), tzinfo=dt.UTC))):
            await connection.execute(
                "UPDATE progress_runs SET started_at = $3 WHERE org_id = $1 AND id = $2",
                organization.id,
                decode(run, "run"),
                started,
            )
    month, project = f"{final:%Y-%m}", encode("prj", organization.project_id)

    _, anas = await exported(application, token, month, "project", project)
    _, leas = await exported(application, lea, month, "project", project)

    assert anas == as_exported(await estimate_rows(application, organization, token, month), project)
    assert leas == as_exported(await estimate_rows(application, organization, lea, month), project)
    step_comparing, step_reading = f"step:{encode('stp', comparing)}", f"step:{encode('stp', reading)}"
    assert figures(anas) == [
        (step_comparing, 20, 20.0, 1.0, None),
        (f"run:{compare}", 20, 20.0, 1.0, None),
        (step_reading, 30, None, None, PAST_RETENTION),
        (f"run:{rules}", 30, None, None, PAST_RETENTION),
    ]
    assert figures(leas) == [
        (step_comparing, 20, None, None, FEWER),
        (f"run:{compare}", 20, None, None, FEWER),
        (step_reading, 30, None, None, PAST_RETENTION),
        (f"run:{rules}", 30, None, None, PAST_RETENTION),
    ]


async def test_a_projects_export_of_the_current_month_holds_its_estimate_rows_with_only_the_readers_share_on_postgresql(
    baton: Any,
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
) -> None:
    """Ana worked 10 minutes on the collection step, estimated at 15, and closed it through the server today: the
    month is not final. Ana's export of the project's month holds the step's row as her estimates read answers it, with
    ratio null, "the month is not final" and her own 10 minutes; Lea's holds it with no share, since none of the time
    is hers. Ana's export of her own month holds no estimate row: a month's estimates are rows of a project."""
    token = await issue(organization)
    lea = await issue(organization, member=await add_member(baton, organization, "Lea"))
    session_id = await start_session(token, organization, project_id=organization.project_id)
    run, (collect, _) = await started_run(
        application,
        organization,
        token,
        session_id,
        steps=[
            {"name": "Collect the regional programmes", "estimate_minutes": 15},
            {"name": "Compare the regional programmes"},
        ],
    )
    async with baton.transaction("baton_app", organization.id) as connection:
        now: dt.datetime = await connection.fetchval("SELECT now()")
    await worked(baton, organization, session_id, collect, now - dt.timedelta(minutes=30), 10)
    step = f"{application.url}/v1/runs/{run}/steps/{encode('stp', collect)}"
    async with http(token) as rest:
        started = await rest.post(f"{step}/transitions", json={"event": "start"}, headers={"Idempotency-Key": "start"})
        assert started.status_code == 200, started.text
        closed = await rest.post(
            f"{step}/transitions",
            json={"event": "close", "glyph": "✓", "text": "Every region is listed."},
            headers={"Idempotency-Key": "close"},
        )
        assert closed.status_code == 200, closed.text
    async with baton.transaction("baton_app", organization.id) as connection:
        month = f"{await connection.fetchval('SELECT now()'):%Y-%m}"
    project = encode("prj", organization.project_id)

    _, anas = await exported(application, token, month, "project", project)
    _, leas = await exported(application, lea, month, "project", project)
    mine, none = await exported(application, token, month, "member", "me")

    assert anas == as_exported(await estimate_rows(application, organization, token, month), project)
    assert leas == as_exported(await estimate_rows(application, organization, lea, month), project)
    assert figures(anas) == [(f"step:{encode('stp', collect)}", 15, 10.0, None, NOT_FINAL)]
    assert figures(leas) == [(f"step:{encode('stp', collect)}", 15, None, None, NOT_FINAL)]
    assert [row["group"] for row in mine][:1] == ["total"]
    assert none == []
