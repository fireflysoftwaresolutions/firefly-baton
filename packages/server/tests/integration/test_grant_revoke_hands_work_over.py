"""Revoking a grant hands the work over (R2.13, D201, D205, D214, D218), through the running server on PostgreSQL
17: Raj works in the study through a contributor grant only. He is responsible for F-21 under his lock, holds the
running step "update the page" of Lea's run U-8, and has asked to take Cara's item. Omar, a maintainer, deletes the
grant; Lea, who maintains the project too, reads the revoke's preview and revokes it, naming Cara and keeping Raj
a viewer. Both act in the console.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest
from pyfly.cqrs import CommandBus, QueryBus
from pyfly.cqrs.exceptions import CommandProcessingException

from baton_protocol.ids import encode
from baton_server.portfolio.application.commands import (
    DeleteProjectGrant,
    PreviewProjectGrantRevoke,
    RevokeProjectGrant,
)
from baton_server.shared.kernel.errors import Conflict
from baton_server.work.application.commands import TakeItem
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_plans_teams_backfill import text_in
from packages.server.tests.integration.test_step_approval_follow_up import granted_maintainer, in_console
from packages.server.tests.integration.test_trace_edges import locked_item
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Member,
    Running,
    add_member,
    application,
    issue,
    organization,
    port,
)

pytestmark = pytest.mark.asyncio(loop_scope="module")

REASON = "The pricing page work is done"


async def contributor_by_grant_only(baton: Any, org: Organization, member: Member) -> None:
    """``member`` leaves the owning team and works in the project through a contributor grant only."""
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "DELETE FROM team_members WHERE org_id = $1 AND team_id = $2 AND member_id = $3",
            org.id,
            org.team_id,
            member.member_id,
        )
        await connection.execute(
            "INSERT INTO project_grants (org_id, project_id, member_id, role, granted_by) "
            "VALUES ($1, $2, $3, 'contributor', $4)",
            org.id,
            org.project_id,
            member.member_id,
            org.member_id,
        )


async def leas_run_with_rajs_step(baton: Any, org: Organization, lea: Member, raj: Member) -> uuid.UUID:
    """Lea's run U-8, started in a session of hers, whose running step "update the page" Raj holds; answers it."""
    session, run, step = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.sessions (org_id, id, member_id, agent_id, device_id, project_id, host_kind, liveness, "
            "trust, lease_end) VALUES ($1, $2, $3, $4, $5, $6, 'claude-code', 'heartbeat', 'device_hook', "
            "now() + interval '1 hour')",
            org.id,
            session,
            lea.member_id,
            lea.agent_id,
            lea.device_id,
            org.project_id,
        )
        await connection.execute(
            "INSERT INTO baton.progress_runs (org_id, id, session_id, owner_member_id, project_id, goal_text_id) "
            "VALUES ($1, $2, $3, $4, $5, $6)",
            org.id,
            run,
            session,
            lea.member_id,
            org.project_id,
            await text_in(connection, org, "Ship the pricing page"),
        )
        await connection.execute(
            "INSERT INTO baton.run_steps (org_id, id, run_id, number, name, state, assignee_member_id, started_at) "
            "VALUES ($1, $2, $3, 1, 'update the page', 'running', $4, now())",
            org.id,
            step,
            run,
            raj.member_id,
        )
    return step


async def caras_ready_item(baton: Any, org: Organization, cara: Member) -> uuid.UUID:
    """An item Cara is responsible for and has not started: Raj may ask to take it."""
    item = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.work_items (org_id, id, human_id, project_id, type, title, state, assignee_member_id) "
            "VALUES ($1, $2, $3, $4, 'task', 'Pricing page copy', 'ready', $5)",
            org.id,
            item,
            f"T-{item.hex[:12]}",
            org.project_id,
            cara.member_id,
        )
    return item


async def stored(baton: Any, org: Organization, raj: Member, step: uuid.UUID) -> dict[str, Any]:
    """What the revoke changes: Raj's grant, the step's holder, the take requests' states and the handoffs."""
    async with baton.transaction("baton_app", org.id) as connection:
        grant = await connection.fetchval(
            "SELECT role FROM project_grants WHERE org_id = $1 AND project_id = $2 AND member_id = $3",
            org.id,
            org.project_id,
            raj.member_id,
        )
        holder = await connection.fetchval(
            "SELECT assignee_member_id FROM baton.run_steps WHERE org_id = $1 AND id = $2", org.id, step
        )
        takes = await connection.fetch(
            "SELECT state FROM requests WHERE org_id = $1 AND kind = 'take' AND from_member_id = $2",
            org.id,
            raj.member_id,
        )
        handoffs = await connection.fetch(
            "SELECT h.receiver_member_id, i.kind, i.ref_id, h.id FROM handoffs h LEFT JOIN handoff_items i "
            "ON i.org_id = h.org_id AND i.handoff_id = h.id WHERE h.org_id = $1 ORDER BY i.kind",
            org.id,
        )
    return {
        "grant": grant,
        "holder": holder,
        "takes": sorted(row["state"] for row in takes),
        "handoffs": [tuple(row) for row in handoffs],
    }


async def test_a_delete_with_work_in_flight_changes_nothing_and_the_revoke_hands_it_all_to_cara(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """AC-358: Omar's delete of Raj's grant answers 409 work-in-flight naming F-21 and the step, and changes nothing.
    Lea's revoke preview lists F-21 with its lock, the step and the take request; once she revokes naming Cara and
    keeping Raj as a viewer, one handoff to Cara carries F-21, the step is Cara's, the take request is withdrawn,
    and Raj is a viewer of the project."""
    raj, lea, omar, cara = [await add_member(baton, organization, name) for name in ("Raj", "Lea", "Omar", "Cara")]
    await contributor_by_grant_only(baton, organization, raj)
    for maintainer in (lea, omar):
        await granted_maintainer(baton, organization, maintainer.member_id)
    item, f21 = await locked_item(baton, organization, organization.project_id, raj)
    step = await leas_run_with_rajs_step(baton, organization, lea, raj)
    carass = await caras_ready_item(baton, organization, cara)
    commands, queries = application.bean(CommandBus), application.bean(QueryBus)
    taking = TakeItem(in_console(organization, raj.member_id), f"T-{carass.hex[:12]}")
    await application.in_unit(organization.id, raj.member_id, lambda: commands.send(taking))
    before = await stored(baton, organization, raj, step)
    project = organization.project_id

    deleting = DeleteProjectGrant(in_console(organization, omar.member_id), project, raj.member_id)
    with pytest.raises(CommandProcessingException) as failed:
        await application.in_unit(organization.id, omar.member_id, lambda: commands.send(deleting))
    refused = failed.value.__cause__
    assert isinstance(refused, Conflict), failed.value
    after_delete = await stored(baton, organization, raj, step)
    previewing = PreviewProjectGrantRevoke(in_console(organization, lea.member_id), project, raj.member_id)
    preview = await application.in_unit(organization.id, lea.member_id, lambda: queries.query(previewing))
    revoking = RevokeProjectGrant(
        in_console(organization, lea.member_id), project, raj.member_id, REASON, cara.member_id, keep_viewer=True
    )
    await application.in_unit(organization.id, lea.member_id, lambda: commands.send(revoking))
    after = await stored(baton, organization, raj, step)

    assert refused.slug == "work-in-flight"
    blocking = str(refused.extensions)
    assert f21 in blocking
    assert encode("stp", step) in blocking
    assert after_delete == before
    assert before["takes"] == ["open"]
    [person] = preview["people"]
    assert (person["items"], person["locks"]) == ([f21], [f21])
    assert person["running_steps"] == [encode("stp", step)]
    assert len(person["take_requests"]) == 1
    assert after["grant"] == "viewer"
    assert after["holder"] == cara.member_id
    assert after["takes"] == ["withdrawn"]
    assert {(row[0], row[3]) for row in after["handoffs"]} == {(cara.member_id, after["handoffs"][0][3])}  # one, Cara's
    assert ("item", item) in {(row[1], row[2]) for row in after["handoffs"]}
