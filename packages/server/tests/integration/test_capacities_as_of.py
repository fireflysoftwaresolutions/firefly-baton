"""Identity reads a person's capacity and each of their agents' as of a journal position (ADR 0036) on PostgreSQL 17,
through the served application: what a stale distribution's 412 compares the fresh preview's candidates with
(R55.4)."""

from __future__ import annotations

from typing import Any

import pytest
from pyfly.data.transaction import Isolation, Propagation, TransactionTemplate

from baton_server.identity.application.api import IdentityApi
from baton_server.journal.application.api import Journal
from packages.server.tests.integration.conftest import Organization, journal_unit
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    add_member,
    application,
    organization,
    port,
)

pytestmark = pytest.mark.asyncio(loop_scope="module")


async def test_capacities_read_as_they_stood_at_the_preview_position(
    baton: Any,
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
) -> None:
    """At the moment read, Ana has capacity 3 and her agent 4; after it she lowers her agent to 1 and herself to 2,
    and Lea joins: as of the moment Ana and her agent read 3 and 4, and Lea, who did not exist then, is absent."""
    org = organization
    journal, identity = application.bean(Journal), application.bean(IdentityApi)
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute("UPDATE members SET capacity = 3 WHERE org_id = $1 AND id = $2", org.id, org.member_id)
        await connection.execute("UPDATE agents SET capacity = 4 WHERE org_id = $1 AND id = $2", org.id, org.agent_id)
        position = await journal_unit(connection, org.id)
    assert position is not None
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute("UPDATE agents SET capacity = 1 WHERE org_id = $1 AND id = $2", org.id, org.agent_id)
        await connection.execute("UPDATE members SET capacity = 2 WHERE org_id = $1 AND id = $2", org.id, org.member_id)
        await journal_unit(connection, org.id)
    lea = await add_member(baton, org, "Lea")

    async def read_then() -> dict[Any, int]:
        moment = await journal.resolve_as_of(org.id, position)
        return await identity.capacities_as_of(org.id, [org.member_id, lea.member_id], moment=moment)

    async def then() -> dict[Any, int]:
        snapshot = TransactionTemplate(
            propagation=Propagation.REQUIRES_NEW, isolation=Isolation.REPEATABLE_READ, read_only=True
        )
        return await snapshot.execute(read_then)

    async def now() -> dict[Any, int]:
        members = await identity.work_facts(org.id, [org.member_id])
        agents = await identity.agents(org.id, [org.agent_id])
        return {org.member_id: members[org.member_id].capacity, org.agent_id: agents[org.agent_id].capacity}

    assert await application.in_unit(org.id, None, then) == {org.member_id: 3, org.agent_id: 4}
    assert await application.in_unit(org.id, None, now) == {org.member_id: 2, org.agent_id: 1}
