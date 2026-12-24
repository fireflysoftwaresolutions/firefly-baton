"""A trace edge between two projects belongs to the project of the work it points to (R34.7, D463), through the
running server on PostgreSQL 17: Raj works in Payments, the organization's project, and in the market study, a
project of its own team's visibility, through a contributor grant. From his session in Payments his agent records an
activity on the study's item "Pricing page copy". Lea, of the study's team, walks the trace from the item down to
its activities (R34.2) and reaches it; Tom, who works in Payments only, walks from Raj's session and never sees it.
An activity the import journals naming a work item id baton does not hold gets no edge to any item.
"""

from __future__ import annotations

import secrets
import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.events import ChainRef, EntryDraft
from baton_server.shared.kernel.ids import uuid7
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_trace_edges import (
    field_project,
    links,
    project_session,
    rest_trace,
    structured,
    touched,
)
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    add_member,
    application,
    issue,
    organization,
    port,
)
from packages.server.tests.mcp.support import connected

pytestmark = pytest.mark.asyncio(loop_scope="module")


async def study_item(baton: Any, org: Organization, project: uuid.UUID) -> str:
    """The study's open item "Pricing page copy"; answers its human id."""
    human_id = f"T-{secrets.token_hex(6)}"
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.work_items (org_id, id, human_id, project_id, type, title, state) "
            "VALUES ($1, $2, $3, $4, 'task', 'Pricing page copy', 'ready')",
            org.id,
            uuid.uuid4(),
            human_id,
            project,
        )
    return human_id


async def granted(baton: Any, org: Organization, project: uuid.UUID, member: uuid.UUID) -> None:
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO project_grants (org_id, project_id, member_id, role, granted_by) "
            "VALUES ($1, $2, $3, 'contributor', $4)",
            org.id,
            project,
            member,
            org.member_id,
        )


async def activity_edges(baton: Any, org: Organization, activity: str) -> dict[tuple[str, str], uuid.UUID]:
    """Each edge from the activity, by relation and the type of its end, with the project it is filed under."""
    async with baton.transaction("baton_app", org.id) as connection:
        rows = await connection.fetch(
            "SELECT relation, to_type, project_id FROM trace_edges WHERE org_id = $1 AND from_type = 'activity' "
            "AND from_id = $2",
            org.id,
            activity,
        )
    return {(row["relation"], row["to_type"]): row["project_id"] for row in rows}


async def test_an_activity_from_payments_on_the_studys_item_is_the_studys_edge_seen_by_its_readers_only(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """AC-424: Raj's activity, recorded from his session in Payments on the study's "Pricing page copy", files both
    its edges under the study. Lea walks from the item to its activities and reaches it; Tom walks from Raj's session
    and sees nothing of the study, while Ana, an admin who sees both projects, reaches the activity by the same walk; an
    imported activity naming an item id baton does not hold has no edge to any item."""
    raj, tom, lea = [await add_member(baton, organization, name) for name in ("Raj", "Tom", "Lea")]
    study = await field_project(baton, organization, lea)  # Raj and Tom work in Payments, the organization's project
    await granted(baton, organization, study, raj.member_id)
    item = await study_item(baton, organization, study)
    rajs = await issue(organization, member=raj)
    session = await project_session(application, rajs, organization)
    async with connected(application.url, rajs, "2026-07-28") as client:
        activity = (
            await structured(
                client, "baton_activity_start", {"session": session, "item": item, "title": "Write the copy"}
            )
        )["id"]

    unknown = uuid7()
    imported = EntryDraft(
        "activity.started",
        "activity",
        unknown,
        {"item": str(uuid.uuid4()), "step": None, "state": "running", "outcome": None, "active_ms": 0},
    )
    from_raj = Attribution(
        organization.id, TrustLevel.IMPORTED, member_id=raj.member_id, agent_id=raj.agent_id, device_id=raj.device_id
    )
    journal = application.bean(Journal)
    await application.in_unit(
        organization.id,
        raj.member_id,
        lambda: journal.record(
            organization.id,
            ChainRef.project(organization.project_id),
            [imported],
            from_raj,
            project_id=organization.project_id,
        ),
    )

    edges = await activity_edges(baton, organization, activity)
    assert edges == {("used", "item"): study, ("wasAssociatedWith", "agent"): study}
    used = (f"activity:{activity}", "used", f"item:{item}")
    # From an item, its activities are down the trace (R34.2): the walk the criterion calls Lea's walk from the item.
    from_item = await rest_trace(application.url, await issue(organization, member=lea), f"item:{item}", "down", 1)
    assert used in links(from_item)
    session_node = f"session:{session}"
    toms = await rest_trace(application.url, await issue(organization, member=tom), session_node, "both", 3)
    anas = await rest_trace(application.url, await issue(organization), session_node, "both", 3)
    assert f"activity:{activity}" in touched(anas)  # the walk reaches it for a reader of both projects
    assert not touched(toms) & {f"activity:{activity}", f"item:{item}"}
    assert toms["edges"], "Tom still reaches Raj's agent in Payments"
    assert [kind for _, kind in await activity_edges(baton, organization, encode("act", unknown))] == ["agent"]
