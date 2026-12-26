"""``claim.met`` through the whole server on PostgreSQL 17 (contracts/events.md, contention; D830): Ben's session
checks a path Ana's session holds, with ``baton_check``, whose query runs read-only; the meeting is journaled on
Ana's claim, as Ben's session, in a unit of its own after the check, under the organization's row-level security."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import decode, encode
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import Running, add_member
from packages.server.tests.mcp.support import connected, path_claim, text_of

pytestmark = pytest.mark.asyncio(loop_scope="module")


async def test_a_check_that_meets_another_sessions_claim_journals_claim_met_as_the_checker(
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
    baton: Any,
) -> None:
    ana = await issue(organization)
    ana_session = encode("ses", await start_session(ana, organization))
    ben = await issue(organization, member=await add_member(baton, organization, "Ben"))
    ben_session = await start_session(ben, organization)
    async with connected(application.url, ana, "2026-07-28") as client:
        held = await client.call_tool("baton_claim", {**path_claim(organization, "api/**"), "session": ana_session})
    claim_id = decode(str((held.structured_content or {})["claim"]["id"]), "clm")
    checked = {"paths": ["api/routes.py"], "project": encode("prj", organization.project_id)}
    async with connected(application.url, ben, "2026-07-28") as client:
        answer = await client.call_tool("baton_check", {**checked, "session": encode("ses", ben_session)})
    assert not answer.is_error, text_of(answer)
    async with baton.transaction("baton_app", organization.id) as connection:
        rows = await connection.fetch(
            "SELECT payload->>'by_session' AS by_session, payload->>'path' AS path, session_id FROM journal_entries "
            "WHERE org_id = $1 AND type = 'claim.met' AND subject_id = $2",
            organization.id,
            str(claim_id),
        )
    assert [(row["by_session"], row["path"], row["session_id"]) for row in rows] == [
        (str(ben_session), "api/routes.py", ben_session)
    ]
