"""A briefing renders byte for byte the same from the same stored data at the same journal position (R50.6), on two
replicas of the whole served application over one PostgreSQL 17: replica 1 is the suite's served application, replica
2 a second one on the same database behind the same public origin, as a deployment runs them. Ana's session, Ben's
live session with his claim, and four lessons of the project only a fixed rule orders are read from each with nothing
written in between.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

import pytest
from pyfly.core import PyFlyApplication

from baton_protocol.ids import encode
from baton_server.app import BatonApplication, configuration_path, create_application
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import Running, add_member, environment
from packages.server.tests.mcp.support import MODERN, connected, free_port, http, path_claim, serving, text_of
from packages.server.tests.mcp.test_briefing import hook_start

pytestmark = pytest.mark.asyncio(loop_scope="module")


@asynccontextmanager
async def second_replica(baton: Any, application: Running) -> AsyncIterator[str]:
    """Another replica of the server on the same database, behind the first one's public origin: its own URL. The
    test's own writes through the first replica's beans come before it starts, and nothing after it stops: a replica
    started or stopped in this process takes over the transaction managers those beans run in."""
    values = {
        "PYFLY_PROFILES_ACTIVE": "test",
        "PYFLY_DATA_RELATIONAL_URL": baton.url("baton_app", driver="asyncpg"),
        "PYFLY_BATON_PUBLIC_URL": application.url,
    }
    with environment(values):
        pyfly = PyFlyApplication(BatonApplication, config_path=configuration_path())
        served = serving(create_application(pyfly), free_port())
        url = await served.__aenter__()
    try:
        yield url
    finally:
        await served.__aexit__(None, None, None)


async def claimed(application: Running, token: str, session: str, org: Organization, path: str) -> None:
    async with connected(application.url, token, MODERN) as client:
        held = await client.call_tool("baton_claim", {**path_claim(org, path), "session": session})
    assert not held.is_error, text_of(held)


async def tied_lessons(application: Running, token: str, baton: Any, org: Organization) -> list[str]:
    """Four lessons of the project as alike as lessons get (one severity, one occurrence, one day, one anchor on the
    project's stack), which every briefing of the project matches: their human ids. Only a fixed rule orders them."""
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute("UPDATE projects SET stack = ARRAY['python'] WHERE id = $1", org.project_id)
    recorded: list[str] = []
    async with http(token) as rest:
        for title in ("Pin the sample date", "Quote the page", "Name the survey wave", "Keep the currency"):
            created = await rest.post(
                f"{application.url}/v1/lessons",
                json={
                    "scope": {"kind": "project", "project": encode("prj", org.project_id)},
                    "title": title,
                    "kind": "research",
                    "severity": "medium",
                    "prevention": f"{title} in every finding.",
                    "anchors": {"stack": ["Python"]},
                },
                headers={"Idempotency-Key": uuid.uuid4().hex},
            )
            assert created.status_code == 201, created.text
            recorded.append(created.json()["id"])
    return recorded


async def test_anas_briefing_read_on_two_replicas_at_one_position_is_the_same_text_byte_for_byte(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """AC-230: both reads answer the same journal position and the same briefing, its text byte for byte."""
    ana = await issue(organization)
    session = (await hook_start(application, ana, organization))["session"]["id"]
    await claimed(application, ana, session, organization, "docs/fees/germany.md")
    ben = await add_member(baton, organization, "Ben Okafor")
    bens = await issue(organization, member=ben)
    others = (await hook_start(application, bens, organization))["session"]["id"]
    await claimed(application, bens, others, organization, "docs/fees/france.md")
    lessons = await tied_lessons(application, ana, baton, organization)

    async with second_replica(baton, application) as replica_2, http(ana) as rest:
        first = await rest.get(f"{application.url}/v1/sessions/{session}/briefing")
        second = await rest.get(f"{replica_2}/v1/sessions/{session}/briefing")

    assert [first.status_code, second.status_code] == [200, 200], first.text
    assert first.headers["Baton-Journal-Position"] == second.headers["Baton-Journal-Position"]
    text = first.json()["text"]
    assert "Ben Okafor's claude-code on main" in text
    assert sum(lesson in text for lesson in lessons) == 3  # a briefing shows three lessons
    assert second.json()["text"].encode() == text.encode()
