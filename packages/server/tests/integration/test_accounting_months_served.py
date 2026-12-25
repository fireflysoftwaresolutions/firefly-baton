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
from packages.server.tests.mcp.conftest import Running, add_member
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


async def started_run(
    application: Running, organization: Organization, token: str, session_id: uuid.UUID, **plan: Any
) -> tuple[str, list[uuid.UUID]]:
    """A run started through the server with ``plan`` (its steps, kind of work, estimate): its id and its steps' ids,
    in their order."""
    async with http(token) as rest:
        started = await rest.post(
            f"{application.url}/v1/runs",
            json={"goal": "Desk research on heat pump subsidies", "project": encode("prj", organization.project_id)}
            | {"session": encode("ses", session_id)}
            | plan,
        )
    assert started.status_code == 201, started.text
    run: str = started.json()["id"]
    return run, [decode(step["id"], "stp") for step in started.json()["steps"]]


async def closed_step(baton: Any, organization: Organization, step: uuid.UUID, closed: dt.datetime) -> None:
    """The step closed done at ``closed``, as a server before the step kept its first close recorded it."""
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE run_steps SET state = 'done', evidence = $4, started_at = $3::timestamptz - interval '1 hour', "
            "closed_at = $3 "
            "WHERE org_id = $1 AND id = $2",
            organization.id,
            step,
            closed,
            json.dumps({"glyph": "✓", "text_id": None, "result_ids": []}),
        )


async def ended_run(baton: Any, organization: Organization, run: str, ended: dt.datetime) -> None:
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE progress_runs SET state = 'done', ended_at = $3 WHERE org_id = $1 AND id = $2",
            organization.id,
            decode(run, "run"),
            ended,
        )


async def worked(
    baton: Any, organization: Organization, session_id: uuid.UUID, step: uuid.UUID, start: dt.datetime, minutes: int
) -> None:
    async with baton.transaction("baton_app", organization.id) as connection:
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
            Range(start, start + dt.timedelta(minutes=minutes), lower_inc=True, upper_inc=False),
            start + dt.timedelta(minutes=minutes - 1),
        )


async def estimate_rows(application: Running, organization: Organization, token: str, month: str) -> list[Any]:
    async with http(token) as rest:
        read = await rest.get(
            f"{application.url}/v1/accounting/estimates",
            params={"project": encode("prj", organization.project_id), "month": month},
        )
    assert read.status_code == 200, read.text
    rows: list[Any] = read.json()["rows"]
    return rows


async def test_a_step_reopened_and_closed_again_months_later_stays_in_the_month_it_first_closed(
    baton: Any,
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
) -> None:
    """The step closed on October 30 after 20 minutes is reopened through the server, worked on for 30 more minutes
    on November 1 and closed again today: it stays October's row with the 20 minutes up to its first close, and
    today's month has no row of it; its run, ended on November 2, is November's with all 50 minutes."""
    token = await issue(organization)
    session_id = await start_session(token, organization, project_id=organization.project_id)
    run, (collect,) = await started_run(
        application,
        organization,
        token,
        session_id,
        steps=[{"name": "Collect the regional programmes", "estimate_minutes": 20}],
    )
    await closed_step(baton, organization, collect, utc(30, 10))
    await worked(baton, organization, session_id, collect, utc(30, 9, 40), 20)
    step = f"{application.url}/v1/runs/{run}/steps/{encode('stp', collect)}"
    async with http(token) as rest:
        reopened = await rest.post(
            f"{step}/transitions",
            json={"event": "reopen", "reason": "Two regions were missing"},
            headers={"Idempotency-Key": "reopen"},
        )
        assert reopened.status_code == 200, reopened.text
        await worked(baton, organization, session_id, collect, dt.datetime(2026, 11, 1, 10, tzinfo=dt.UTC), 30)
        closed = await rest.post(
            f"{step}/transitions",
            json={"event": "close", "glyph": "✓", "text": "Every region is listed."},
            headers={"Idempotency-Key": "close-again"},
        )
        assert closed.status_code == 200, closed.text
    await ended_run(baton, organization, run, dt.datetime(2026, 11, 2, 12, tzinfo=dt.UTC))
    async with baton.transaction("baton_app", organization.id) as connection:
        today: dt.datetime = await connection.fetchval("SELECT now()")

    october = await estimate_rows(application, organization, token, "2026-10")
    november = await estimate_rows(application, organization, token, "2026-11")
    current = await estimate_rows(application, organization, token, f"{today:%Y-%m}")

    assert [(row["ref"], row["actual_minutes"], row["ratio"]) for row in october] == [
        (f"step:{encode('stp', collect)}", 20.0, 1.0)
    ]
    assert [(row["ref"], row["actual_minutes"]) for row in november] == [(f"run:{run}", 50.0)]
    assert f"step:{encode('stp', collect)}" not in [row["ref"] for row in current]


async def test_a_step_closed_in_october_of_a_run_that_ends_in_november_is_octobers_row(
    baton: Any,
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
) -> None:
    """The run's first step closed on October 30 and its second on November 2, when the run ended: October's rows
    are the first step, November's the second step and the run."""
    token = await issue(organization)
    session_id = await start_session(token, organization, project_id=organization.project_id)
    run, (collect, compare) = await started_run(
        application,
        organization,
        token,
        session_id,
        steps=[
            {"name": "Collect the regional programmes", "estimate_minutes": 20},
            {"name": "Compare the regional programmes", "estimate_minutes": 40},
        ],
    )
    await closed_step(baton, organization, collect, utc(30, 10))
    await closed_step(baton, organization, compare, dt.datetime(2026, 11, 2, 11, tzinfo=dt.UTC))
    await ended_run(baton, organization, run, dt.datetime(2026, 11, 2, 12, tzinfo=dt.UTC))

    october = await estimate_rows(application, organization, token, "2026-10")
    november = await estimate_rows(application, organization, token, "2026-11")

    assert [row["ref"] for row in october] == [f"step:{encode('stp', collect)}"]
    assert [row["ref"] for row in november] == [f"step:{encode('stp', compare)}", f"run:{run}"]


async def test_a_kinds_block_counts_every_finished_run_of_the_project_past_the_first_five_hundred(
    baton: Any,
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
) -> None:
    """525 done research runs closed in October, the n-th estimated at n minutes: research's row is the 26th block,
    runs 501 to 520 (their estimates add up to 10,210 minutes), and October lists all 525 runs."""
    token = await issue(organization)
    session_id = await start_session(token, organization, project_id=organization.project_id)
    first, _ = await started_run(
        application,
        organization,
        token,
        session_id,
        kind_of_work="research",
        estimate_minutes=1,
        steps=[{"name": "Read the programme's rules"}],
    )
    await ended_run(baton, organization, first, utc(1, 0))
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO progress_runs (org_id, id, session_id, owner_member_id, goal_text_id, project_id, mode, "
            "kind_of_work, estimate_minutes, state, started_at, ended_at) "
            "SELECT r.org_id, gen_random_uuid(), r.session_id, r.owner_member_id, r.goal_text_id, r.project_id, "
            "r.mode, r.kind_of_work, n, 'done', r.started_at, r.ended_at + n * interval '1 minute' "
            "FROM progress_runs r, generate_series(2, 525) AS n WHERE r.org_id = $1 AND r.id = $2",
            organization.id,
            decode(first, "run"),
        )

    october = await estimate_rows(application, organization, token, "2026-10")

    assert len([row for row in october if row["ref"].startswith("run:")]) == 525
    assert [(row["ref"], row["estimate_minutes"]) for row in october if row["ref"].startswith("kind_of_work:")] == [
        ("kind_of_work:research", sum(range(501, 521)))
    ]


async def done_runs(baton: Any, organization: Organization, run: str, estimates: range, ended: dt.datetime) -> None:
    """Copies of the done ``run``, the n-th of ``estimates`` estimated at n minutes and ended n minutes after
    ``ended``."""
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO progress_runs (org_id, id, session_id, owner_member_id, goal_text_id, project_id, mode, "
            "kind_of_work, estimate_minutes, state, started_at, ended_at) "
            "SELECT r.org_id, gen_random_uuid(), r.session_id, r.owner_member_id, r.goal_text_id, r.project_id, "
            "r.mode, r.kind_of_work, n, 'done', r.started_at, $3::timestamptz + n * interval '1 minute' "
            "FROM progress_runs r, generate_series($4::int, $5::int) AS n WHERE r.org_id = $1 AND r.id = $2",
            organization.id,
            decode(run, "run"),
            ended,
            estimates.start,
            estimates.stop - 1,
        )


async def research_samples(
    baton: Any,
    application: Running,
    organization: Organization,
    token: str,
    session_id: uuid.UUID,
    ended: dt.datetime,
) -> str:
    """20 done research runs, the n-th estimated at n minutes and ended n minutes after ``ended``: a block of 20
    samples whose estimates add up to 210 minutes. The first run, the one the others copy, has a research step that
    never closed, so it is no sample."""
    first, _ = await started_run(
        application,
        organization,
        token,
        session_id,
        kind_of_work="research",
        estimate_minutes=1,
        steps=[{"name": "Read the programme's rules", "kind_of_work": "research"}],
    )
    await ended_run(baton, organization, first, ended + dt.timedelta(minutes=1))
    await done_runs(baton, organization, first, range(2, 21), ended)
    return first


def kind_rows(rows: list[Any]) -> list[tuple[str, int, float | None]]:
    return [
        (row["ref"], row["estimate_minutes"], row["actual_minutes"])
        for row in rows
        if row["ref"].startswith("kind_of_work:")
    ]


async def test_a_step_closed_in_october_of_a_run_ending_after_october_is_final_leaves_its_block_and_joins_november(
    baton: Any,
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
) -> None:
    """The comparison step closed on October 1 after 20 minutes and its run ended on November 20, after October was
    final: October's report reads the same as before the run ended, research's block still the 20 runs of October 2
    (210 minutes), and the step is a sample of November, after its 19 runs: November's second block is those runs and
    the step, with the step's 20 minutes up to its close and not the 30 worked on it after."""
    token = await issue(organization)
    session_id = await start_session(token, organization, project_id=organization.project_id)
    template = await research_samples(baton, application, organization, token, session_id, utc(2, 0))
    await done_runs(baton, organization, template, range(101, 120), dt.datetime(2026, 11, 2, tzinfo=dt.UTC))
    run, (compare,) = await started_run(
        application,
        organization,
        token,
        session_id,
        kind_of_work="research",
        steps=[{"name": "Compare the regional programmes", "kind_of_work": "research", "estimate_minutes": 1000}],
    )
    await closed_step(baton, organization, compare, utc(1, 10))
    await worked(baton, organization, session_id, compare, utc(1, 9, 40), 20)
    await worked(baton, organization, session_id, compare, utc(5, 10), 30)
    before = await estimate_rows(application, organization, token, "2026-10")

    await ended_run(baton, organization, run, dt.datetime(2026, 11, 20, 12, tzinfo=dt.UTC))

    october = await estimate_rows(application, organization, token, "2026-10")
    november = await estimate_rows(application, organization, token, "2026-11")
    assert kind_rows(before) == [("kind_of_work:research", 210, None)]
    assert october == before
    assert kind_rows(november) == [("kind_of_work:research", sum(range(101, 120)) + 1000, 20.0)]


async def test_a_step_closed_in_october_of_a_run_ending_after_october_is_final_gives_october_no_kind_row(
    baton: Any,
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
) -> None:
    """Research's only October work is the comparison step, closed on October 10, of a run that ended on November 20:
    the step is a sample of November, so October, final before the run ended, gains no research row then."""
    token = await issue(organization)
    session_id = await start_session(token, organization, project_id=organization.project_id)
    await research_samples(baton, application, organization, token, session_id, dt.datetime(2026, 9, 2, tzinfo=dt.UTC))
    run, (compare,) = await started_run(
        application,
        organization,
        token,
        session_id,
        kind_of_work="research",
        steps=[{"name": "Compare the regional programmes", "kind_of_work": "research", "estimate_minutes": 1000}],
    )
    await closed_step(baton, organization, compare, utc(10, 10))
    before = await estimate_rows(application, organization, token, "2026-10")

    await ended_run(baton, organization, run, dt.datetime(2026, 11, 20, 12, tzinfo=dt.UTC))

    october = await estimate_rows(application, organization, token, "2026-10")
    assert [row["ref"] for row in before] == [f"step:{encode('stp', compare)}"]
    assert october == before


async def at_work(
    baton: Any,
    organization: Organization,
    session_id: uuid.UUID,
    person: tuple[uuid.UUID, uuid.UUID],
    item: uuid.UUID,
    start: dt.datetime,
    minutes: int,
) -> None:
    """``person`` (member, agent) active ``minutes`` from ``start`` on ``item`` in the project, in their session."""
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO active_intervals (org_id, id, session_id, member_id, agent_id, project_id, item_id, "
            "period, last_event_at) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)",
            organization.id,
            uuid.uuid4(),
            session_id,
            *person,
            organization.project_id,
            item,
            Range(start, start + dt.timedelta(minutes=minutes), lower_inc=True, upper_inc=False),
            start + dt.timedelta(minutes=minutes - 5),
        )


async def test_xavis_minutes_are_never_a_shown_day_minus_a_shown_item_of_one_export_or_two_reports(
    baton: Any,
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
) -> None:
    """AB-102 on the running server: Ana, Ben and Cara work an hour each on the payouts task on November 2 and Xavi
    alone 47 minutes on the invoice task that afternoon; Yara and Zoe each work alone on another task on November 3.
    Lea's November export, and her time reports by day and by item, show the payouts task's 180 agent minutes and no
    number for November 2 (227 over 4 people), so neither one read nor two give Xavi's 47 minutes by difference."""
    token = await issue(organization)
    project = encode("prj", organization.project_id)
    titles = (
        "Reconcile the card payouts",
        "Chase the missing invoice",
        "Draft the refund notice",
        "List bank holidays",
    )
    async with http(token) as rest:
        created = [
            await rest.post(
                f"{application.url}/v1/items",
                json={"type": "task", "title": title, "project": project},
                headers={"Idempotency-Key": uuid.uuid4().hex},
            )
            for title in titles
        ]
    assert all(answer.status_code == 201 for answer in created), [answer.text for answer in created]
    tasks = [answer.json()["id"] for answer in created]
    async with baton.transaction("baton_app", organization.id) as connection:
        ids = {
            row["human_id"]: row["id"]
            for row in await connection.fetch("SELECT id, human_id FROM work_items WHERE org_id = $1", organization.id)
        }
    payouts, invoice, refund, holidays = (ids[task] for task in tasks)
    sessions: dict[str, tuple[uuid.UUID, tuple[uuid.UUID, uuid.UUID]]] = {
        "Ana": (
            await start_session(token, organization, project_id=organization.project_id),
            (organization.member_id, organization.agent_id),
        )
    }
    for name in ("Ben", "Cara", "Xavi", "Yara", "Zoe"):
        member = await add_member(baton, organization, name)
        own = await issue(organization, member=member)
        session = await start_session(own, organization, project_id=organization.project_id)
        sessions[name] = (session, (member.member_id, member.agent_id))
    november = dt.datetime(2026, 11, 2, tzinfo=dt.UTC)
    for name in ("Ana", "Ben", "Cara"):
        await at_work(baton, organization, *sessions[name], payouts, november + dt.timedelta(hours=9), 60)
    await at_work(baton, organization, *sessions["Xavi"], invoice, november + dt.timedelta(hours=14), 47)
    await at_work(baton, organization, *sessions["Yara"], refund, november + dt.timedelta(days=1, hours=9), 30)
    await at_work(baton, organization, *sessions["Zoe"], holidays, november + dt.timedelta(days=1, hours=10), 20)
    lea = await issue(organization, member=await add_member(baton, organization, "Lea"))

    async with http(lea) as rest:
        exported = await rest.get(
            f"{application.url}/v1/accounting/export", params={"scope": "project", "id": project, "month": "2026-11"}
        )
        reports = {
            group_by: await rest.get(
                f"{application.url}/v1/accounting/time",
                params={"scope": "project", "id": project, "group_by": group_by, "month": "2026-11"},
            )
            for group_by in ("day", "item")
        }

    assert all(answer.status_code == 200 for answer in (exported, *reports.values())), exported.text
    withheld = "fewer than 3 people"
    items = sorted([(tasks[0], 180.0, None), *((task, None, withheld) for task in tasks[1:])])
    expected = [
        ("day", "2026-11-02", None, withheld),
        ("day", "2026-11-03", None, withheld),
        *(("item", key, minutes, suppressed) for key, minutes, suppressed in items),
    ]
    rows = exported.json()["rows"]
    assert [(row["group"], row["key"], row["agent_minutes"], row["suppressed"]) for row in rows] == [
        ("total", "2026-11", None, withheld),
        *expected,
        ("agent_kind", "claude-code", None, withheld),
    ]
    read = [
        (group_by, group["key"], group.get("agent_minutes"), group.get("suppressed"))
        for group_by, answer in reports.items()
        for group in answer.json()["groups"]
    ]
    assert read == expected
    assert {(answer.json().get("agent_minutes"), answer.json().get("suppressed")) for answer in reports.values()} == {
        (None, withheld)
    }


async def team_of(baton: Any, organization: Organization, name: str, members: list[uuid.UUID]) -> str:
    """A team of ``members`` named ``name``."""
    team = uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO teams (org_id, id, name) VALUES ($1, $2, $3)", organization.id, team, name
        )
        for member in members:
            await connection.execute(
                "INSERT INTO team_members (org_id, team_id, member_id, role) VALUES ($1, $2, $3, 'member')",
                organization.id,
                team,
                member,
            )
    return encode("team", team)


async def beside_xavi_served(
    baton: Any,
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
    names: tuple[str, ...] = (),
    day: dt.datetime = dt.datetime(2026, 11, 2, tzinfo=dt.UTC),
    xavi_beside: bool = True,
) -> tuple[dict[str, uuid.UUID], str]:
    """Ana, Ben and Cara work an hour each on the payouts task from 09:00 on ``day`` (November 2, 2026, unless given)
    and Xavi 47 minutes on it at 14:00, unless ``xavi_beside`` is false; each of ``names`` works an hour on it at
    11:00. Answers each person's member id, and Lea's token."""
    token = await issue(organization)
    async with http(token) as rest:
        created = await rest.post(
            f"{application.url}/v1/items",
            json={
                "type": "task",
                "title": "Reconcile the card payouts",
                "project": encode("prj", organization.project_id),
            },
            headers={"Idempotency-Key": uuid.uuid4().hex},
        )
    assert created.status_code == 201, created.text
    async with baton.transaction("baton_app", organization.id) as connection:
        payouts = await connection.fetchval("SELECT id FROM work_items WHERE org_id = $1", organization.id)
    people = {"Ana": (organization.member_id, organization.agent_id)}
    sessions = {"Ana": await start_session(token, organization, project_id=organization.project_id)}
    for name in ("Ben", "Cara", "Xavi", *names):
        member = await add_member(baton, organization, name)
        people[name] = (member.member_id, member.agent_id)
        sessions[name] = await start_session(
            await issue(organization, member=member), organization, project_id=organization.project_id
        )
    for name, hour, minutes in (("Ana", 9, 60), ("Ben", 9, 60), ("Cara", 9, 60), ("Xavi", 14, 47)):
        if name == "Xavi" and not xavi_beside:
            continue
        await at_work(
            baton, organization, sessions[name], people[name], payouts, day + dt.timedelta(hours=hour), minutes
        )
    for name in names:
        await at_work(baton, organization, sessions[name], people[name], payouts, day + dt.timedelta(hours=11), 60)
    lea = await add_member(baton, organization, "Lea")
    return {name: member for name, (member, _) in people.items()} | {"Lea": lea.member_id}, await issue(
        organization, member=lea
    )


async def november(application: Running, token: str, scope: str, scope_id: str) -> list[dict[str, Any]]:
    """The total and every group of a November read of the scope, under each grouping, as the server answers them."""
    figures: list[dict[str, Any]] = []
    async with http(token) as rest:
        for group_by in ("day", "item", "project", "kind_of_work"):
            answer = await rest.get(
                f"{application.url}/v1/accounting/time",
                params={"scope": scope, "id": scope_id, "group_by": group_by, "month": "2026-11"},
            )
            assert answer.status_code == 200, answer.text
            figures += [answer.json(), *answer.json()["groups"]]
    return figures


def never_gives_47(*reads: list[dict[str, Any]]) -> bool:
    shown = [
        value
        for figures in reads
        for figure in figures
        for value in (figure.get("wall_minutes"), figure.get("agent_minutes"))
        if value is not None
    ]
    return all(round(abs(a - b), 2) != 47.0 for n, a in enumerate(shown) for b in shown[n + 1 :])


def withheld(figures: list[dict[str, Any]]) -> bool:
    return {(f.get("wall_minutes"), f.get("agent_minutes"), f.get("suppressed")) for f in figures} == {
        (None, None, "fewer than 3 people")
    }


async def test_a_team_read_beside_its_project_read_never_gives_xavis_minutes_on_postgresql(
    baton: Any,
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
) -> None:
    """AB-103 on the running server: Lea's team (Ana, Ben, Cara and Lea) holds part of November 2's cell on the
    payouts task, whose rest is Xavi's 47 minutes. The project read numbers the cell (227 agent minutes over 4 people)
    and the team read withholds it, so no number of one less a number of the other is his time."""
    people, lea = await beside_xavi_served(baton, application, organization, issue, start_session)
    team = await team_of(baton, organization, "Payouts", [people[name] for name in ("Ana", "Ben", "Cara", "Lea")])

    whole = await november(application, lea, "project", encode("prj", organization.project_id))
    narrowed = await november(application, lea, "team", team)

    assert (whole[0]["wall_minutes"], whole[0]["agent_minutes"], whole[0]["contributors"]) == (107.0, 227.0, 4)
    assert withheld(narrowed)
    assert never_gives_47(whole, narrowed)


async def test_team_a_less_team_b_never_gives_xavis_minutes_on_postgresql(
    baton: Any,
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
) -> None:
    """AB-103 with teams that share people, on the running server: O1, O2 and O3 work an hour each on the payouts task
    that day too. Team A (Ana, Ben, Cara and Xavi) and team B (Ana, Ben and Cara) each hold at least 3 people of a
    cell of 7 whose rest holds others' time: both are withheld, and no pair of A, B and the project gives Xavi's 47."""
    people, lea = await beside_xavi_served(
        baton, application, organization, issue, start_session, names=("O1", "O2", "O3")
    )
    team_a = await team_of(baton, organization, "Payouts A", [people[name] for name in ("Ana", "Ben", "Cara", "Xavi")])
    team_b = await team_of(baton, organization, "Payouts B", [people[name] for name in ("Ana", "Ben", "Cara")])

    whole = await november(application, lea, "project", encode("prj", organization.project_id))
    a, b = await november(application, lea, "team", team_a), await november(application, lea, "team", team_b)

    assert (whole[0]["agent_minutes"], whole[0]["contributors"]) == (407.0, 7)
    assert withheld(a)
    assert withheld(b)
    assert never_gives_47(whole, a, b)


async def on_step(
    baton: Any,
    organization: Organization,
    session_id: uuid.UUID,
    person: tuple[uuid.UUID, uuid.UUID],
    item: uuid.UUID,
    step: uuid.UUID,
    start: dt.datetime,
    minutes: int,
) -> None:
    """``person`` (member, agent) active ``minutes`` from ``start`` on ``step`` of ``item``, in their session."""
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO active_intervals (org_id, id, session_id, member_id, agent_id, project_id, item_id, step_id, "
            "period, last_event_at) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)",
            organization.id,
            uuid.uuid4(),
            session_id,
            *person,
            organization.project_id,
            item,
            step,
            Range(start, start + dt.timedelta(minutes=minutes), lower_inc=True, upper_inc=False),
            start + dt.timedelta(minutes=minutes - 5),
        )


async def test_a_step_row_beside_xavis_lone_afternoon_never_gives_his_minutes_on_postgresql(
    baton: Any,
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
) -> None:
    """AB-104 on the running server: a run's two review steps are on the payouts task. Ana, Ben and Cara work an hour
    each on the first from 09:00 on November 2 and it closes at 10:00; Xavi works 47 minutes alone on the second at
    14:00. The time report's group of the task is the whole cell, 107 wall minutes, and the first step's row, part of
    it beside Xavi's time, is withheld, so no numbered row less a shown group is his 47 minutes."""
    token = await issue(organization)
    project = encode("prj", organization.project_id)
    async with http(token) as rest:
        created = await rest.post(
            f"{application.url}/v1/items",
            json={"type": "task", "title": "Reconcile the card payouts", "project": project},
            headers={"Idempotency-Key": uuid.uuid4().hex},
        )
    assert created.status_code == 201, created.text
    async with baton.transaction("baton_app", organization.id) as connection:
        payouts = await connection.fetchval("SELECT id FROM work_items WHERE org_id = $1", organization.id)
    sessions = {"Ana": await start_session(token, organization, project_id=organization.project_id)}
    people = {"Ana": (organization.member_id, organization.agent_id)}
    for name in ("Ben", "Cara", "Xavi"):
        member = await add_member(baton, organization, name)
        people[name] = (member.member_id, member.agent_id)
        sessions[name] = await start_session(
            await issue(organization, member=member), organization, project_id=organization.project_id
        )
    _, (first, second) = await started_run(
        application,
        organization,
        token,
        sessions["Ana"],
        kind_of_work="review",
        steps=[
            {"name": "Match the payouts to the bank lines", "kind_of_work": "review", "estimate_minutes": 60},
            {"name": "Chase the missing invoice", "kind_of_work": "review"},
        ],
    )
    day = dt.datetime(2026, 11, 2, tzinfo=dt.UTC)
    await closed_step(baton, organization, first, day + dt.timedelta(hours=10))
    for name in ("Ana", "Ben", "Cara"):
        await on_step(
            baton, organization, sessions[name], people[name], payouts, first, day + dt.timedelta(hours=9), 60
        )
    await on_step(
        baton, organization, sessions["Xavi"], people["Xavi"], payouts, second, day + dt.timedelta(hours=14), 47
    )
    lea = await issue(organization, member=await add_member(baton, organization, "Lea"))

    rows = await estimate_rows(application, organization, lea, "2026-11")
    report = await november(application, lea, "project", project)

    step = f"step:{encode('stp', first)}"
    assert [(row["actual_minutes"], row.get("ratio"), row["suppressed"]) for row in rows if row["ref"] == step] == [
        (None, None, "fewer than 3 people")
    ]
    assert [group["wall_minutes"] for group in report if group.get("key") == created.json()["id"]] == [107.0]
    numbered = [
        row["actual_minutes"] for row in rows if row["actual_minutes"] is not None and row["suppressed"] is None
    ]
    shown = [group["wall_minutes"] for group in report if group.get("wall_minutes") is not None]
    assert all(round(abs(a - b), 2) != 47.0 for a in numbered for b in shown)


def months_back(moment: dt.datetime, months: int) -> dt.date:
    """The first day of the month ``months`` before ``moment``'s, in UTC."""
    year, month = divmod(moment.year * 12 + moment.month - 1 - months, 12)
    return dt.date(year, month + 1, 1)


async def test_a_month_retention_is_removing_answers_422_and_a_held_one_answers_on_postgresql(
    baton: Any,
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
) -> None:
    """Retention removes a month's intervals one ended session at a time once the organization's cutoff, the
    database's now() less retention_months, passes the month's start, so Lea's read of such a month would show 227
    agent minutes over 4 people one day and 180 over 3 the next, once Xavi's session goes. With 3 months kept, the
    month 4 months back answers 422 at /month, "past retention", while last month still answers; under a legal hold,
    which stops removal, the old month answers its 227 minutes."""
    async with baton.transaction("baton_app", organization.id) as connection:
        now: dt.datetime = await connection.fetchval("SELECT now()")
    old, last = months_back(now, 4), months_back(now, 1)
    second = dt.datetime.combine(old.replace(day=2), dt.time(0), tzinfo=dt.UTC)
    _, lea = await beside_xavi_served(baton, application, organization, issue, start_session, day=second)
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute("UPDATE organizations SET retention_months = 3 WHERE id = $1", organization.id)
    project = encode("prj", organization.project_id)

    async def read(month: dt.date) -> Any:
        async with http(lea) as rest:
            return await rest.get(
                f"{application.url}/v1/accounting/time",
                params={"scope": "project", "id": project, "month": f"{month:%Y-%m}"},
            )

    refused, answered = await read(old), await read(last)
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute("UPDATE organizations SET legal_hold = true WHERE id = $1", organization.id)
    held = await read(old)

    assert refused.status_code == 422, refused.text
    assert [(error["pointer"], error["message"]) for error in refused.json()["errors"]] == [
        ("/month", "past retention")
    ]
    assert (answered.status_code, answered.json()["month"]) == (200, f"{last:%Y-%m}")
    assert held.status_code == 200, held.text
    assert (held.json()["month"], held.json()["agent_minutes"], held.json()["contributors"]) == (
        f"{old:%Y-%m}",
        227.0,
        4,
    )


async def month_answer(application: Running, token: str, project: uuid.UUID, month: dt.date) -> Any:
    """The reader's time report of the project for ``month``, as the server answers it."""
    async with http(token) as rest:
        return await rest.get(
            f"{application.url}/v1/accounting/time",
            params={"scope": "project", "id": encode("prj", project), "month": f"{month:%Y-%m}"},
        )


def past_retention(answer: Any) -> bool:
    return answer.status_code == 422 and [(e["pointer"], e["message"]) for e in answer.json()["errors"]] == [
        ("/month", "past retention")
    ]


async def test_a_month_retention_began_removing_stays_refused_under_a_longer_retention_or_a_hold_on_postgresql(
    baton: Any,
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
) -> None:
    """The retention of ended sessions records the cutoff it applies as the organization's floor. Once it ran with 3
    months kept, it may have removed some of the sessions of the month 4 months back, so Lea's read of that month
    answers 422 at /month even after the organization keeps 120 months, and under a legal hold: neither brings back
    what was removed, so answering again would differ from a read before the cut by one person's time."""
    async with baton.transaction("baton_app", organization.id) as connection:
        now: dt.datetime = await connection.fetchval("SELECT now()")
    old = months_back(now, 4)
    second = dt.datetime.combine(old.replace(day=2), dt.time(0), tzinfo=dt.UTC)
    _, lea = await beside_xavi_served(baton, application, organization, issue, start_session, day=second)
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute("UPDATE organizations SET retention_months = 3 WHERE id = $1", organization.id)
        await connection.fetch("SELECT * FROM baton.baton_sessions_apply_retention($1, 100)", organization.id)
        await connection.execute("UPDATE organizations SET retention_months = 120 WHERE id = $1", organization.id)
    longer = await month_answer(application, lea, organization.project_id, old)
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute("UPDATE organizations SET legal_hold = true WHERE id = $1", organization.id)
    held = await month_answer(application, lea, organization.project_id, old)

    assert past_retention(longer), longer.text
    assert past_retention(held), held.text


async def spent_on(application: Running, token: str, item: str) -> Any:
    """The item's spent minutes as the reader's item read answers them."""
    async with http(token) as rest:
        read = await rest.get(f"{application.url}/v1/items/{item}")
    assert read.status_code == 200, read.text
    return read.json()["spent_minutes"]


async def sessions_of(
    baton: Any, organization: Organization
) -> tuple[uuid.UUID, dict[uuid.UUID, tuple[uuid.UUID, uuid.UUID]]]:
    """The payouts task's id, and each member's session and agent."""
    async with baton.transaction("baton_app", organization.id) as connection:
        payouts = await connection.fetchval("SELECT id FROM work_items WHERE org_id = $1", organization.id)
        rows = await connection.fetch("SELECT id, member_id, agent_id FROM sessions WHERE org_id = $1", organization.id)
    return payouts, {row["member_id"]: (row["id"], row["agent_id"]) for row in rows}


async def test_an_items_spent_time_never_moves_by_a_lone_persons_day_on_postgresql(
    baton: Any,
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
) -> None:
    """ADR 0058 on the running server: Ana, Ben and Cara work an hour at once on the payouts task 20 days ago, a cell
    of 3 people, and Lea reads 60 minutes. Then Xavi's 47 minutes alone on the task the next day land, a cell of one
    other person that the time report withholds, and she reads 60 again: two reads never differ by his minutes. A
    running total numbered once 3 people had worked the item read 60, then 107."""
    async with baton.transaction("baton_app", organization.id) as connection:
        now: dt.datetime = await connection.fetchval("SELECT now()")
    day = dt.datetime.combine((now - dt.timedelta(days=20)).date(), dt.time(0), tzinfo=dt.UTC)
    people, lea = await beside_xavi_served(
        baton, application, organization, issue, start_session, day=day, xavi_beside=False
    )
    payouts, sessions = await sessions_of(baton, organization)
    async with baton.transaction("baton_app", organization.id) as connection:
        human = await connection.fetchval("SELECT human_id FROM work_items WHERE id = $1", payouts)
    before = await spent_on(application, lea, human)
    session, agent = sessions[people["Xavi"]]
    await at_work(
        baton, organization, session, (people["Xavi"], agent), payouts, day + dt.timedelta(days=1, hours=14), 47
    )
    after = await spent_on(application, lea, human)

    assert (before, after) == (60, 60)


async def test_an_items_spent_time_counts_from_the_first_month_retention_has_not_begun_removing_on_postgresql(
    baton: Any,
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
) -> None:
    """An item's spent time sums its time over every month, so while retention removes an old month's sessions one at
    a time it would drop by one person's minutes between two reads. It counts from the first month the accounting
    reads answer: Ana, Ben, Cara and Xavi worked the payouts task 4 months back (107 wall minutes), Xavi 47 minutes
    alone on it the next day, and Ana, Ben and Cara an hour each last month (60), so Lea reads 167 minutes, never
    Xavi's lone day, and 60 once the retention of ended sessions ran with 3 months kept: the value drops by the old
    month's whole cell (ADR 0058)."""
    async with baton.transaction("baton_app", organization.id) as connection:
        now: dt.datetime = await connection.fetchval("SELECT now()")
    old, last = months_back(now, 4), months_back(now, 1)
    second = dt.datetime.combine(old.replace(day=2), dt.time(0), tzinfo=dt.UTC)
    people, lea = await beside_xavi_served(baton, application, organization, issue, start_session, day=second)
    async with baton.transaction("baton_app", organization.id) as connection:
        payouts, human = await connection.fetchrow(
            "SELECT id, human_id FROM work_items WHERE org_id = $1", organization.id
        )
        sessions = {
            row["member_id"]: (row["id"], row["agent_id"])
            for row in await connection.fetch(
                "SELECT id, member_id, agent_id FROM sessions WHERE org_id = $1", organization.id
            )
        }
    for name in ("Ana", "Ben", "Cara"):
        session, agent = sessions[people[name]]
        start = dt.datetime.combine(last.replace(day=2), dt.time(9), tzinfo=dt.UTC)
        await at_work(baton, organization, session, (people[name], agent), payouts, start, 60)
    session, agent = sessions[people["Xavi"]]
    await at_work(
        baton, organization, session, (people["Xavi"], agent), payouts, second + dt.timedelta(days=1, hours=14), 47
    )
    before = await spent_on(application, lea, human)
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute("UPDATE organizations SET retention_months = 3 WHERE id = $1", organization.id)
        await connection.fetch("SELECT * FROM baton.baton_sessions_apply_retention($1, 100)", organization.id)
    after = await spent_on(application, lea, human)

    assert (before, after) == (167, 60)


async def test_a_kinds_block_reaching_before_the_first_retained_month_never_reads_less_after_retention_on_postgresql(
    baton: Any,
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
) -> None:
    """Research's first block of 20 samples holds 19 runs ended 4 months back, the first with 30 minutes of the
    reader's work, and the comparison run ended 2 months back with 20; each run started the day before it ended. The
    month 2 months back is final and reads research's row at 50 minutes. Once the retention of ended sessions runs with
    3 months kept and the cleanup removes the intervals that ended before its cutoff, the block's older time is gone:
    a second read of that month gives 50 minutes again or withholds the row, "past retention", with no share of the
    reader's, and never the 20 minutes that remain. The comparison run started inside the month and keeps its 20
    minutes in both reads."""
    async with baton.transaction("baton_app", organization.id) as connection:
        now: dt.datetime = await connection.fetchval("SELECT now()")
    old, final = months_back(now, 4), months_back(now, 2)
    ended_old = dt.datetime.combine(old.replace(day=2), dt.time(12), tzinfo=dt.UTC)
    ended_final = dt.datetime.combine(final.replace(day=2), dt.time(12), tzinfo=dt.UTC)
    token = await issue(organization)
    session_id = await start_session(token, organization, project_id=organization.project_id)
    first, (rules,) = await started_run(
        application,
        organization,
        token,
        session_id,
        kind_of_work="research",
        estimate_minutes=1,
        steps=[{"name": "Read the programme's rules", "kind_of_work": "research"}],
    )
    await ended_run(baton, organization, first, ended_old)
    comparison, (compare,) = await started_run(
        application,
        organization,
        token,
        session_id,
        kind_of_work="research",
        estimate_minutes=20,
        steps=[{"name": "Compare the regional programmes", "kind_of_work": "research"}],
    )
    await done_runs(baton, organization, first, range(2, 20), ended_old)
    await ended_run(baton, organization, comparison, ended_final)
    await worked(baton, organization, session_id, rules, ended_old - dt.timedelta(hours=2), 30)
    await worked(baton, organization, session_id, compare, ended_final - dt.timedelta(hours=2), 20)
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE progress_runs SET started_at = ended_at - interval '1 day' WHERE org_id = $1", organization.id
        )

    def shown(rows: list[Any]) -> list[tuple[str, int, float | None, str | None]]:
        return [
            (row["ref"], row["estimate_minutes"], row["actual_minutes"], row["suppressed"])
            for row in rows
            if row["ref"] in ("kind_of_work:research", f"run:{comparison}")
        ]

    before = shown(await estimate_rows(application, organization, token, f"{final:%Y-%m}"))
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute("UPDATE organizations SET retention_months = 3 WHERE id = $1", organization.id)
        await connection.fetch("SELECT * FROM baton.baton_sessions_apply_retention($1, 100)", organization.id)
    async with baton.transaction("baton_app", organization.id, journaled=False) as connection:
        await connection.execute(
            "DELETE FROM active_intervals WHERE org_id = $1 AND last_event_at < now() - make_interval(months => 3)",
            organization.id,
        )
    after = shown(await estimate_rows(application, organization, token, f"{final:%Y-%m}"))

    assert before == [(f"run:{comparison}", 20, 20.0, None), ("kind_of_work:research", 210, 50.0, None)]
    assert after == [(f"run:{comparison}", 20, 20.0, None), ("kind_of_work:research", 210, None, "past retention")]
