"""Starting an activity starts its work item (R2.7, the Activity state machine's Start): an item that is ready or
in the backlog moves to in progress under the starter's lock, as a start of the item does, when the member can take
the lock."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_server.execution.application.runs import RunService
from baton_server.identity.application.authentication import Authenticator
from baton_server.identity.domain.tokens import AGENT_SCOPES
from baton_server.shared.kernel.principal import Scope
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_execution_heartbeat import started
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    application,
    issue,
    organization,
    port,
)

pytestmark = pytest.mark.asyncio(loop_scope="module")


async def test_starting_an_activity_in_a_ready_item_starts_the_item_under_the_starters_lock(
    baton: Any,
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
) -> None:
    """AC-6: Starting an activity starts its work item: T-1 is ready and nobody holds its lock; Ben's session starts
    an activity in T-1; T-1 is in progress with its lock held by Ben, and the journal has one entry for the activity
    and one for T-1's start."""
    org = organization
    token = await issue(org)
    session_id = await started(application, org, token, project=org.project_id)
    item_id = uuid.uuid4()
    human_id = f"T-{item_id.hex[:12]}"
    async with baton.transaction("baton_app", org.id) as connection:
        # Ben works in the project: its team is his.
        await connection.execute(
            "INSERT INTO team_members (org_id, team_id, member_id, role) VALUES ($1, $2, $3, 'member')",
            org.id,
            org.team_id,
            org.member_id,
        )
        await connection.execute(
            "INSERT INTO work_items (org_id, id, human_id, type, project_id, title, state) "
            "VALUES ($1, $2, $3, 'task', $4, 'Round refunds half up', 'ready')",
            org.id,
            item_id,
            human_id,
            org.project_id,
        )
    principal = await application.bean(Authenticator).authenticate_bearer(token, "req-ac6")
    runs = application.bean(RunService)
    activity = await application.in_unit(
        org.id,
        org.member_id,
        lambda: runs.start_activity(principal, item=human_id, title="Write tests", session_id=session_id),
    )
    async with baton.transaction("baton_app", org.id) as connection:
        state = await connection.fetchval("SELECT state FROM work_items WHERE id = $1", item_id)
        holders = await connection.fetch(
            "SELECT holder_member_id FROM claims WHERE item_id = $1 AND kind = 'item' AND state = 'granted'", item_id
        )
        item_entries = await connection.fetchval(
            "SELECT count(*) FROM journal_entries WHERE subject_id = $1 AND type = 'item.transitioned'", str(item_id)
        )
        activity_entries = await connection.fetchval(
            "SELECT count(*) FROM journal_entries WHERE subject_id = $1 AND type = 'activity.started'", str(activity.id)
        )
    assert (state, [row["holder_member_id"] for row in holders]) == ("in_progress", [org.member_id])
    assert (activity_entries, item_entries) == (1, 1)


async def test_an_activity_started_with_a_token_without_the_work_scope_starts_and_leaves_its_item_ready(
    baton: Any,
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
) -> None:
    """A token that may not change work items still starts its activity: T-2 is ready; Ben's session, whose token
    lacks the work scope, starts an activity in T-2; the activity is journaled, and T-2 stays ready with no lock."""
    org = organization
    token = await issue(org, scopes=AGENT_SCOPES - {Scope.WORK})
    session_id = await started(application, org, token, project=org.project_id)
    item_id = uuid.uuid4()
    human_id = f"T-{item_id.hex[:12]}"
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO team_members (org_id, team_id, member_id, role) VALUES ($1, $2, $3, 'member') "
            "ON CONFLICT DO NOTHING",
            org.id,
            org.team_id,
            org.member_id,
        )
        await connection.execute(
            "INSERT INTO work_items (org_id, id, human_id, type, project_id, title, state) "
            "VALUES ($1, $2, $3, 'task', $4, 'Show rounded refunds', 'ready')",
            org.id,
            item_id,
            human_id,
            org.project_id,
        )
    principal = await application.bean(Authenticator).authenticate_bearer(token, "req-no-work")
    runs = application.bean(RunService)

    activity = await application.in_unit(
        org.id,
        org.member_id,
        lambda: runs.start_activity(principal, item=human_id, title="Read the refund tests", session_id=session_id),
    )

    async with baton.transaction("baton_app", org.id) as connection:
        state = await connection.fetchval("SELECT state FROM work_items WHERE id = $1", item_id)
        locks = await connection.fetchval(
            "SELECT count(*) FROM claims WHERE item_id = $1 AND kind = 'item' AND state = 'granted'", item_id
        )
        activity_entries = await connection.fetchval(
            "SELECT count(*) FROM journal_entries WHERE subject_id = $1 AND type = 'activity.started'", str(activity.id)
        )
    assert (state, locks, activity_entries) == ("ready", 0, 1)
