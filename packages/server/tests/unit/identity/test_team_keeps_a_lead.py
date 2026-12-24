"""A team keeps a lead (AC-325, R59.2): the only lead cannot leave the team until another member leads it."""

import pytest

from baton_server.identity.domain.teams import TeamRole
from baton_server.shared.kernel.errors import LastLead
from baton_server.shared.kernel.principal import OrgRole
from packages.server.tests.unit.identity.test_identity_access import BEA
from packages.server.tests.unit.identity.test_identity_services import ANA
from packages.server.tests.unit.identity.test_teams import FRESH, REASON, _world


async def test_the_only_lead_leaves_only_after_she_makes_another_member_a_lead() -> None:
    """AC-325 (R59.2): Ana is the only lead of Research; her removal of herself is refused with "Research needs at
    least one lead." and changes nothing; once she makes Bea a lead, she removes herself with a reason, and Bea leads
    Research alone."""
    world, team = _world()
    ana = world.as_member(ANA, OrgRole.MEMBER, signed_in=FRESH)

    with pytest.raises(LastLead) as alone:
        await world.team_service.remove_member(ana, team.id, ANA, reason=REASON, work_to=BEA)
    after_refusal = {member: held.role for (_, member), held in world.state.memberships.items()}
    await world.team_service.put_member(ana, team.id, BEA, TeamRole.LEAD)
    await world.team_service.remove_member(ana, team.id, ANA, reason=REASON, work_to=BEA)

    assert alone.value.detail == "Research needs at least one lead."
    assert after_refusal == {ANA: TeamRole.LEAD, BEA: TeamRole.MEMBER}
    assert {member: held.role for (_, member), held in world.state.memberships.items()} == {BEA: TeamRole.LEAD}
