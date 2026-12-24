"""An erasure leaves the erased member's name in no member's inbox (ADR 0016, R9.10), through the running server on
PostgreSQL 17: baton words some inbox summaries with the name of the person who acted ("Lea Park broke your claim on
…", "DOC-3 is no longer yours, changed by Lea Park"), and an approved erasure of Lea rewrites her name there to her
pseudonym, in every member's inbox, done or not, while a longer name that only starts like hers stays as it is."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest
from pyfly.cqrs import CommandBus

from baton_protocol.ids import decode
from baton_server.coordination.application.commands import BreakClaim
from baton_server.privacy.application.work import DataRequestWork, Outcome
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_handoff_carry_refusals import coding_session, hold
from packages.server.tests.integration.test_step_approval_follow_up import granted_maintainer, in_console
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    add_member,
    application,
    issue,
    organization,
    port,
)

pytestmark = pytest.mark.asyncio(loop_scope="module")

REASON = "Ana is out today and the German sizing is due at noon, so I finish the figures"
GONE = "former member 1"
HANDED = "DOC-3 is no longer yours, changed by Lea Park"
OTHER = "DOC-4 is no longer yours, changed by Lea Parker"
LONG = ("Lea Park asked for " + "the EU fee benchmarks, " * 13)[:300]


async def notice(baton: Any, org: Organization, member_id: uuid.UUID, summary: str, *, done: bool = False) -> None:
    """An inbox notice baton worded with a person's name, as the work context words a change of who does an item."""
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.inbox_items (org_id, id, member_id, kind, ref_type, ref_id, summary, done_at) "
            "VALUES ($1, $2, $3, 'notice', 'item', 'DOC-3', $4, CASE WHEN $5 THEN now() END)",
            org.id,
            uuid.uuid4(),
            member_id,
            summary,
            done,
        )


async def summaries(baton: Any, org: Organization) -> list[tuple[uuid.UUID, str]]:
    """Every inbox summary of the organization, with whose inbox holds it, in the order they were written."""
    async with baton.transaction("baton_app", org.id) as connection:
        rows = await connection.fetch(
            "SELECT member_id, summary FROM baton.inbox_items WHERE org_id = $1 ORDER BY created_at, id", org.id
        )
    return [(row["member_id"], row["summary"]) for row in rows]


async def test_an_erasure_rewrites_her_name_to_her_pseudonym_in_every_members_inbox_summary(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """Lea Park breaks Ana's claim on the German market sizing; Ben's inbox holds "DOC-3 is no longer yours, changed
    by Lea Park", done, a notice of 300 characters that starts with her name, and a notice naming Lea Parker, another
    person. Lea is deactivated and her approved erasure runs: no summary names Lea Park any more, each names
    "former member 1" where it named her, the long one is cut back to 300 characters, and the one naming Lea Parker
    is as it was."""
    lea = await add_member(baton, organization, "Lea Park")
    ben = await add_member(baton, organization, "Ben")
    await granted_maintainer(baton, organization, lea.member_id)
    ana = await issue(organization)
    session = await coding_session(application, ana, organization)
    held = await hold(application, ana, session, organization, "report/market-sizing/germany.md")
    breaking = BreakClaim(in_console(organization, lea.member_id), decode(held["id"], "clm"), REASON, True)
    bus = application.bean(CommandBus)
    await application.in_unit(organization.id, lea.member_id, lambda: bus.send(breaking))
    for summary, done in ((HANDED, True), (LONG, False), (OTHER, False)):
        await notice(baton, organization, ben.member_id, summary, done=done)
    [(_, broke)] = [(member, s) for member, s in await summaries(baton, organization) if s.endswith("germany.md")]
    assert broke.startswith("Lea Park broke your claim on")

    request = uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE baton.members SET status = 'deactivated' WHERE org_id = $1 AND id = $2",
            organization.id,
            lea.member_id,
        )
        await connection.execute(
            "INSERT INTO baton.data_requests (org_id, id, kind, member_id, requested_by_member_id, state, "
            "approved_by_member_id, due_at) VALUES ($1, $2, 'erasure', $3, $3, 'approved', $4, now())",
            organization.id,
            request,
            lea.member_id,
            organization.member_id,
        )
    work = application.bean(DataRequestWork)
    outcome = await application.in_unit(organization.id, None, lambda: work.process(organization.id, request))

    assert outcome is Outcome.ERASED
    assert await summaries(baton, organization) == [
        (organization.member_id, broke.replace("Lea Park", GONE)),
        (ben.member_id, HANDED.replace("Lea Park", GONE)),
        (ben.member_id, LONG.replace("Lea Park", GONE)[:300]),
        (ben.member_id, OTHER),
    ]
