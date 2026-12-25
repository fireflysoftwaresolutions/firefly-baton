"""Active intervals as the hook endpoint records them, on the running server and PostgreSQL 17 (R36.1, ADR 0058).

A session's hook event counts to the work the session runs at the event's server time: its running activity, that
activity's item and its step, the step only from its run's start; a change of item or step starts the next interval.
So an item's spent time and a step's estimates row read the time the hooks reported. The other served accounting tests
insert their intervals with an item and a step already set; these record them only through hook events, sent as a
host's CLI sends them.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from baton_protocol.ids import decode, encode
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp import conftest as served
from packages.server.tests.mcp.conftest import Running
from packages.server.tests.mcp.support import http

pytestmark = pytest.mark.asyncio(loop_scope="module")

port, application, organization = served.port, served.application, served.organization
issue, start_session = served.issue, served.start_session

PROMPT = (
    Path(__file__).resolve().parents[3]
    / "cli"
    / "tests"
    / "fixtures"
    / "hosts"
    / "claude-code-2.1.353"
    / "UserPromptSubmit.event.json"
)
START = PROMPT.with_name("SessionStart.event.json")
Context = tuple[uuid.UUID | None, uuid.UUID | None, uuid.UUID | None, uuid.UUID | None]
"""An interval's project, item, activity and step."""


@dataclass
class Desk:
    """Ana's session on the running server, worked through its REST endpoints with her device token."""

    application: Running
    database: Any
    organization: Organization
    token: str
    session_id: uuid.UUID
    sent: int = field(default=0)

    async def post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        async with http(self.token) as rest:
            answer = await rest.post(
                f"{self.application.url}{path}", json=body, headers={"Idempotency-Key": uuid.uuid4().hex}
            )
        assert answer.status_code in (200, 201), answer.text
        return answer.json()

    async def prompt(self) -> None:
        """One recorded Claude Code prompt of the session, as its CLI sends it to the hook endpoint."""
        self.sent += 1
        event = json.loads(PROMPT.read_text(encoding="utf-8"))
        event["repo"]["remote"] = f"github.com/{self.organization.slug}/repo"
        event["client"].update(seq=self.sent, idempotency_key=f"{self.session_id}:{self.sent}")
        await self.post(f"/v1/sessions/{encode('ses', self.session_id)}/events", event)

    async def item(self, title: str) -> tuple[str, uuid.UUID]:
        """A new task of the project: its human id and its id."""
        human = (
            await self.post(
                "/v1/items", {"type": "task", "title": title, "project": encode("prj", self.organization.project_id)}
            )
        )["id"]
        return human, uuid.UUID(str(await self.fetch("SELECT id FROM work_items WHERE human_id = $1", human)))

    async def run(self, *steps: str) -> tuple[uuid.UUID, list[uuid.UUID]]:
        """A research run of the session with ``steps``: its id and its steps' ids, in order."""
        run = await self.post(
            "/v1/runs",
            {
                "goal": "Desk research on heat pump subsidies",
                "project": encode("prj", self.organization.project_id),
                "session": encode("ses", self.session_id),
                "steps": [{"name": name, "estimate_minutes": 30} for name in steps],
            },
        )
        run_id = decode(run["id"], "run")
        async with self.application_database() as connection:
            rows = await connection.fetch(
                "SELECT id FROM run_steps WHERE org_id = $1 AND run_id = $2 ORDER BY number",
                self.organization.id,
                run_id,
            )
        return run_id, [row["id"] for row in rows]

    async def start(self, item: str, step: uuid.UUID | None) -> uuid.UUID:
        """The session's new activity on ``item``, on ``step`` when given."""
        body: dict[str, Any] = {
            "item": item,
            "title": "Compare the regional programmes",
            "session": encode("ses", self.session_id),
        }
        if step is not None:
            body["step"] = encode("stp", step)
        return decode((await self.post("/v1/activities", body))["id"], "act")

    async def end(self, activity: uuid.UUID) -> None:
        await self.post(f"/v1/activities/{encode('act', activity)}/transitions", {"event": "succeed"})

    async def intervals(self) -> list[Context]:
        """The session's intervals, oldest first."""
        async with self.application_database() as connection:
            rows = await connection.fetch(
                "SELECT project_id, item_id, activity_id, step_id FROM active_intervals "
                "WHERE org_id = $1 AND session_id = $2 ORDER BY lower(period)",
                self.organization.id,
                self.session_id,
            )
        return [(row["project_id"], row["item_id"], row["activity_id"], row["step_id"]) for row in rows]

    async def fetch(self, query: str, *arguments: Any) -> Any:
        async with self.application_database() as connection:
            return await connection.fetchval(query, *arguments)

    def application_database(self) -> Any:
        return self.database.transaction("baton_app", self.organization.id)


@pytest.fixture
def desk_of(baton: Any, application: Running, issue: Callable[..., Any], start_session: Callable[..., Any]) -> Any:
    async def desk(organization: Organization) -> Desk:
        token = await issue(organization)
        session_id = await start_session(token, organization, project_id=organization.project_id)
        return Desk(application, baton, organization, token, session_id)

    return desk


async def test_a_hooks_session_start_opens_its_sessions_interval_at_the_start_on_postgresql(
    baton: Any, application: Running, organization: Organization, issue: Callable[..., Any]
) -> None:
    """R36.1: a host's start is an event of its session like any other. Ana's Claude Code session starts through her
    CLI's hook, which sends its recorded ``session.start`` to ``POST /v1/sessions``; before she sends any prompt, her
    project's interval runs from the start to 5 minutes after it."""
    token = await issue(organization)
    event = json.loads(START.read_text(encoding="utf-8"))
    event["repo"]["remote"] = f"github.com/{organization.slug}/repo"
    async with http(token) as rest:
        answer = await rest.post(
            f"{application.url}/v1/sessions", json=event, headers={"Idempotency-Key": uuid.uuid4().hex}
        )
    assert answer.status_code == 201, answer.text
    session_id = decode(answer.json()["session"]["id"], "ses")
    async with baton.transaction("baton_app", organization.id) as connection:
        started = await connection.fetchval(
            "SELECT started_at FROM sessions WHERE org_id = $1 AND id = $2", organization.id, session_id
        )
        rows = await connection.fetch(
            "SELECT lower(period) AS start, upper(period) AS end, last_event_at, project_id, item_id, activity_id, "
            "step_id FROM active_intervals WHERE org_id = $1 AND session_id = $2 ORDER BY lower(period)",
            organization.id,
            session_id,
        )

    assert [tuple(row.values()) for row in rows] == [
        (started, started + dt.timedelta(minutes=5), started, organization.project_id, None, None, None)
    ]


async def test_a_sessions_prompt_carries_the_item_activity_and_step_it_runs_on_postgresql(
    organization: Organization, desk_of: Callable[..., Any]
) -> None:
    """R36.1: Ana's prompt before she takes up any work counts to the project alone; once her session runs an activity
    on the first step of its research run, her next prompt's interval carries that activity, its item and its step."""
    desk: Desk = await desk_of(organization)
    human, item = await desk.item("Map the heat pump subsidies")
    _, (step, _) = await desk.run("Compare the regional programmes", "Write the summary")
    await desk.prompt()
    activity = await desk.start(human, step)

    await desk.prompt()

    project = organization.project_id
    assert await desk.intervals() == [(project, None, None, None), (project, item, activity, step)]


async def test_a_change_of_step_or_of_item_starts_a_new_interval_on_postgresql(
    organization: Organization, desk_of: Callable[..., Any]
) -> None:
    """No interval spans two steps or two items, so each cell of the time report holds only its own time: Ana works the
    run's first step, then its second, then another task with no step, one prompt each, all within an interval's
    5-minute tail. Each prompt starts the next interval, which begins where the previous one ends."""
    desk: Desk = await desk_of(organization)
    subsidies, subsidies_id = await desk.item("Map the heat pump subsidies")
    letters, letters_id = await desk.item("Answer the tenants' letters")
    _, (compare, summary) = await desk.run("Compare the regional programmes", "Write the summary")
    worked: list[Context] = []
    for item, item_id, step in (
        (subsidies, subsidies_id, compare),
        (subsidies, subsidies_id, summary),
        (letters, letters_id, None),
    ):
        activity = await desk.start(item, step)
        await desk.prompt()
        await desk.end(activity)
        worked.append((organization.project_id, item_id, activity, step))
    async with desk.application_database() as connection:
        bounds = await connection.fetch(
            "SELECT lower(period) AS start, upper(period) AS end FROM active_intervals "
            "WHERE org_id = $1 AND session_id = $2 ORDER BY lower(period)",
            organization.id,
            desk.session_id,
        )

    assert await desk.intervals() == worked
    assert [row["end"] for row in bounds[:-1]] == [row["start"] for row in bounds[1:]]


async def test_an_items_spent_time_and_its_steps_estimates_row_read_the_hooks_time_on_postgresql(
    baton: Any, application: Running, organization: Organization, desk_of: Callable[..., Any]
) -> None:
    """ADR 0058 points 6 and 7 over time the hooks recorded: Ana's prompt inside her activity on the research step
    gives the step and its item the interval's 5 minutes. Her run, activity and interval are moved 10 minutes back
    together, so the 5 minutes have passed when she reads; then the step closes. The task's spent time reads 5
    minutes, and the step's row of the running month reads her own 5 minutes beside "the month is not final"."""
    desk: Desk = await desk_of(organization)
    human, _ = await desk.item("Map the heat pump subsidies")
    run, (step,) = await desk.run("Compare the regional programmes")
    await desk.start(human, step)
    await desk.prompt()
    back = dt.timedelta(minutes=10)
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE active_intervals SET last_event_at = last_event_at - $3::interval, "
            "period = tstzrange(lower(period) - $3::interval, upper(period) - $3::interval, '[)') "
            "WHERE org_id = $1 AND session_id = $2",
            organization.id,
            desk.session_id,
            back,
        )
        await connection.execute(
            "UPDATE activities SET started_at = started_at - $3::interval WHERE org_id = $1 AND session_id = $2",
            organization.id,
            desk.session_id,
            back,
        )
        await connection.execute(
            "UPDATE progress_runs SET started_at = started_at - $3::interval WHERE org_id = $1 AND id = $2",
            organization.id,
            run,
            back,
        )
        now: dt.datetime = await connection.fetchval("SELECT now()")
        await connection.execute(
            "UPDATE run_steps SET state = 'done', evidence = $3, started_at = $4, closed_at = $5 "
            "WHERE org_id = $1 AND id = $2",
            organization.id,
            step,
            json.dumps({"glyph": "✓", "text_id": None, "result_ids": []}),
            now - back,
            now,
        )

    async with http(desk.token) as rest:
        item = await rest.get(f"{application.url}/v1/items/{human}")
        estimates = await rest.get(
            f"{application.url}/v1/accounting/estimates",
            params={"project": encode("prj", organization.project_id), "month": f"{now:%Y-%m}"},
        )
    assert item.status_code == 200, item.text
    assert estimates.status_code == 200, estimates.text
    row = next(row for row in estimates.json()["rows"] if row["ref"] == f"step:{encode('stp', step)}")

    assert (item.json()["spent_minutes"], row["actual_minutes"], row["suppressed"]) == (
        5,
        5.0,
        "the month is not final",
    )


async def test_a_prompt_before_its_steps_run_started_carries_no_step_on_postgresql(
    baton: Any, organization: Organization, desk_of: Callable[..., Any]
) -> None:
    """No interval carries a step before its run's start, which the estimates rows' past retention rule rests on. Ana's
    run here is dated an hour after her prompt, as a run would be whose unit the database dated after a hook event's
    unit it raced: the prompt counts to her activity and its item, never to the step."""
    desk: Desk = await desk_of(organization)
    human, item = await desk.item("Map the heat pump subsidies")
    run, (step,) = await desk.run("Compare the regional programmes")
    activity = await desk.start(human, step)
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE progress_runs SET started_at = now() + interval '1 hour' WHERE org_id = $1 AND id = $2",
            organization.id,
            run,
        )

    await desk.prompt()

    assert await desk.intervals() == [(organization.project_id, item, activity, None)]
