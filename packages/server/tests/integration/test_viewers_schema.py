"""Rules revision 0042 gives the schema (ADR 0048), whatever code writes the rows: viewer is a project grant's, a team
membership's and an invitation's role, nothing else new is; a grant keeps the reason of its latest change in
``texts``, in its history too; and the widened checks are validated, so every row the tables hold follows them.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import re
import uuid
from typing import Any

import asyncpg
import pytest


async def a_member(connection: Any, org: Any) -> uuid.UUID:
    member = uuid.uuid4()
    await connection.execute(
        "INSERT INTO baton.members (org_id, id, kind, status, org_role, display_name) "
        "VALUES ($1, $2, 'person', 'active', 'member', 'Marta Ruiz')",
        org.id,
        member,
    )
    return member


async def a_reason(connection: Any, org: Any, body: str) -> uuid.UUID:
    text_id = uuid.uuid4()
    await connection.execute(
        "INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment) "
        "VALUES ($1, $2, 'reason', $3, $4, $5, $6)",
        org.id,
        text_id,
        org.member_id,
        body,
        b"r" * 16,
        hashlib.sha256(body.encode()).digest(),
    )
    return text_id


async def test_viewer_is_a_grants_a_team_members_and_an_invitations_role(baton: Any, organization: Any) -> None:
    async with baton.transaction("baton_app", organization.id) as connection:
        member = await a_member(connection, organization)
        await connection.execute(
            "INSERT INTO baton.project_grants (org_id, project_id, member_id, role, granted_by) "
            "VALUES ($1, $2, $3, 'viewer', $4)",
            organization.id,
            organization.project_id,
            member,
            organization.member_id,
        )
        await connection.execute(
            "INSERT INTO baton.team_members (org_id, team_id, member_id, role) VALUES ($1, $2, $3, 'viewer')",
            organization.id,
            organization.team_id,
            member,
        )
        await connection.execute(
            "INSERT INTO baton.invitations (org_id, id, email, team_id, team_role, invited_by, expires_at) "
            "VALUES ($1, $2, 'lucia@example.org', $3, 'viewer', $4, $5)",
            organization.id,
            uuid.uuid4(),
            organization.team_id,
            organization.member_id,
            dt.datetime.now(dt.UTC) + dt.timedelta(days=7),
        )
    async with baton.connect() as connection:
        roles = await connection.fetch(
            "SELECT 'grant' AS what, role FROM baton.project_grants WHERE org_id = $1 AND member_id = $2 "
            "UNION ALL SELECT 'team', role FROM baton.team_members WHERE org_id = $1 AND member_id = $2 "
            "UNION ALL SELECT 'invitation', team_role FROM baton.invitations WHERE org_id = $1 "
            "AND email = 'lucia@example.org' ORDER BY 1",
            organization.id,
            member,
        )
    assert [(row["what"], row["role"]) for row in roles] == [
        ("grant", "viewer"),
        ("invitation", "viewer"),
        ("team", "viewer"),
    ]


@pytest.mark.parametrize(
    ("statement", "constraint"),
    [
        (
            "INSERT INTO baton.project_grants (org_id, project_id, member_id, role, granted_by) "
            "VALUES ($1, $2, $3, 'owner', $4)",
            "project_grants_role_check",
        ),
        (
            "INSERT INTO baton.team_members (org_id, team_id, member_id, role) VALUES ($1, $2, $3, 'maintainer')",
            "team_members_role_check",
        ),
        (
            "INSERT INTO baton.invitations (org_id, id, email, team_id, team_role, invited_by, expires_at) "
            "VALUES ($1, $3, 'sam@example.org', $2, 'owner', $4, now() + interval '1 day')",
            "invitations_team_role_check",
        ),
    ],
)
async def test_no_other_role_is_accepted(baton: Any, organization: Any, statement: str, constraint: str) -> None:
    async with baton.connect("baton_app") as connection, connection.transaction():
        await connection.execute("SELECT set_config('baton.org_id', $1, true)", str(organization.id))
        member = await a_member(connection, organization)
        scope = organization.project_id if "project_grants" in statement else organization.team_id
        arguments = (organization.id, scope, member, organization.member_id)
        used = max(int(number) for number in re.findall(r"\$(\d)", statement))
        with pytest.raises(asyncpg.CheckViolationError, match=constraint):
            await connection.execute(statement, *arguments[:used])


async def test_a_grant_keeps_its_reason_and_its_history_keeps_the_reason_it_replaced(
    baton: Any, organization: Any
) -> None:
    async with baton.transaction("baton_app", organization.id) as connection:
        member = await a_member(connection, organization)
        first = await a_reason(connection, organization, "Reviews the survey's questionnaire")
        await connection.execute(
            "INSERT INTO baton.project_grants (org_id, project_id, member_id, role, granted_by, reason_text_id) "
            "VALUES ($1, $2, $3, 'contributor', $4, $5)",
            organization.id,
            organization.project_id,
            member,
            organization.member_id,
            first,
        )
    async with baton.transaction("baton_app", organization.id) as connection:
        second = await a_reason(connection, organization, "Only follows the results from now on")
        await connection.execute(
            "UPDATE baton.project_grants SET role = 'viewer', reason_text_id = $4 "
            "WHERE org_id = $1 AND project_id = $2 AND member_id = $3",
            organization.id,
            organization.project_id,
            member,
            second,
        )
    async with baton.connect() as connection:
        current = await connection.fetchrow(
            "SELECT role, reason_text_id FROM baton.project_grants WHERE org_id = $1 AND member_id = $2",
            organization.id,
            member,
        )
        ended = await connection.fetchrow(
            "SELECT role, reason_text_id FROM baton.project_grants_history WHERE org_id = $1 AND member_id = $2",
            organization.id,
            member,
        )
    assert (current["role"], current["reason_text_id"]) == ("viewer", second)
    assert (ended["role"], ended["reason_text_id"]) == ("contributor", first)


async def test_a_grants_reason_is_a_stored_text(baton: Any, organization: Any) -> None:
    async with baton.connect("baton_app") as connection, connection.transaction():
        await connection.execute("SELECT set_config('baton.org_id', $1, true)", str(organization.id))
        member = await a_member(connection, organization)
        with pytest.raises(asyncpg.ForeignKeyViolationError, match="project_grants_reason_text_id_fk"):
            await connection.execute(
                "INSERT INTO baton.project_grants (org_id, project_id, member_id, role, granted_by, reason_text_id) "
                "VALUES ($1, $2, $3, 'viewer', $4, $5)",
                organization.id,
                organization.project_id,
                member,
                organization.member_id,
                uuid.uuid4(),
            )


async def test_the_widened_checks_and_the_reasons_reference_are_validated(baton: Any) -> None:
    async with baton.connect() as connection:
        rows = await connection.fetch(
            "SELECT c.conname, c.convalidated FROM pg_catalog.pg_constraint c "
            "WHERE c.connamespace = 'baton'::regnamespace AND c.conname = ANY($1::text[]) ORDER BY c.conname",
            [
                "invitations_team_role_check",
                "project_grants_reason_text_id_fk",
                "project_grants_role_check",
                "team_members_role_check",
            ],
        )
    assert [(row["conname"], row["convalidated"]) for row in rows] == [
        ("invitations_team_role_check", True),
        ("project_grants_reason_text_id_fk", True),
        ("project_grants_role_check", True),
        ("team_members_role_check", True),
    ]
