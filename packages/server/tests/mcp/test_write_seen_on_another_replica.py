"""A cache never hides a write from its writer (R53.4, ADR 0038), on two replicas of the whole served application over
one PostgreSQL 17: replica 1 is the suite's served application, replica 2 a second one on the same database behind the
same public origin. What replica 1 acknowledged to Ana is in her next read on replica 2: her claim, which no replica
caches, and a lesson of her project, whose recall set is the one mutable cache a replica keeps. One test, because a
replica stopped in this process takes over the transaction managers the next test's setup runs in.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import Running
from packages.server.tests.mcp.support import http, path_claim
from packages.server.tests.mcp.test_briefing import hook_start
from packages.server.tests.mcp.test_briefing_two_replicas import second_replica

pytestmark = pytest.mark.asyncio(loop_scope="module")


def lesson_of(org: Organization) -> dict[str, Any]:
    """A lesson of the project anchored on its stack, which every briefing of the project matches."""
    return {
        "scope": {"kind": "project", "project": encode("prj", org.project_id)},
        "title": "Pin the sample date",
        "kind": "research",
        "severity": "medium",
        "prevention": "Pin the sample date before you compare two survey waves.",
        "anchors": {"stack": ["Python"]},
    }


async def test_a_claim_and_a_lesson_replica_1_acknowledged_are_in_anas_next_reads_on_replica_2(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """AC-257: Ana's session claims ``src/a.py`` through replica 1, and the check ``baton who src/a.py`` sends to
    replica 2 names her claim, with the position replica 1 answered and without it. Replica 2 has read her briefing
    and kept the project's lessons, none yet; she records a lesson through replica 1, and her next briefing on
    replica 2 shows it."""
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute("UPDATE projects SET stack = ARRAY['python'] WHERE id = $1", organization.project_id)
    ana = await issue(organization)
    session = (await hook_start(application, ana, organization))["session"]["id"]
    who = {"source": encode("src", organization.source_id), "paths": ["src/a.py"]}
    async with second_replica(baton, application) as replica_2, http(ana) as rest:
        free = await rest.post(f"{replica_2}/v1/checks", json=who, headers={"Idempotency-Key": uuid.uuid4().hex})
        granted = await rest.post(
            f"{application.url}/v1/claims",
            json={**path_claim(organization, "src/a.py"), "session": session},
            headers={"Idempotency-Key": uuid.uuid4().hex},
        )
        position = granted.headers.get("Baton-Journal-Position", "")
        named = await rest.post(
            f"{replica_2}/v1/checks",
            json=who,
            headers={"Idempotency-Key": uuid.uuid4().hex, "Baton-Min-Position": position},
        )
        plain = await rest.post(f"{replica_2}/v1/checks", json=who, headers={"Idempotency-Key": uuid.uuid4().hex})
        before = await rest.get(f"{replica_2}/v1/sessions/{session}/briefing")
        created = await rest.post(
            f"{application.url}/v1/lessons", json=lesson_of(organization), headers={"Idempotency-Key": uuid.uuid4().hex}
        )
        after = await rest.get(f"{replica_2}/v1/sessions/{session}/briefing")

    assert [free.status_code, granted.status_code, named.status_code, plain.status_code] == [200] * 4, granted.text
    claim = granted.json()["claim"]["id"]
    assert claim not in free.text
    assert claim in named.text
    assert claim in plain.text
    assert before.status_code == 200, before.text
    assert before.json()["lessons"] == []
    assert created.status_code == 201, created.text
    assert after.status_code == 200, after.text
    assert [shown["lesson"] for shown in after.json()["lessons"]] == [created.json()["id"]]
