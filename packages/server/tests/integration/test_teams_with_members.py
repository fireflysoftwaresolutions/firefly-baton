"""listTeams carries every team's members, as getTeam does (D726), through the running server on PostgreSQL 17: the
members of the whole page come from one read of the same snapshot as the teams, so with as_of they are the
memberships of that moment.

The organization runs a market research team, led by Ana Ruiz with Lea Park in it, and a desk research team nobody
has joined yet. Later Lea leaves for another team and Cai Wen joins as a viewer.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_assignments import Study
from packages.server.tests.integration.test_direct_record import checked
from packages.server.tests.mcp import conftest as served
from packages.server.tests.mcp.conftest import Running
from packages.server.tests.mcp.support import http

pytestmark = pytest.mark.asyncio(loop_scope="module")

port, application, organization, issue = served.port, served.application, served.organization, served.issue

MARKET = uuid.UUID("0193f000-0000-7000-8000-00000000a001")
DESK = uuid.UUID("0193f000-0000-7000-8000-00000000a002")
LEA = uuid.UUID("0193f000-0000-7000-8000-00000000b001")
CAI = uuid.UUID("0193f000-0000-7000-8000-00000000b002")


async def person(study: Study, member_id: uuid.UUID, name: str) -> None:
    await study.sql(
        "INSERT INTO baton.members (org_id, id, kind, status, org_role, display_name, email) "
        "VALUES (:o, :m, 'person', 'active', 'member', :n, :e)",
        o=study.org.id,
        m=member_id,
        n=name,
        e=f"{member_id.hex}@{study.org.slug}.test",
    )


async def joins(study: Study, team: uuid.UUID, member_id: uuid.UUID, role: str) -> None:
    await study.sql(
        "INSERT INTO baton.team_members (org_id, team_id, member_id, role) VALUES (:o, :t, :m, :r)",
        o=study.org.id,
        t=team,
        m=member_id,
        r=role,
    )


async def teams(application: Running, token: str, **query: str) -> tuple[dict[str, list[tuple[str, str]]], int]:
    """Each of the two teams' members as (member id, role) in the answer's order, and the answer's position."""
    async with http(token) as client:
        response = await client.get(f"{application.url}/v1/teams", params={"limit": "500", **query})
    page = checked(response, "listTeams", 200)
    found = {
        team["id"]: [(member["member"]["id"], member["role"]) for member in team["members"]]
        for team in page["items"]
        if team["id"] in (encode("team", MARKET), encode("team", DESK))
    }
    return found, int(response.headers["Baton-Journal-Position"])


async def test_every_team_of_the_page_carries_its_members_and_as_of_the_members_of_that_moment(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    study = Study(application, organization, baton)
    for team, name in ((MARKET, "Market research"), (DESK, "Desk research")):
        await study.sql(
            "INSERT INTO baton.teams (org_id, id, name) VALUES (:o, :t, :n)", o=organization.id, t=team, n=name
        )
    await person(study, LEA, "Lea Park")
    await person(study, CAI, "Cai Wen")
    await joins(study, MARKET, organization.member_id, "lead")
    await joins(study, MARKET, LEA, "member")
    token = await issue(organization)

    before, position = await teams(application, token)
    await study.sql(
        "DELETE FROM baton.team_members WHERE org_id = :o AND team_id = :t AND member_id = :m",
        o=organization.id,
        t=MARKET,
        m=LEA,
    )
    await joins(study, MARKET, CAI, "viewer")
    now, _ = await teams(application, token)
    then, _ = await teams(application, token, as_of=str(position))

    ana, lea, cai = (encode("mbr", member) for member in (organization.member_id, LEA, CAI))
    # by member id, which a TypeID's text keeps in order
    assert before == {encode("team", MARKET): sorted([(ana, "lead"), (lea, "member")]), encode("team", DESK): []}
    assert now == {encode("team", MARKET): sorted([(ana, "lead"), (cai, "viewer")]), encode("team", DESK): []}
    assert then == before


async def test_a_team_on_a_later_page_carries_its_members_too(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """Pages of one team each, by name: Desk research first, then Market research with its lead."""
    study = Study(application, organization, baton)
    for team, name in ((MARKET, "Market research"), (DESK, "Desk research")):
        await study.sql(
            "INSERT INTO baton.teams (org_id, id, name) VALUES (:o, :t, :n)", o=organization.id, t=team, n=name
        )
    await joins(study, MARKET, organization.member_id, "lead")
    token = await issue(organization)

    listed: dict[str, list[str]] = {}
    cursor: str | None = None
    async with http(token) as client:
        while True:
            params = {"limit": "1", **({"cursor": cursor} if cursor else {})}
            page = checked(await client.get(f"{application.url}/v1/teams", params=params), "listTeams", 200)
            listed.update({team["name"]: [m["member"]["id"] for m in team["members"]] for team in page["items"]})
            cursor = page["next_cursor"]
            if cursor is None:
                break
    assert listed["Market research"] == [encode("mbr", organization.member_id)]
    assert listed["Desk research"] == []
