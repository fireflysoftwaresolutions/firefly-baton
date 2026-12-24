"""A live event survives the replica that committed its change, and a change rolled back has none (R52.5, ADR 0007,
ADR 0037): the event is written in the change's own transaction, so any replica reads it from ``live_events``.

Three replicas of the whole served application over one PostgreSQL 17: the suite's served application, replica 1
(started for the claim and stopped before anyone reads its stream) and replica 2 (started after it stopped, behind
the same public origin). One test, because a replica stopped in this process takes over the transaction managers the
next test's setup runs in.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import decode
from baton_server.knowledge.application.lessons import LessonService, LessonText
from baton_server.knowledge.domain.lessons import LessonAnchors
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.principal import ALL_SCOPES, OrgRole, Principal, PrincipalKind, Surface
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import Running
from packages.server.tests.mcp.support import http, path_claim
from packages.server.tests.mcp.test_briefing import hook_start
from packages.server.tests.mcp.test_briefing_two_replicas import second_replica

pytestmark = pytest.mark.asyncio(loop_scope="module")

STREAM_SECONDS = 20.0
"""Longer than a keep-alive (15 s): a replay that sends nothing ends the read with a timeout."""


class RolledBackError(Exception):
    """The command failed after its change was written."""


async def a_lesson_rolled_back(application: Running, org: Organization) -> None:
    """Ana's lesson, written through the server's own service and journal in one unit that then fails."""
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

    async def written_then_failed() -> None:
        await lessons.create_lesson(
            ana,
            scope_kind="project",
            project_id=org.project_id,
            initiative_id=None,
            title="Quote the source page",
            kind="mistake",
            severity="medium",
            texts=LessonText(prevention="Quote the page of every figure."),
            anchors=LessonAnchors.of(stack=["Python"]),
        )
        raise RolledBackError

    with pytest.raises(RolledBackError):
        await application.in_unit(org.id, org.member_id, written_then_failed)


async def last_event_id(baton: Any, org: Organization) -> int:
    async with baton.transaction("baton_app", org.id) as connection:
        return int(await connection.fetchval("SELECT coalesce(max(id), 0) FROM live_events WHERE org_id = $1", org.id))


async def position_of(baton: Any, org: Organization, claim: str) -> int:
    """The journal position of the transaction that granted ``claim``."""
    async with baton.transaction("baton_app", org.id) as connection:
        return int(
            await connection.fetchval(
                "SELECT t.position FROM journal_entries e JOIN journal_transactions t "
                "ON t.org_id = e.org_id AND t.txn_id = e.txn_id "
                "WHERE e.org_id = $1 AND e.type = 'claim.granted' AND e.subject_id = $2",
                org.id,
                str(decode(claim, "clm")),
            )
        )


async def stream_until(url: str, token: str, after: int, wanted: Callable[[dict[str, Any]], bool]) -> list[Any]:
    """The events ``GET /v1/stream`` sends after ``Last-Event-ID: after``, read until one is ``wanted``; a stream
    that has not sent it within ``STREAM_SECONDS`` fails the test."""
    frames: list[dict[str, Any]] = []
    async with (
        asyncio.timeout(STREAM_SECONDS),
        http(token, **{"Last-Event-ID": str(after), "Accept": "text/event-stream"}) as client,
        client.stream("GET", f"{url}/v1/stream") as response,
    ):
        assert response.status_code == 200, await response.aread()
        async for line in response.aiter_lines():
            if line.startswith("data:"):
                frames.append(json.loads(line.removeprefix("data:").strip()))
                if wanted(frames[-1]):
                    return frames
    raise AssertionError(f"the stream ended without the event: {frames}")


async def test_a_claim_committed_on_a_replica_that_stopped_reaches_the_reader_from_the_next_with_its_position(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """AC-254: An event is never lost or sent without its change.

    A lesson written and rolled back leaves no event. Ana's claim is committed on replica 1, which stops before any
    reader is sent its event; her stream on replica 2, resumed after the last event she saw, delivers the claim's
    event with the claim's journal position, and no event of the lesson."""
    ana = await issue(organization)
    session = (await hook_start(application, ana, organization))["session"]["id"]
    seen = await last_event_id(baton, organization)
    await a_lesson_rolled_back(application, organization)

    async with second_replica(baton, application) as first, http(ana) as rest:
        granted = await rest.post(
            f"{first}/v1/claims",
            json={**path_claim(organization, "src/api/**"), "session": session},
            headers={"Idempotency-Key": uuid.uuid4().hex},
        )
    assert granted.status_code == 200, granted.text
    claim = granted.json()["claim"]["id"]
    committed_at = await position_of(baton, organization, claim)

    async with second_replica(baton, application) as second:
        frames = await stream_until(second, ana, seen, lambda event: claim in json.dumps(event))

    (event,) = [event for event in frames if claim in json.dumps(event)]
    assert event["type"] == "io.firefly.baton.claim.granted"
    assert event["batonposition"] == committed_at
    assert not [event for event in frames if "lesson" in event["type"]]
    async with baton.transaction("baton_app", organization.id) as connection:
        lessons = await connection.fetchval(
            "SELECT count(*) FROM live_events WHERE org_id = $1 AND id > $2 AND type LIKE 'lesson.%'",
            organization.id,
            seen,
        )
    assert lessons == 0
