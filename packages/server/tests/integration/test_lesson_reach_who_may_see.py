"""Whom an import's confirmed lessons reach (R32.13, D98), through the whole served application on PostgreSQL 17.

The organization's people are Ana, Ben, Lea, Cara and Ida, an auditor. Ledger has team visibility; its team is Ana
and Ben, and Lea is granted contributor on it. The lessons of Ana's import all belong to Ledger, so the reach counts
the people who may see Ledger and Ana, who imports them: never Cara, who may not see it, nor Ida, an auditor.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_server.identity.application.authentication import Authenticator
from baton_server.integration.devkit.gateways import ContextImports
from baton_server.integration.devkit.ports import Audience, Scope
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    add_member,
    application,
    issue,
    organization,
    port,
)

pytestmark = pytest.mark.asyncio(loop_scope="module")


async def ledger_with_team_visibility(baton: Any, org: Organization) -> uuid.UUID:
    """Ledger, owned by a team of Ana and Ben, seen by its team only; Lea a contributor on it, Ida an auditor, and
    Ana a member like the others (the suite's organization makes her its admin)."""
    ben = await add_member(baton, org, "Ben Okafor")
    lea = await add_member(baton, org, "Lea Park")
    await add_member(baton, org, "Cara Lind")
    ida = await add_member(baton, org, "Ida Berg")
    team, ledger = uuid.uuid4(), uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        for member, role in ((org.member_id, "member"), (ida.member_id, "auditor")):
            await connection.execute(
                "UPDATE members SET org_role = $3 WHERE org_id = $1 AND id = $2", org.id, member, role
            )
        await connection.execute("INSERT INTO teams (org_id, id, name) VALUES ($1, $2, 'Ledger team')", org.id, team)
        for member in (org.member_id, ben.member_id):
            await connection.execute(
                "INSERT INTO team_members (org_id, team_id, member_id, role) VALUES ($1, $2, $3, 'member')",
                org.id,
                team,
                member,
            )
        await connection.execute(
            "INSERT INTO projects (org_id, id, key, name, team_id, visibility) "
            "VALUES ($1, $2, $3, 'Ledger', $4, 'team')",
            org.id,
            ledger,
            f"{org.slug}/ledger",
            team,
        )
        await connection.execute(
            "INSERT INTO project_grants (org_id, project_id, member_id, role, granted_by) "
            "VALUES ($1, $2, $3, 'contributor', $4)",
            org.id,
            ledger,
            lea.member_id,
            org.member_id,
        )
    return ledger


async def test_the_reach_of_lessons_in_a_team_project_counts_its_team_its_grant_and_the_importer_only(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """AC-263 (the count the dry run reports): 3 people, Ledger named, not the whole organization; Cara and Ida left
    out. The command line's sentence for this answer is in packages/cli/tests/test_import_command.py."""
    ledger = await ledger_with_team_visibility(baton, organization)
    token = await issue(organization)
    ana = await application.bean(Authenticator).authenticate_bearer(token, "req-lesson-reach")
    imports = application.bean(ContextImports)

    reach = await application.in_unit(
        organization.id, ana.member_id, lambda: imports.lesson_audience(ana, [Scope(project_id=ledger)])
    )

    assert reach == Audience(3, ("Ledger",), False)
