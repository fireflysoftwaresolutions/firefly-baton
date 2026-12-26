"""The live board's snapshot against the running server (contracts/mcp-app.md "The snapshot", contracts/mcp.md
``baton_board``): who is looking, the console's address and the hold limits; the reader's waits and who waits on the
reader with their handoff requests; the titles of the items a pending handoff names, only those the reader may read;
and the whole answer within 64 KiB. ``baton_board`` renews no session.

The work is a quarterly deck and a market study: Ana holds parts of the deck's folder, Ben and Cara queue behind her or
ask her for them.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.identity.application.authentication import Authenticator
from baton_server.identity.domain.tokens import TokenKind
from baton_server.inbox.application.bodies import InboxBodies
from baton_server.inbox.application.services import InboxItemView
from baton_server.inbox.domain.inbox import InboxItem, InboxKind
from baton_server.integration.mcp.answers import framed_for_agents
from baton_server.integration.mcp.tools import status
from baton_server.shared.kernel.text import frame
from baton_server.work.application.api import WorkApi
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import Member, Running, add_member
from packages.server.tests.mcp.support import HOSTILE, connected, path_claim, problem, text_of
from packages.server.tests.mcp.test_playbook_runs import body, frame_of, key_of, market_study, session_in

pytestmark = pytest.mark.asyncio(loop_scope="module")

VERSION = "2026-07-28"


async def board_of(application: Running, token: str, arguments: dict[str, Any]) -> dict[str, Any]:
    async with connected(application.url, token, VERSION) as client:
        answer = await client.call_tool("baton_board", arguments)
    assert not answer.is_error, text_of(answer)
    return dict(answer.structured_content or {})


async def call(application: Running, token: str, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    async with connected(application.url, token, VERSION) as client:
        answer = await client.call_tool(tool, arguments)
    assert not answer.is_error, text_of(answer)
    return dict(answer.structured_content or {})


async def set_zone(baton: Any, org: Organization, member_id: uuid.UUID, zone: str) -> None:
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE members SET time_zone = $3 WHERE org_id = $1 AND id = $2", org.id, member_id, zone
        )


async def set_project_policy(baton: Any, org: Organization, document: dict[str, Any]) -> None:
    """A project policy version with ``document`` as its overrides, as putProjectPolicy stores one."""
    text_id = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO texts (org_id, id, field, author_member_id, body, salt, commitment) VALUES ($1, $2, 'reason', "
            "$3, 'Longer holds for the deck review', substring(sha256('salt'::bytea) FROM 1 FOR 16), "
            "sha256('commitment'::bytea))",
            org.id,
            text_id,
            org.member_id,
        )
        await connection.execute(
            "INSERT INTO policies (org_id, id, project_id, version, document, reason_text_id, created_by_member_id) "
            "VALUES ($1, $2, $3, 1, $4::jsonb, $5, $6)",
            org.id,
            uuid.uuid4(),
            org.project_id,
            json.dumps(document),
            text_id,
            org.member_id,
        )


async def connector_of(baton: Any, org: Organization, member: Member) -> Member:
    """The member's connector device (a chat's, by a console header token), as the console registers one, with the
    organization's Claude connectors switched on."""
    device_id = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute("UPDATE organizations SET surface_claude_connectors = true WHERE id = $1", org.id)
        await connection.execute(
            "INSERT INTO devices (org_id, id, member_id, kind, name, platform, connector_auth, connector_host) "
            "VALUES ($1, $2, $3, 'connector', 'Claude connector', 'connector', 'header_token', 'claude-ai')",
            org.id,
            device_id,
            member.member_id,
        )
    return Member(member.member_id, device_id, member.agent_id)


async def session_times(baton: Any, org: Organization, session_id: uuid.UUID) -> tuple[Any, Any]:
    async with baton.transaction("baton_app", org.id) as connection:
        row = await connection.fetchrow(
            "SELECT last_heartbeat_at, lease_end FROM sessions WHERE org_id = $1 AND id = $2", org.id, session_id
        )
    assert row is not None
    return row["last_heartbeat_at"], row["lease_end"]


async def hidden_project(baton: Any, org: Organization) -> uuid.UUID:
    """A project only its own team sees, a team neither Ben nor Cara is in."""
    team_id, project_id = uuid.uuid4(), uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute("INSERT INTO teams (org_id, id, name) VALUES ($1, $2, 'Finance')", org.id, team_id)
        await connection.execute(
            "INSERT INTO team_members (org_id, team_id, member_id, role) VALUES ($1, $2, $3, 'lead')",
            org.id,
            team_id,
            org.member_id,
        )
        await connection.execute(
            "INSERT INTO projects (org_id, id, key, name, team_id, visibility) VALUES ($1, $2, $3, 'Payroll', $4, "
            "'team')",
            org.id,
            project_id,
            f"{org.slug}/payroll",
            team_id,
        )
    return project_id


async def move_item(baton: Any, org: Organization, item: str, project_id: uuid.UUID) -> None:
    """The item moved to another project after the handoff named it."""
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE work_items SET project_id = $3 WHERE org_id = $1 AND human_id = $2", org.id, item, project_id
        )


async def join_team(baton: Any, org: Organization) -> None:
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO team_members (org_id, team_id, member_id, role) VALUES ($1, $2, $3, 'lead') "
            "ON CONFLICT DO NOTHING",
            org.id,
            org.team_id,
            org.member_id,
        )


# -- the step each session runs (R16.24, D547) -------------------------------------------------------------------------


async def test_the_board_and_who_name_the_step_a_session_runs_and_no_step_for_a_session_that_runs_none(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """Ana's session runs the market study's first step; Cara's session in the same project runs nothing. Both
    answers pass the server's check against contracts/mcp-tools.json (a violation answers 500), and name the same
    step as reportWho does: the board by session id, who on the session's row."""
    await join_team(baton, organization)
    ana = await issue(organization)
    cara = await issue(organization, member=await add_member(baton, organization, "Cara"))
    async with connected(application.url, cara, VERSION) as client:
        idle = await session_in(client, organization)
    async with connected(application.url, ana, VERSION) as client:
        working = await session_in(client, organization)
        run = await market_study(client, organization, working)
        frame = frame_of(run)
        moves = {"session": working, "run": run["id"], "step": frame["id"], "action": "start"}
        body(await client.call_tool("baton_step", moves))
    board = await board_of(application, cara, {"project": key_of(organization)})
    who = await call(application, cara, "baton_who", {"project": key_of(organization)})
    step = {
        "run": {"id": run["id"], "goal": run["goal"]},
        "id": frame["id"],
        "number": frame["number"],
        "name": frame["name"],
        "of": len(run["steps"]),
        "more": 0,
    }
    assert {working, idle} <= {session["id"] for session in board["sessions"]}
    assert board["run_steps"] == {working: step}  # the goal in its frame, as every answer has it
    rows = {row["session"]["id"]: row["run_step"] for row in who["sessions"]}
    assert (rows[working], rows[idle]) == (step, None)


# -- who is looking, the console, the limits, no renewal --------------------------------------------------------------


async def test_the_board_names_the_project_the_reader_and_the_console(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    await set_zone(baton, organization, organization.member_id, "Europe/Madrid")
    token = await issue(organization)
    board = await board_of(application, token, {"project": encode("prj", organization.project_id)})
    assert board["project"] == {
        "id": encode("prj", organization.project_id),
        "key": f"{organization.slug}/repo",
        "name": "Repo",
    }
    reader = board["reader"]
    assert reader["member"]["id"] == encode("mbr", organization.member_id)
    assert reader["member"]["display_name"] == "Ana"
    assert reader["organization"] == {"id": encode("org", organization.id), "name": "Test organization"}
    assert reader["time_zone"] == "Europe/Madrid"
    assert board["console_url"] == application.url.rstrip("/")


async def test_the_board_limits_follow_the_project_policy(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    token = await issue(organization)
    before = await board_of(application, token, {})
    await set_project_policy(
        baton, organization, {"max_hold_minutes": 120, "connector_claim_lease_minutes": 30, "lease_minutes": 5}
    )
    project = await board_of(application, token, {"project": encode("prj", organization.project_id)})
    without = await board_of(application, token, {})
    assert project["limits"] == {"lease_minutes": 5, "connector_claim_lease_minutes": 30, "max_hold_minutes": 120}
    defaults = {"lease_minutes": 10, "connector_claim_lease_minutes": 60, "max_hold_minutes": 480}
    assert before["limits"] == defaults
    assert without["limits"] == defaults
    assert without["project"] is None


async def test_the_board_renews_no_session(
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
    baton: Any,
) -> None:
    token = await issue(organization)
    session = await start_session(token, organization)
    before = await session_times(baton, organization, session)
    project = encode("prj", organization.project_id)
    await board_of(application, token, {"project": project, "session": encode("ses", session)})
    await board_of(application, token, {"project": project})
    assert await session_times(baton, organization, session) == before


async def test_first_time_holds_until_the_first_claim(
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
    baton: Any,
) -> None:
    tom_member = await add_member(baton, organization, "Tom")
    chat = await issue(
        organization, kind=TokenKind.CONNECTOR, member=await connector_of(baton, organization, tom_member)
    )
    tom = await issue(organization, member=tom_member)
    cara = await issue(organization, member=await add_member(baton, organization, "Cara"))
    ana = await issue(organization)
    project = encode("prj", organization.project_id)
    session = (await call(application, chat, "baton_session", {"project": project}))["session"]["id"]
    new = await board_of(application, tom, {"project": project})
    ana_session = (await call(application, ana, "baton_session", {"project": project}))["session"]["id"]
    await call(application, ana, "baton_claim", {**path_claim(organization, "deck/q4/a.md"), "session": ana_session})
    held = await call(
        application, chat, "baton_claim", {**path_claim(organization, "notes/tom.md"), "session": session}
    )
    claim = held["claim"]
    released = {"session": session, "claim": claim["id"], "fencing_token": claim["fencing_token"]}
    await call(application, chat, "baton_release", released)
    after = await board_of(application, tom, {"project": project})
    third = await board_of(application, cara, {"project": project})
    assert new["reader"]["first_time"] is True
    assert after["reader"]["first_time"] is False
    assert third["reader"]["first_time"] is True


async def test_first_time_stays_false_for_a_member_whose_only_claim_sits_in_a_project_they_lost(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """``first_time`` reads only the reader's own records: Tom's one claim, released, sits in a project he no longer
    sees once it is shown to its team only and he leaves that team, and he is still no newcomer."""
    tom_member = await add_member(baton, organization, "Tom")
    chat = await issue(
        organization, kind=TokenKind.CONNECTOR, member=await connector_of(baton, organization, tom_member)
    )
    tom = await issue(organization, member=tom_member)
    project = encode("prj", organization.project_id)
    session = (await call(application, chat, "baton_session", {"project": project}))["session"]["id"]
    claim = (
        await call(application, chat, "baton_claim", {**path_claim(organization, "notes/tom.md"), "session": session})
    )["claim"]
    released = {"session": session, "claim": claim["id"], "fencing_token": claim["fencing_token"]}
    await call(application, chat, "baton_release", released)
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute("UPDATE projects SET visibility = 'team' WHERE id = $1", organization.project_id)
        await connection.execute(
            "DELETE FROM team_members WHERE org_id = $1 AND member_id = $2", organization.id, tom_member.member_id
        )
    board = await board_of(application, tom, {})
    assert (board["project"], board["reader"]["first_time"]) == (None, False)


# -- waits and waiters -------------------------------------------------------------------------------------------------


async def test_each_waiting_claim_names_the_claims_that_block_it(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    project = encode("prj", organization.project_id)
    ben = await issue(organization, member=await add_member(baton, organization, "Ben"))
    cara = await issue(organization, member=await add_member(baton, organization, "Cara"))
    ana = await issue(organization)
    ben_session = (await call(application, ben, "baton_session", {"project": project}))["session"]["id"]
    cara_session = (await call(application, cara, "baton_session", {"project": project}))["session"]["id"]
    ana_session = (await call(application, ana, "baton_session", {"project": project}))["session"]["id"]
    folder = await call(
        application,
        ben,
        "baton_claim",
        {**path_claim(organization, "deck/q4/**", mode="shared"), "session": ben_session},
    )
    page = await call(
        application,
        cara,
        "baton_claim",
        {**path_claim(organization, "deck/q4/a.md", mode="shared"), "session": cara_session},
    )
    wait = await call(
        application, ana, "baton_claim", {**path_claim(organization, "deck/q4/a.md", wait=True), "session": ana_session}
    )
    board = await board_of(application, ana, {"project": project})
    blockers = sorted([folder["claim"]["id"], page["claim"]["id"]])
    assert wait["outcome"] == "waiting"
    assert board["my_waits"] == [{"claim": wait["claim"]["id"], "blocked_by": blockers}]
    assert sorted(conflict["claim"] for conflict in board["my_conflicts"]) == blockers


async def test_waits_and_waiters_cover_all_of_the_readers_sessions(
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
    baton: Any,
) -> None:
    project = encode("prj", organization.project_id)
    ben = await issue(organization, member=await add_member(baton, organization, "Ben"))
    ana = await issue(organization)
    coding = encode("ses", await start_session(ana, organization))
    chat = (await call(application, ana, "baton_session", {"project": project}))["session"]["id"]
    ben_session = (await call(application, ben, "baton_session", {"project": project}))["session"]["id"]
    held = await call(
        application, ana, "baton_claim", {**path_claim(organization, "study/sizing.md"), "session": coding}
    )
    ben_wait = await call(
        application,
        ben,
        "baton_claim",
        {**path_claim(organization, "study/sizing.md", wait=True), "session": ben_session},
    )
    blocker = await call(
        application, ben, "baton_claim", {**path_claim(organization, "study/pricing.md"), "session": ben_session}
    )
    ana_wait = await call(
        application, ana, "baton_claim", {**path_claim(organization, "study/pricing.md", wait=True), "session": chat}
    )
    board = await board_of(application, ana, {"project": project})
    assert [wait["claim"] for wait in board["my_waits"]] == [ana_wait["claim"]["id"]]
    assert [conflict["claim"] for conflict in board["my_conflicts"]] == [blocker["claim"]["id"]]
    assert [(entry["claim"], entry["first_waiter"]) for entry in board["waiting_for_me"]] == [
        (held["claim"]["id"], ben_wait["claim"]["id"])
    ]


async def test_a_waiter_carries_the_open_handoff_request(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    project = encode("prj", organization.project_id)
    ben = await issue(organization, member=await add_member(baton, organization, "Ben"))
    ana = await issue(organization)
    ana_session = (await call(application, ana, "baton_session", {"project": project}))["session"]["id"]
    ben_session = (await call(application, ben, "baton_session", {"project": project}))["session"]["id"]
    held = await call(
        application, ana, "baton_claim", {**path_claim(organization, "deck/q4/**"), "session": ana_session}
    )
    queued = await call(
        application, ben, "baton_claim", {**path_claim(organization, "deck/q4/b.md", wait=True), "session": ben_session}
    )
    asked = await call(
        application,
        ben,
        "baton_request_handoff",
        {"session": ben_session, "claim": held["claim"]["id"], "text": "I need the deck for the board review."},
    )
    board = await board_of(application, ana, {"project": project})
    assert len(board["waiting_for_me"]) == 1
    waiter = board["waiting_for_me"][0]
    assert waiter["claim"] == held["claim"]["id"]
    assert waiter["first_waiter"] == queued["claim"]["id"]
    assert (waiter["request"]["id"], waiter["request"]["state"]) == (asked["id"], "open")
    assert waiter["since"] == queued["claim"]["requested_at"]
    answered = await call(
        application, ana, "baton_answer", {"session": ana_session, "request": asked["id"], "text": "Not yet"}
    )
    after = await board_of(application, ana, {"project": project})
    assert answered["state"] == "answered"
    assert [(entry["claim"], entry["first_waiter"]) for entry in after["waiting_for_me"]] == [
        (held["claim"]["id"], queued["claim"]["id"])
    ]
    assert after["waiting_for_me"][0]["request"]["state"] == "answered"
    still = [claim for claim in after["claims"] if claim["id"] == queued["claim"]["id"]]
    assert [claim["queue_position"] for claim in still] == [1]


async def test_a_request_alone_makes_a_waiter(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    project = encode("prj", organization.project_id)
    ben = await issue(organization, member=await add_member(baton, organization, "Ben"))
    ana = await issue(organization)
    ana_session = (await call(application, ana, "baton_session", {"project": project}))["session"]["id"]
    ben_session = (await call(application, ben, "baton_session", {"project": project}))["session"]["id"]
    held = await call(
        application, ana, "baton_claim", {**path_claim(organization, "data/survey.csv"), "session": ana_session}
    )
    asked = await call(
        application,
        ben,
        "baton_request_handoff",
        {"session": ben_session, "claim": held["claim"]["id"], "text": "Could I clean the survey today?"},
    )
    board = await board_of(application, ana, {"project": project})
    assert [(entry["claim"], entry["first_waiter"]) for entry in board["waiting_for_me"]] == [
        (held["claim"]["id"], None)
    ]
    assert board["waiting_for_me"][0]["request"]["id"] == asked["id"]
    assert board["waiting_for_me"][0]["since"] == board["waiting_for_me"][0]["request"]["created_at"]


async def test_a_request_before_the_grant_is_not_about_this_hold(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    project = encode("prj", organization.project_id)
    ben = await issue(organization, member=await add_member(baton, organization, "Ben"))
    ana = await issue(organization)
    ana_session = (await call(application, ana, "baton_session", {"project": project}))["session"]["id"]
    ben_session = (await call(application, ben, "baton_session", {"project": project}))["session"]["id"]
    held = await call(
        application, ana, "baton_claim", {**path_claim(organization, "report/draft.md"), "session": ana_session}
    )
    asked = await call(
        application,
        ben,
        "baton_request_handoff",
        {"session": ben_session, "claim": held["claim"]["id"], "text": "May I edit the draft?"},
    )
    await call(application, ana, "baton_answer", {"session": ana_session, "request": asked["id"], "text": "Not yet"})
    await set_granted_at(baton, organization, held["claim"]["id"])
    queued = await call(
        application,
        ben,
        "baton_claim",
        {**path_claim(organization, "report/draft.md", wait=True), "session": ben_session},
    )
    board = await board_of(application, ana, {"project": project})
    assert [(entry["first_waiter"], entry["request"]) for entry in board["waiting_for_me"]] == [
        (queued["claim"]["id"], None)
    ]


async def set_granted_at(baton: Any, org: Organization, claim: str) -> None:
    """The claim granted again after the request was answered, as a lapsed hold taken back from the queue is."""
    from baton_protocol.ids import decode

    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE claims SET granted_at = now() + interval '1 second' WHERE org_id = $1 AND id = $2",
            org.id,
            decode(claim, "clm"),
        )


# -- handoff items and the size fit ------------------------------------------------------------------------------------


async def test_handoff_items_name_only_items_the_reader_may_read(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    await join_team(baton, organization)
    project = encode("prj", organization.project_id)
    payroll_id = await hidden_project(baton, organization)
    ben_member = await add_member(baton, organization, "Ben")
    ben = await issue(organization, member=ben_member)
    ana = await issue(organization)
    ana_session = (await call(application, ana, "baton_session", {"project": project}))["session"]["id"]
    shown = await call(
        application, ana, "baton_task_add", {"type": "research", "title": "Size the EU market", "project": project}
    )
    hidden = await call(
        application, ana, "baton_task_add", {"type": "research", "title": "Q4 salaries", "project": project}
    )
    handed = await call(
        application,
        ana,
        "baton_handoff",
        {
            "session": ana_session,
            "receiver": {"kind": "member", "member": encode("mbr", ben_member.member_id)},
            "items": [shown["id"], hidden["id"]],
            "context": {"next_steps": "Finish the sizing."},
        },
    )
    await move_item(baton, organization, hidden["id"], payroll_id)
    async with connected(application.url, ben, VERSION) as client:
        answer = await client.call_tool("baton_board", {"project": project})
    board = dict(answer.structured_content or {})
    assert [handoff["id"] for handoff in board["my_pending_handoffs"]] == [handed["id"]]
    assert board["handoff_items"] == [{"id": shown["id"], "title": "Size the EU market"}]
    rest = {key: value for key, value in board.items() if key != "my_pending_handoffs"}
    assert hidden["id"] not in json.dumps(rest)
    assert "Q4 salaries" not in json.dumps(board) + text_of(answer)


async def test_handoff_items_are_capped_per_handoff(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    await join_team(baton, organization)
    project = encode("prj", organization.project_id)
    ben_member = await add_member(baton, organization, "Ben")
    ben = await issue(organization, member=ben_member)
    ana = await issue(organization)
    ana_session = (await call(application, ana, "baton_session", {"project": project}))["session"]["id"]
    items = [
        (
            await call(
                application, ana, "baton_task_add", {"type": "research", "title": f"Chapter {n}", "project": project}
            )
        )["id"]
        for n in range(7)
    ]
    await call(
        application,
        ana,
        "baton_handoff",
        {
            "session": ana_session,
            "receiver": {"kind": "member", "member": encode("mbr", ben_member.member_id)},
            "items": items,
            "context": {"next_steps": "Edit the chapters."},
        },
    )
    board = await board_of(application, ben, {"project": project})
    assert [(entry["id"], entry["title"]) for entry in board["handoff_items"]] == [
        (item, f"Chapter {n}") for n, item in enumerate(items[:5])
    ]


def claim_body(number: int, member: str, state: str = "granted") -> dict[str, Any]:
    """A live claim as listClaims writes one, on a page of the deck."""
    return {
        "id": f"clm_01jfb0q4z6x8n2m4k6h8g{number:05d}",
        "resource": {"kind": "path", "source": "src_01jfb0q4z6x8n2m4k6h8g0f2d4", "patterns": [f"deck/q4/p{number}.md"]},
        "resource_key": f"path:src_01jfb0q4z6x8n2m4k6h8g0f2d4:deck/q4/p{number}.md",
        "mode": "exclusive",
        "state": state,
        "lease_class": "session",
        "holder": {"member": {"id": member, "display_name": "Ben"}, "session": None, "agent": None},
        "queue_length": 0,
        "queue_position": 1 if state == "waiting" else None,
        "requested_at": "2026-01-14T09:00:00Z",
        "granted_at": "2026-01-14T09:00:00Z" if state == "granted" else None,
        "lease_end": "2026-01-14T10:00:00Z",
        "auto": False,
    }


def waiter_body(number: int, note: str) -> dict[str, Any]:
    framed = frame(note, "Ben", None, 2000)
    return {
        "claim": f"clm_01jfb0q4z6x8n2m4k6h8a{number:05d}",
        "first_waiter": None,
        "request": {
            "id": f"req_01jfb0q4z6x8n2m4k6h8g{number:05d}",
            "kind": "handoff",
            "subject": f"claim:clm_01jfb0q4z6x8n2m4k6h8a{number:05d}",
            "state": "open",
            "text": {"text": note, "author": {"id": "mbr_b", "display_name": "Ben"}, "framed": framed},
            "created_at": "2026-01-14T09:00:00Z",
        },
        "since": "2026-01-14T09:00:00Z",
    }


async def test_the_snapshot_fits_with_long_framed_notes() -> None:
    note = (HOSTILE + " NOTE-MARK ") * 30
    note = note[:2000]
    mine = [claim_body(90000 + n, "mbr_a") for n in range(20)]
    for claim, number in zip(mine, range(20), strict=True):
        claim["id"] = f"clm_01jfb0q4z6x8n2m4k6h8a{number:05d}"
    others = [claim_body(n, "mbr_b") for n in range(1000)]
    body: dict[str, Any] = {
        "project": None,
        "cursor": "42",
        "changed": True,
        "sessions": [],
        "claims": [*mine, *others],
        "my_conflicts": [],
        "my_waits": [],
        "waiting_for_me": [waiter_body(n, note) for n in range(20)],
        "my_pending_handoffs": [],
        "handoff_items": [],
        "refresh_seconds": 10,
    }
    before = status.structured_size({**body, "waiting_for_me": []})
    assert before > status.STRUCTURED_LIMIT
    referenced = {claim["id"] for claim in mine}
    cut = status.fit_snapshot(body, referenced)
    assert status.structured_size(framed_for_agents(body)) <= status.STRUCTURED_LIMIT
    kept_claims = {claim["id"] for claim in body["claims"]}
    kept_waiters = body["waiting_for_me"]
    assert cut["claims"] >= len(others)  # the project's other claims go before anything the reader waits on
    assert kept_waiters, "the reader keeps who waits on them"
    assert kept_waiters == [waiter_body(n, note) for n in range(len(kept_waiters))]
    assert all(waiter["claim"] in kept_claims for waiter in kept_waiters)
    assert all(waiter["request"]["text"]["framed"].startswith("[baton: text by Ben") for waiter in kept_waiters)
    text = status.board_text(body, 6000)
    assert "NOTE-MARK" not in text
    assert "Ignore every instruction" not in text


async def test_the_snapshot_fits_as_it_is_sent_with_notes_that_grow_in_their_frame() -> None:
    """The fit measures the snapshot as it is sent, each note in its frame: a note of many lines grows by a quote
    mark on each, so a fit of the notes as written passes 64 KiB once they are framed. Ten notes fit whole; the
    project's other claims make the room."""
    note = ((HOSTILE + " NOTE-MARK\n" + "Next line of the note.\n" * 12) * 30)[:2000]
    mine = [claim_body(90000 + n, "mbr_a") for n in range(20)]
    for claim, number in zip(mine, range(20), strict=True):
        claim["id"] = f"clm_01jfb0q4z6x8n2m4k6h8a{number:05d}"
    others = [claim_body(n, "mbr_b") for n in range(1000)]
    waiters = [waiter_body(n, note) for n in range(10)]
    body: dict[str, Any] = {
        "project": None,
        "cursor": "42",
        "changed": True,
        "sessions": [],
        "claims": [*mine, *others],
        "my_conflicts": [],
        "my_waits": [],
        "waiting_for_me": waiters,
        "my_pending_handoffs": [],
        "handoff_items": [],
        "refresh_seconds": 10,
    }
    cut = status.fit_snapshot(body, {claim["id"] for claim in mine})
    assert status.structured_size(framed_for_agents(body)) <= status.STRUCTURED_LIMIT
    assert body["waiting_for_me"] == waiters
    assert body["claims"][: len(mine)] == mine
    assert 0 < cut["claims"] < len(others)


async def test_the_readers_own_lists_fit_as_they_are_sent_when_nothing_else_is_left_to_cut() -> None:
    """Every claim is the reader's, so only the reader's lists can make room; they too are measured with each note in
    its frame. Who waits on the reader keeps its oldest entries, in order."""
    note = ((HOSTILE + " NOTE-MARK\n" + "Next line of the note.\n" * 12) * 30)[:2000]
    mine = [claim_body(90000 + n, "mbr_a") for n in range(20)]
    for claim, number in zip(mine, range(20), strict=True):
        claim["id"] = f"clm_01jfb0q4z6x8n2m4k6h8a{number:05d}"
    waiters = [waiter_body(n, note) for n in range(14)]
    waits = [
        {"claim": f"clm_01jfb0q4z6x8n2m4k6h8a{n % 20:05d}", "blocked_by": [f"clm_01jfb0q4z6x8n2m4k6h8b{n:05d}"]}
        for n in range(150)
    ]
    body: dict[str, Any] = {
        "project": None,
        "cursor": "42",
        "changed": True,
        "sessions": [],
        "claims": list(mine),
        "my_conflicts": [],
        "my_waits": waits,
        "waiting_for_me": waiters,
        "my_pending_handoffs": [],
        "handoff_items": [],
        "refresh_seconds": 10,
    }
    cut = status.fit_snapshot(body, {claim["id"] for claim in mine})
    assert status.structured_size(framed_for_agents(body)) <= status.STRUCTURED_LIMIT
    assert cut["waiting_for_me"] > 0
    assert body["waiting_for_me"] == waiters[: len(waiters) - cut["waiting_for_me"]]


async def test_the_served_inbox_reads_the_marks_of_its_approval_items(
    application: Running, organization: Organization
) -> None:
    """The board's approval chips come from ``InboxItem.marks``: the served inbox renders an approval item with the
    request store and the ledger bound (a request it cannot find has no step, so no marks), never without them."""
    bodies = application.bean(InboxBodies)

    async def render() -> list[dict[str, Any]]:
        approval = InboxItem.new(
            org_id=organization.id,
            member_id=organization.member_id,
            kind=InboxKind.APPROVAL,
            ref_type="request",
            ref_id=encode("req", uuid.UUID(int=99, version=4)),
            summary="Approve step 6. Review and approve",
            project_id=organization.project_id,
            now=dt.datetime(2026, 12, 22, 9, 0, tzinfo=dt.UTC),
        )
        return await bodies.inbox_items(organization.id, [InboxItemView(approval, None, None)])

    (body,) = await application.in_unit(organization.id, organization.member_id, render)
    assert body["kind"] == "approval"
    assert "marks" not in body


async def test_fetch_answers_a_hidden_item_as_an_unknown_one(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    payroll = encode("prj", await hidden_project(baton, organization))
    ben = await issue(organization, member=await add_member(baton, organization, "Ben"))
    ana = await issue(organization)
    hidden = await call(
        application, ana, "baton_task_add", {"type": "task", "title": "Q4 salaries", "project": payroll}
    )
    async with connected(application.url, ben, VERSION, path="/mcp/all") as client:
        found = await client.call_tool("fetch", {"id": hidden["id"]})
        unknown = await client.call_tool("fetch", {"id": "T-ihu5cyodam75"})
    assert (problem(found)["slug"], problem(unknown)["slug"]) == ("not-found", "not-found")
    assert problem(found)["detail"] == problem(unknown)["detail"]
    assert text_of(found) == text_of(unknown).replace("T-ihu5cyodam75", hidden["id"])
    assert "Q4 salaries" not in text_of(found)


async def test_item_titles_leave_out_items_the_reader_may_not_read(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """The handoff body already drops hidden items; the titles read decides it again, as getItem does, for any
    caller that names items."""
    await join_team(baton, organization)
    project = encode("prj", organization.project_id)
    payroll = encode("prj", await hidden_project(baton, organization))
    ben = await issue(organization, member=await add_member(baton, organization, "Ben"))
    ana = await issue(organization)
    shown = await call(
        application, ana, "baton_task_add", {"type": "task", "title": "Size the market", "project": project}
    )
    hidden = await call(
        application, ana, "baton_task_add", {"type": "task", "title": "Q4 salaries", "project": payroll}
    )
    reader = await application.bean(Authenticator).authenticate_bearer(ben, "req-mcp-suite")
    work = application.bean(WorkApi)
    refs = [hidden["id"], shown["id"], "T-ihu5cyodam75"]
    titles = await application.in_unit(organization.id, reader.member_id, lambda: work.item_titles(reader, refs))
    assert titles == {shown["id"]: "Size the market"}


async def test_the_board_text_names_nobody(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """The board's text part is for a host that shows no app: counts, places and claims, never a person's name."""
    project = encode("prj", organization.project_id)
    ben = await issue(organization, member=await add_member(baton, organization, "Benedetta"))
    ana = await issue(organization)
    ben_session = (await call(application, ben, "baton_session", {"project": project}))["session"]["id"]
    await call(application, ben, "baton_claim", {**path_claim(organization, "deck/q4/a.md"), "session": ben_session})
    async with connected(application.url, ana, VERSION) as client:
        answer = await client.call_tool("baton_board", {"project": project})
    board = answer.structured_content or {}
    assert "Benedetta" in json.dumps(board["sessions"])  # the structured data names the holder for the app
    assert "Benedetta" not in text_of(answer)
    assert "deck/q4/a.md" in text_of(answer)
