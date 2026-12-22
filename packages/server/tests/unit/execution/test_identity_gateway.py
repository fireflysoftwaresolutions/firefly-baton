"""Execution's identity gateway reads teams as work is done in them: a team where a person only views is not one
they work in, and a team's viewers are never told of its work (ADR 0048)."""

import uuid
from collections.abc import Collection
from typing import Any, cast

from baton_server.execution.application.gateways import IdentityDirectory
from baton_server.identity.application.api import TeamRole

ORG = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f")
ANA = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a0a0")
BEN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000beef")
RESEARCH = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-000000007ea0")
WEB = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-000000007eb0")
ROLES = {RESEARCH: {ANA: TeamRole.LEAD, BEN: TeamRole.MEMBER}, WEB: {ANA: TeamRole.VIEWER, BEN: TeamRole.LEAD}}


class Teams:
    """Identity's team reads over ``ROLES``; ``working`` asked of ``team_members`` is recorded."""

    def __init__(self) -> None:
        self.asked_working: list[bool] = []

    async def teams_of(self, org_id: uuid.UUID, member_id: uuid.UUID) -> dict[uuid.UUID, TeamRole]:
        return {team: members[member_id] for team, members in ROLES.items() if member_id in members}

    async def team_roles(
        self, org_id: uuid.UUID, team_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, dict[uuid.UUID, TeamRole]]:
        return {team: dict(ROLES[team]) for team in team_ids if team in ROLES}

    async def team_members(self, org_id: uuid.UUID, team_id: uuid.UUID, *, working: bool = False) -> list[uuid.UUID]:
        self.asked_working.append(working)
        return sorted(member for member, role in ROLES[team_id].items() if not working or role is not TeamRole.VIEWER)


class Given:
    def __init__(self, value: object) -> None:
        self.value = value

    def get(self) -> Any:
        return self.value


def gateway(teams: Teams) -> IdentityDirectory:
    return IdentityDirectory(cast("Any", Given(teams)))


async def test_a_team_where_the_person_only_views_is_not_one_they_work_in() -> None:
    directory = gateway(Teams())
    assert await directory.teams_of(ORG, ANA) == frozenset({RESEARCH})
    assert await directory.teams_of(ORG, BEN) == frozenset({RESEARCH, WEB})


async def test_a_teams_working_members_leave_its_viewers_out() -> None:
    directory = gateway(Teams())
    assert await directory.working_members(ORG, [RESEARCH, WEB]) == {
        RESEARCH: frozenset({ANA, BEN}),
        WEB: frozenset({BEN}),
    }
    assert await directory.working_members(ORG, []) == {}


async def test_telling_a_team_asks_for_its_working_members_only() -> None:
    teams = Teams()
    assert await gateway(teams).team_members(ORG, WEB) == [BEN]
    assert teams.asked_working == [True]
