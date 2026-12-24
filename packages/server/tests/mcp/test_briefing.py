"""The session-start briefing through ``baton_session`` and ``startSession``, against the running server on
PostgreSQL 17 (R29.4, R35.14, R41.6, R52.8): a session opens in a project with no source and its next one lists the
member's item and the claim her other session holds; a start names on its first line the claims parked for its
member that it adopted, a coding session a git path and a chat a document's section and a dataset's partition; the
next session of a member names the step its ended session left unverified, with the step's last checkpoint; and the
lessons a briefing shows: a start marks and journals them, a read of the briefing (``getBriefing``,
``baton_briefing``) shows them and writes nothing (R29.3, R29.6, R51)."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import decode, encode
from baton_server.knowledge.application.lessons import LessonService, LessonText
from baton_server.knowledge.domain.lessons import LessonAnchors
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.principal import ALL_SCOPES, OrgRole, Principal, PrincipalKind, Surface
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import Member, Running, add_member
from packages.server.tests.mcp.support import MODERN, connected, http, path_claim, text_of
from packages.server.tests.mcp.test_playbook_runs import body, frame_of, key_of, market_study, session_in
from packages.server.tests.mcp.test_who_does_what import join_team

pytestmark = pytest.mark.asyncio(loop_scope="module")


REPORT = "https://docs.acme.example/market-study-eu/report.docx"
SECTION = {"kind": "doc_part", "uri": REPORT, "part": {"scheme": "heading", "path": ["Market sizing", "Europe"]}}
PARTITION = {
    "kind": "dataset",
    "dataset": {"namespace": "warehouse://dw", "name": "sales/orders", "partition": [{"key": "region", "value": "eu"}]},
}


async def project_without_source(baton: Any, org: Organization) -> str:
    """A research project of the organization's team with no source bound (R41.6), by its key."""
    key = f"{org.slug}/market-study-eu"
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO projects (org_id, id, key, name, team_id) VALUES ($1, $2, $3, 'EU market study', $4)",
            org.id,
            uuid.uuid4(),
            key,
            org.team_id,
        )
    return key


async def handed_over(client: Any, session: str, receiver: Member, claims: list[dict[str, Any]]) -> str:
    """Ana's handoff of ``claims`` to ``receiver``, proposed from ``session``: its id."""
    handoff = {
        "session": session,
        "receiver": {"kind": "member", "member": encode("mbr", receiver.member_id)},
        "claims": [{"claim": claim["id"], "fencing_token": claim["fencing_token"]} for claim in claims],
        "context": {"current_state": "The sizing draft is done.", "next_steps": "Check the 2025 survey figures."},
    }
    return str(body(await client.call_tool("baton_handoff", handoff))["id"])


async def accepted_with_no_session(application: Running, token: str, handoff: str) -> None:
    """The receiver accepts naming no session while none of theirs is live in the project: the claims park."""
    async with connected(application.url, token, MODERN) as client:
        body(await client.call_tool("baton_handoff_respond", {"handoff": handoff, "action": "accept"}))


async def test_a_chat_session_opens_in_a_project_with_no_source_and_its_briefing_names_the_project(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    await join_team(baton, organization)
    key = await project_without_source(baton, organization)
    token = await issue(organization)
    async with connected(application.url, token, MODERN, client_name="claude-ai") as client:
        opened = await client.call_tool("baton_session", {"project": key})
    started = body(opened)
    assert started["session"]["place"] is None
    assert started["briefing"]["text"].splitlines()[0] == f"baton briefing for {key}"


async def test_the_next_session_in_a_project_with_no_source_lists_the_members_item_and_her_other_sessions_claim(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    await join_team(baton, organization)
    key = await project_without_source(baton, organization)
    token = await issue(organization)
    async with connected(application.url, token, MODERN, client_name="claude-ai") as client:
        first = body(await client.call_tool("baton_session", {"project": key}))["session"]
        research = {
            "type": "research",
            "title": "EU pricing in Germany",
            "project": first["project"]["id"],
            "bucket": "now",
            "assignee_member": encode("mbr", organization.member_id),
        }
        item = body(await client.call_tool("baton_task_add", research))
        question = {"kind": "named", "named": "question:eu-pricing-de"}
        claimed = await client.call_tool(
            "baton_claim", {"session": first["id"], "resource": question, "mode": "exclusive"}
        )
        opened = await client.call_tool("baton_session", {"project": key})
    assert body(claimed)["claim"]["state"] == "granted"
    lines = body(opened)["briefing"]["text"].splitlines()
    items = lines.index("Your Now items:")
    assert lines[items + 1].startswith(f"- {item['id']} EU pricing in Germany (")
    claims = lines.index("Your other claims here:")  # AC-201: the briefing lists the item and the claim
    assert lines[claims + 1] == "- question:eu-pricing-de (exclusive)"


async def test_a_coding_sessions_start_names_the_git_path_claim_it_adopted_on_its_first_line(
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
    baton: Any,
) -> None:
    ana = await issue(organization)
    ana_session = encode("ses", await start_session(ana, organization))
    ben_member = await add_member(baton, organization, "Ben")
    ben = await issue(organization, member=ben_member)
    async with connected(application.url, ana, MODERN) as client:
        held = body(
            await client.call_tool("baton_claim", {**path_claim(organization, "src/api/**"), "session": ana_session})
        )
        handoff = await handed_over(client, ana_session, ben_member, [held["claim"]])
    await accepted_with_no_session(application, ben, handoff)
    start = {
        "host_kind": "claude-code",
        "host_session_id": uuid.uuid4().hex,
        "project": encode("prj", organization.project_id),
        "repo": {"remote": f"github.com/{organization.slug}/repo", "branch": "main"},
    }
    async with http(ben, **{"Idempotency-Key": uuid.uuid4().hex}) as rest:
        started = await rest.post(f"{application.url}/v1/sessions", json=start)
    assert started.status_code == 201, started.text
    answer = started.json()
    first = f"baton briefing for {organization.slug}/repo; this session adopted 1 claim parked for you: src/api/**"
    assert answer["answer"]["text"].splitlines()[0] == first  # AC-193: the briefing's first line names it
    assert answer["briefing"]["text"].splitlines()[0] == first
    (adopted,) = answer["briefing"]["adopted_claims"]
    assert adopted["holder"]["session"]["id"] == answer["session"]["id"]
    assert adopted["fencing_token"] > held["claim"]["fencing_token"]


async def test_a_chat_session_adopts_a_section_and_a_partition_and_names_them_on_its_first_line(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    await join_team(baton, organization)
    key = await project_without_source(baton, organization)
    ana = await issue(organization)
    cara_member = await add_member(baton, organization, "Cara")
    cara = await issue(organization, member=cara_member)
    async with connected(application.url, ana, MODERN, client_name="claude-ai") as client:
        session = body(await client.call_tool("baton_session", {"project": key}))["session"]["id"]
        section = body(
            await client.call_tool("baton_claim", {"session": session, "resource": SECTION, "mode": "exclusive"})
        )
        partition = body(
            await client.call_tool("baton_claim", {"session": session, "resource": PARTITION, "mode": "exclusive"})
        )
        handoff = await handed_over(client, session, cara_member, [section["claim"], partition["claim"]])
    await accepted_with_no_session(application, cara, handoff)
    async with connected(application.url, cara, MODERN, client_name="claude-ai") as client:
        opened = await client.call_tool("baton_session", {"project": key})
    started = body(opened)
    assert started["briefing"]["text"].splitlines()[0] == (  # AC-259: the first line names both
        f"baton briefing for {key}; this session adopted 2 claims parked for you: "
        "sales/orders (region=eu), report.docx §Market sizing/Europe"
    )
    adopted = started["briefing"]["adopted_claims"]
    assert [claim["holder"]["session"]["id"] for claim in adopted] == [started["session"]["id"]] * 2
    before = {section["claim"]["fencing_token"], partition["claim"]["fencing_token"]}
    assert min(claim["fencing_token"] for claim in adopted) > max(before)


async def test_the_next_sessions_briefing_names_the_step_its_ended_session_left_unverified(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    await join_team(baton, organization)
    token = await issue(organization)
    async with connected(application.url, token, MODERN) as client:
        first = await session_in(client, organization)
        run = await market_study(client, organization, first)
        frame = frame_of(run)
        moves = {"run": run["id"], "step": frame["id"], "session": first}
        body(await client.call_tool("baton_step", {**moves, "action": "start"}))
        note = {**moves, "action": "checkpoint", "text": "Both questions drafted; the scope is next."}
        body(await client.call_tool("baton_step", note))
        body(await client.call_tool("baton_session_end", {"session": first}))
        stopped = frame_of(body(await client.call_tool("baton_run", {"run": run["id"]})))
        opened = await client.call_tool("baton_session", {"project": key_of(organization)})
    assert stopped["state"] == "unverified"
    recorded = dt.datetime.fromisoformat(stopped["last_checkpoint"]["recorded_at"]).astimezone(dt.UTC)
    named = f"- step {frame['number']} {frame['name']} ({frame['id']}), last checkpoint "
    lines = body(opened)["briefing"]["text"].splitlines()
    (line,) = [line for line in lines if line.startswith(named)]  # AC-237: the new session's briefing names it
    assert line.endswith(recorded.strftime("%H:%M UTC"))
    assert lines[lines.index(line) - 1] == "Your unverified steps:"
    assert line in text_of(opened).splitlines(), "the agent reads the same line"


async def stack_lesson(application: Running, baton: Any, org: Organization) -> str:
    """The project's stack is Python, and Ana records a lesson anchored on it, which every briefing of the project
    matches: its human id."""
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute("UPDATE projects SET stack = ARRAY['python'] WHERE id = $1", org.project_id)
    ana = Principal(
        org_id=org.id,
        kind=PrincipalKind.MEMBER,
        scopes=ALL_SCOPES,
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=org.member_id,
        org_role=OrgRole.ADMIN,
        console_session_id=uuid.uuid4(),
    )
    lessons = application.bean(LessonService)
    lesson = await application.in_unit(
        org.id,
        org.member_id,
        lambda: lessons.create_lesson(
            ana,
            scope_kind="project",
            project_id=org.project_id,
            initiative_id=None,
            title="Pin the survey's sample date",
            kind="mistake",
            severity="medium",
            texts=LessonText(prevention="Pin the sample date before you compare two survey waves."),
            anchors=LessonAnchors.of(stack=["Python"]),
        ),
    )
    return lesson.human_id


async def hook_start(application: Running, token: str, org: Organization) -> dict[str, Any]:
    """Ana's laptop session as the ``session.start`` hook opens it (``startSession``): the ``SessionStarted`` body."""
    start = {
        "host_kind": "claude-code",
        "host_session_id": uuid.uuid4().hex,
        "project": encode("prj", org.project_id),
        "repo": {"remote": f"github.com/{org.slug}/repo", "branch": "main"},
    }
    async with http(token, **{"Idempotency-Key": uuid.uuid4().hex}) as rest:
        started = await rest.post(f"{application.url}/v1/sessions", json=start)
    assert started.status_code == 201, started.text
    return started.json()


async def recalls(baton: Any, org: Organization) -> list[tuple[str, str]]:
    """Each ``lesson.recalled`` entry's session and surface, in journal order."""
    async with baton.transaction("baton_app", org.id) as connection:
        rows = await connection.fetch(
            "SELECT payload->>'session' AS session, payload->>'surface' AS surface FROM journal_entries "
            "WHERE org_id = $1 AND type = 'lesson.recalled' ORDER BY recorded_at, seq",
            org.id,
        )
    return [(row["session"], row["surface"]) for row in rows]


def shown(briefing: dict[str, Any]) -> list[str]:
    return [lesson["lesson"] for lesson in briefing["lessons"]]


async def test_the_rest_briefing_shows_a_lesson_and_marks_nothing_so_a_second_read_shows_it_again(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """``getBriefing`` is a read at a journal position (R51): it shows the lessons the session has not been shown
    this hour and neither marks nor journals them, so reading it twice shows the same lesson twice."""
    token = await issue(organization)
    session = (await hook_start(application, token, organization))["session"]["id"]
    lesson = await stack_lesson(application, baton, organization)
    async with http(token) as rest:
        reads = [await rest.get(f"{application.url}/v1/sessions/{session}/briefing") for _ in range(2)]
    assert [read.status_code for read in reads] == [200, 200], reads[0].text
    assert [shown(read.json()) for read in reads] == [[lesson], [lesson]]
    assert lesson in reads[0].json()["text"]
    assert await recalls(baton, organization) == []


async def test_baton_briefing_shows_a_lesson_and_marks_nothing(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """The briefing as a tool answers as ``getBriefing`` does: the lesson in the structured content and the text."""
    token = await issue(organization)
    session = (await hook_start(application, token, organization))["session"]["id"]
    lesson = await stack_lesson(application, baton, organization)
    async with connected(application.url, token, MODERN) as client:
        answered = await client.call_tool("baton_briefing", {"session": session})
    assert shown(body(answered)) == [lesson]
    assert any(lesson in line for line in text_of(answered).splitlines())
    assert await recalls(baton, organization) == []


async def test_a_start_marks_and_journals_the_lesson_its_briefing_shows_and_a_read_this_hour_hides_it(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """The session start shows the lesson once and journals it with surface ``briefing`` (R29.6); its mark hides
    the lesson from the session's briefing for the hour (R29.3), so the next read shows none."""
    token = await issue(organization)
    lesson = await stack_lesson(application, baton, organization)
    started = await hook_start(application, token, organization)
    session = started["session"]["id"]
    async with http(token) as rest:
        read = await rest.get(f"{application.url}/v1/sessions/{session}/briefing")
    assert [entry["lesson"] for entry in started["answer"]["lessons"]] == [lesson]
    assert shown(started["briefing"]) == [lesson]
    assert await recalls(baton, organization) == [(str(decode_session(session)), "briefing")]
    assert (read.status_code, shown(read.json())) == (200, [])


async def test_baton_session_resume_marks_and_journals_the_lesson_its_briefing_shows_as_a_start_does(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """A resume through baton_session treats the recall as a REST start that resumes does (D628): its briefing
    shows the lesson once and journals it with surface ``briefing``, so the session's next briefing hides it."""
    token = await issue(organization)
    session = (await hook_start(application, token, organization))["session"]["id"]
    lesson = await stack_lesson(application, baton, organization)
    async with connected(application.url, token, MODERN) as client:
        resumed = await client.call_tool("baton_session", {"resume": session})
        later = await client.call_tool("baton_briefing", {"session": session})
    assert body(resumed)["resumed"] is True
    assert shown(body(resumed)["briefing"]) == [lesson]
    assert await recalls(baton, organization) == [(str(decode_session(session)), "briefing")]
    assert shown(body(later)) == []


def decode_session(handle: str) -> uuid.UUID:
    return decode(handle, "ses")
