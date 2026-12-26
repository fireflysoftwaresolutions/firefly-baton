"""Active intervals of the session activity that does not come through the live hook endpoint, on the running server
and PostgreSQL 17 (R36.1): a chat's MCP tool calls and its resume, a REST call with a session token, and the hook
events an outage buffered, once replayed.

Each counts to the work its session runs at the event's time, as a live hook event does: the running activity, its
item and its step, the step only from its run's start; a change of item or step starts the next interval. A call
counts at its server time. A replayed event counts at the time its device buffered it, never later than the replay's
arrival, and not at all once it is older than the replay bound, so a final month never changes.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import decode, encode
from baton_server.identity.domain.tokens import TokenKind
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_execution_repositories import blocked_on_a_lock
from packages.server.tests.integration.test_hook_intervals_served import PROMPT, START, Context, Desk, desk_of
from packages.server.tests.integration.test_session_call_throttle_served import Clock, beats
from packages.server.tests.mcp import conftest as served
from packages.server.tests.mcp.conftest import Running, add_member
from packages.server.tests.mcp.support import connected, http, text_of
from packages.server.tests.mcp.test_live_board_snapshot import VERSION, connector_of

pytestmark = pytest.mark.asyncio(loop_scope="module")

port, application, organization = served.port, served.application, served.organization
issue, start_session = served.issue, served.start_session
__all__ = ["beats", "desk_of"]

INSTALL = "5c" * 32
"""The SHA-256 hex of Ana's laptop's installation id, as its CLI names the device in a replay."""

Stretch = tuple[dt.datetime, dt.datetime, dt.datetime, Context]
"""An interval's start, end and last event, and its project, item, activity and step."""


async def stretches(database: Any, org: Organization, session_id: uuid.UUID) -> list[Stretch]:
    """The session's intervals with their bounds, oldest first."""
    async with database.transaction("baton_app", org.id) as connection:
        rows = await connection.fetch(
            "SELECT lower(period) AS start, upper(period) AS end, last_event_at, project_id, item_id, activity_id, "
            "step_id FROM active_intervals WHERE org_id = $1 AND session_id = $2 ORDER BY lower(period)",
            org.id,
            session_id,
        )
    return [
        (
            row["start"],
            row["end"],
            row["last_event_at"],
            (row["project_id"], row["item_id"], row["activity_id"], row["step_id"]),
        )
        for row in rows
    ]


async def tool(client: Any, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    answer = await client.call_tool(name, arguments)
    assert not answer.is_error, text_of(answer)
    return dict(answer.structured_content or {})


async def test_a_chats_tool_calls_inside_its_activity_count_to_the_activity_its_item_and_step_on_postgresql(
    baton: Any,
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
    beats: Clock,
) -> None:
    """Tom planned his desk research on heat pump subsidies from his laptop, and works its first step in a Claude
    chat, which reports its activity only through its tool calls. His calls before the chat takes up the step count to
    the project; once its activity runs on the step, his status reads 15 seconds later count to that activity, its
    task and its step, in one interval that ends 5 minutes after the session's last beat. The reads after the first
    come within 15 seconds of it, so they do not beat again."""
    tom = await add_member(baton, organization, "Tom")
    laptop = await issue(organization, member=tom)
    planned = await start_session(laptop, organization, project_id=organization.project_id)
    chat = await issue(organization, kind=TokenKind.CONNECTOR, member=await connector_of(baton, organization, tom))
    project = encode("prj", organization.project_id)
    research = {"goal": "Desk research on heat pump subsidies", "project": project, "steps": [{"name": "Compare"}]}
    async with http(laptop) as rest:
        started = await rest.post(
            f"{application.url}/v1/runs",
            json={**research, "session": encode("ses", planned)},
            headers={"Idempotency-Key": uuid.uuid4().hex},
        )
    assert started.status_code == 201, started.text
    async with baton.transaction("baton_app", organization.id) as connection:
        step = await connection.fetchval(
            "SELECT id FROM run_steps WHERE org_id = $1 AND run_id = $2",
            organization.id,
            decode(started.json()["id"], "run"),
        )
    async with connected(application.url, chat, VERSION) as client:
        session = (await tool(client, "baton_session", {"project": project}))["session"]["id"]
        human = (
            await tool(client, "baton_task_add", {"type": "task", "title": "Map the subsidies", "project": project})
        )["id"]
        activity = await tool(
            client,
            "baton_activity_start",
            {"session": session, "item": human, "title": "Compare the programmes", "step": encode("stp", step)},
        )
        beats.now += 15
        for _ in range(3):
            await tool(client, "baton_status", {"session": session, "project": project})
    session_id = decode(session, "ses")
    async with baton.transaction("baton_app", organization.id) as connection:
        item = await connection.fetchval("SELECT id FROM work_items WHERE human_id = $1", human)
        last_call = await connection.fetchval(
            "SELECT last_heartbeat_at FROM sessions WHERE org_id = $1 AND id = $2", organization.id, session_id
        )

    found = await stretches(baton, organization, session_id)

    assert [context for _, _, _, context in found] == [
        (organization.project_id, None, None, None),
        (organization.project_id, item, decode(activity["id"], "act"), step),
    ]
    assert found[-1][1:3] == (last_call + dt.timedelta(minutes=5), last_call)


async def test_a_chats_start_and_its_resume_count_to_its_project_on_postgresql(
    baton: Any, application: Running, organization: Organization, issue: Callable[..., Any]
) -> None:
    """Tom's chat opens its session, and later resumes it by its handle: both are tool calls of the session and
    count, so its project's interval runs from the start to 5 minutes after the resume."""
    tom = await add_member(baton, organization, "Tom")
    chat = await issue(organization, kind=TokenKind.CONNECTOR, member=await connector_of(baton, organization, tom))
    project = encode("prj", organization.project_id)
    async with connected(application.url, chat, VERSION) as client:
        session = (await tool(client, "baton_session", {"project": project}))["session"]["id"]
        await tool(client, "baton_session", {"resume": session})
    session_id = decode(session, "ses")
    async with baton.transaction("baton_app", organization.id) as connection:
        row = await connection.fetchrow(
            "SELECT started_at, last_heartbeat_at FROM sessions WHERE org_id = $1 AND id = $2",
            organization.id,
            session_id,
        )
    started, resumed = row["started_at"], row["last_heartbeat_at"]
    assert started < resumed

    assert await stretches(baton, organization, session_id) == [
        (started, resumed + dt.timedelta(minutes=5), resumed, (organization.project_id, None, None, None))
    ]


async def test_a_call_with_a_session_token_counts_to_the_activity_it_runs_on_postgresql(
    baton: Any, organization: Organization, desk_of: Callable[..., Any], issue: Callable[..., Any]
) -> None:
    """Ana's CLI reads her task with her session's token while her session runs an activity on the research step: the
    call is the session's heartbeat, and counts to that activity, its task and its step."""
    desk: Desk = await desk_of(organization)
    human, item = await desk.item("Map the heat pump subsidies")
    _, (step,) = await desk.run("Compare the regional programmes")
    activity = await desk.start(human, step)
    token = await issue(organization, kind=TokenKind.SESSION, session_id=desk.session_id)

    async with http(token) as rest:
        read = await rest.get(f"{desk.application.url}/v1/items/{human}")
    assert read.status_code == 200, read.text

    assert await desk.intervals() == [(organization.project_id, item, activity, step)]


def buffered(seq: int, at: dt.datetime) -> dict[str, Any]:
    """A recorded Claude Code prompt as Ana's CLI buffered it at ``at`` during an outage."""
    event = json.loads(PROMPT.read_text(encoding="utf-8"))
    event["client"].update(
        seq=seq, idempotency_key=f"buffered:{seq}", time=at.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    )
    return event


async def test_replayed_hook_events_count_at_their_buffered_times_within_the_replay_bound_on_postgresql(
    baton: Any, organization: Organization, desk_of: Callable[..., Any]
) -> None:
    """Ana's laptop lost baton for days while her session worked; its CLI buffered four prompts and replays them once
    the server answers. The one buffered 8 days ago is past the replay bound and counts nothing. The one 4 hours ago
    came before her activity started and counts to the project alone; the two 2 hours ago came inside her activity on
    the research step, so they count to it, its task and its step, in one interval from the first to 5 minutes after
    the second."""
    desk: Desk = await desk_of(organization)
    human, item = await desk.item("Map the heat pump subsidies")
    run, (step,) = await desk.run("Compare the regional programmes")
    activity = await desk.start(human, step)
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE activities SET started_at = started_at - interval '3 hours', "
            "running_since = running_since - interval '3 hours' WHERE org_id = $1 AND id = $2",
            organization.id,
            activity,
        )
        await connection.execute(
            "UPDATE progress_runs SET started_at = started_at - interval '3 hours' WHERE org_id = $1 AND id = $2",
            organization.id,
            run,
        )
        await connection.execute(
            "UPDATE sessions SET started_at = started_at - interval '9 days' WHERE org_id = $1 AND id = $2",
            organization.id,
            desk.session_id,
        )
        await connection.execute(
            "UPDATE devices SET install_id_hash = $3 WHERE org_id = $1 AND id = $2",
            organization.id,
            organization.device_id,
            bytes.fromhex(INSTALL),
        )
        now: dt.datetime = await connection.fetchval("SELECT now()")
    old, before, inside, later = (
        now - dt.timedelta(days=8),
        now - dt.timedelta(hours=4),
        now - dt.timedelta(hours=2),
        now - dt.timedelta(hours=2) + dt.timedelta(minutes=1),
    )
    events = [buffered(seq, at) for seq, at in enumerate((old, before, inside, later), start=1)]

    await desk.post(
        "/v1/replay",
        {
            "install_id_hash": INSTALL,
            "sessions": [{"local_key": "laptop", "server_session": encode("ses", desk.session_id), "events": events}],
        },
    )

    tail = dt.timedelta(minutes=5)
    assert await stretches(baton, organization, desk.session_id) == [
        (before, before + tail, before, (organization.project_id, None, None, None)),
        (inside, later + tail, later, (organization.project_id, item, activity, step)),
    ]


async def test_a_replay_waits_for_a_live_event_of_its_session_and_extends_that_events_interval_on_postgresql(
    baton: Any, organization: Organization, desk_of: Callable[..., Any]
) -> None:
    """Ana's CLI replays the outage while its first live event since is still in its unit: that unit holds her
    session's row, as a live event's heartbeat does, and has recorded an interval from a minute ago. The replay waits
    for it, then finds that interval and extends it back to the prompt buffered 3 minutes ago, the same work within an
    interval's 5-minute tail, instead of missing it and failing on the overlap of a second interval."""
    desk: Desk = await desk_of(organization)
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE devices SET install_id_hash = $3 WHERE org_id = $1 AND id = $2",
            organization.id,
            organization.device_id,
            bytes.fromhex(INSTALL),
        )
        await connection.execute(
            "UPDATE sessions SET started_at = started_at - interval '10 minutes' WHERE org_id = $1 AND id = $2",
            organization.id,
            desk.session_id,
        )
    project = (organization.project_id, None, None, None)
    async with baton.transaction("baton_app", organization.id) as live:
        now: dt.datetime = await live.fetchval("SELECT now()")
        await live.execute(
            "SELECT 1 FROM sessions WHERE org_id = $1 AND id = $2 FOR UPDATE", organization.id, desk.session_id
        )
        await live.execute(
            "INSERT INTO active_intervals (org_id, id, session_id, member_id, agent_id, project_id, period, "
            "last_event_at) VALUES ($1, $2, $3, $4, $5, $6, "
            "tstzrange($7::timestamptz, $7::timestamptz + interval '5 minutes', '[)'), $7::timestamptz)",
            organization.id,
            uuid.uuid4(),
            desk.session_id,
            organization.member_id,
            organization.agent_id,
            organization.project_id,
            now - dt.timedelta(minutes=1),
        )
        laptop = {
            "local_key": "laptop",
            "server_session": encode("ses", desk.session_id),
            "events": [buffered(1, now - dt.timedelta(minutes=3))],
        }
        replay = asyncio.create_task(desk.post("/v1/replay", {"install_id_hash": INSTALL, "sessions": [laptop]}))
        await blocked_on_a_lock(baton)

    await replay

    minute = dt.timedelta(minutes=1)
    assert await stretches(baton, organization, desk.session_id) == [
        (now - 3 * minute, now + 4 * minute, now - minute, project)
    ]


async def test_a_replay_naming_an_ended_session_writes_no_interval_outside_its_life_on_postgresql(
    baton: Any, organization: Organization, desk_of: Callable[..., Any]
) -> None:
    """Ana's session ran from three hours ago to an hour ago. Her laptop's replay names it, its own ended session, with
    prompts buffered before it started, inside its life, after its end, and ahead of the server's clock, which would
    count at the replay's arrival. Only the prompt inside its life writes an interval; the others write nothing."""
    desk: Desk = await desk_of(organization)
    async with http(desk.token) as rest:
        ended = await rest.post(
            f"{desk.application.url}/v1/sessions/{encode('ses', desk.session_id)}:end",
            json={"reason": "cli"},
            headers={"Idempotency-Key": uuid.uuid4().hex},
        )
    assert ended.status_code == 202, ended.text
    async with baton.transaction("baton_app", organization.id) as connection:
        now: dt.datetime = await connection.fetchval("SELECT now()")
        await connection.execute(
            "UPDATE sessions SET started_at = $3, ended_at = $4 WHERE org_id = $1 AND id = $2",
            organization.id,
            desk.session_id,
            now - dt.timedelta(hours=3),
            now - dt.timedelta(hours=1),
        )
        await connection.execute(
            "UPDATE devices SET install_id_hash = $3 WHERE org_id = $1 AND id = $2",
            organization.id,
            organization.device_id,
            bytes.fromhex(INSTALL),
        )
    before, inside, after, ahead = (
        now - dt.timedelta(hours=4),
        now - dt.timedelta(hours=2),
        now - dt.timedelta(minutes=30),
        now + dt.timedelta(hours=1),
    )
    events = [buffered(seq, at) for seq, at in enumerate((before, inside, after, ahead), start=1)]

    await desk.post(
        "/v1/replay",
        {
            "install_id_hash": INSTALL,
            "sessions": [{"local_key": "laptop", "server_session": encode("ses", desk.session_id), "events": events}],
        },
    )

    assert await stretches(baton, organization, desk.session_id) == [
        (inside, inside + dt.timedelta(minutes=5), inside, (organization.project_id, None, None, None))
    ]


async def test_a_prompt_buffered_while_its_activity_was_paused_counts_to_the_project_on_postgresql(
    baton: Any, organization: Organization, desk_of: Callable[..., Any]
) -> None:
    """Ana paused her activity on the research step and resumed it half an hour ago, before her laptop's replay
    arrived. The prompt the laptop buffered an hour ago, inside the pause, counts to her session's project alone,
    though the activity runs again by the time the replay arrives; the one ten minutes ago counts to the activity, its
    task and its step."""
    desk: Desk = await desk_of(organization)
    human, item = await desk.item("Map the heat pump subsidies")
    run, (step,) = await desk.run("Compare the regional programmes")
    activity = await desk.start(human, step)
    for event in ("pause", "resume"):
        await desk.post(f"/v1/activities/{encode('act', activity)}/transitions", {"event": event})
    async with baton.transaction("baton_app", organization.id) as connection:
        now: dt.datetime = await connection.fetchval("SELECT now()")
        await connection.execute(
            "UPDATE activities SET started_at = $3, running_since = $4 WHERE org_id = $1 AND id = $2",
            organization.id,
            activity,
            now - dt.timedelta(hours=3),
            now - dt.timedelta(minutes=30),
        )
        await connection.execute(
            "UPDATE progress_runs SET started_at = started_at - interval '3 hours' WHERE org_id = $1 AND id = $2",
            organization.id,
            run,
        )
        await connection.execute(
            "UPDATE sessions SET started_at = started_at - interval '4 hours' WHERE org_id = $1 AND id = $2",
            organization.id,
            desk.session_id,
        )
        await connection.execute(
            "UPDATE devices SET install_id_hash = $3 WHERE org_id = $1 AND id = $2",
            organization.id,
            organization.device_id,
            bytes.fromhex(INSTALL),
        )
    paused, resumed = now - dt.timedelta(hours=1), now - dt.timedelta(minutes=10)

    await desk.post(
        "/v1/replay",
        {
            "install_id_hash": INSTALL,
            "sessions": [
                {
                    "local_key": "laptop",
                    "server_session": encode("ses", desk.session_id),
                    "events": [buffered(1, paused), buffered(2, resumed)],
                }
            ],
        },
    )

    tail = dt.timedelta(minutes=5)
    assert await stretches(baton, organization, desk.session_id) == [
        (paused, paused + tail, paused, (organization.project_id, None, None, None)),
        (resumed, resumed + tail, resumed, (organization.project_id, item, activity, step)),
    ]


async def test_a_replayed_start_counts_at_its_buffered_time_in_the_session_it_creates_on_postgresql(
    baton: Any, application: Running, organization: Organization, issue: Callable[..., Any]
) -> None:
    """Ana's Claude Code session began while her laptop could not reach baton: its CLI buffered the start half an hour
    ago and a prompt three minutes after it, and replays both once baton answers. The replay creates the session, whose
    start counts like any start, at the time the laptop buffered it: one interval of her project runs from that start
    to 5 minutes after the prompt."""
    token = await issue(organization)
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE devices SET install_id_hash = $3 WHERE org_id = $1 AND id = $2",
            organization.id,
            organization.device_id,
            bytes.fromhex(INSTALL),
        )
        now: dt.datetime = await connection.fetchval("SELECT now()")
    born = now - dt.timedelta(minutes=30)
    prompted = born + dt.timedelta(minutes=3)
    start = json.loads(START.read_text(encoding="utf-8"))
    start["repo"]["remote"] = f"github.com/{organization.slug}/repo"
    start["client"].update(
        seq=1, idempotency_key="buffered:1", time=born.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    )
    laptop = {"local_key": "laptop", "server_session": None, "start": start, "events": [buffered(2, prompted)]}

    async with http(token) as rest:
        answer = await rest.post(
            f"{application.url}/v1/replay",
            json={"install_id_hash": INSTALL, "sessions": [laptop]},
            headers={"Idempotency-Key": uuid.uuid4().hex},
        )

    assert answer.status_code == 200, answer.text
    session_id = decode(answer.json()["sessions"][0]["session"], "ses")
    assert await stretches(baton, organization, session_id) == [
        (born, prompted + dt.timedelta(minutes=5), prompted, (organization.project_id, None, None, None))
    ]
