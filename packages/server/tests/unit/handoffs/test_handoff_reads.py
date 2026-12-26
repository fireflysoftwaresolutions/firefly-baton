"""Who reads which handoff (ADR 0029 "Visibility", D135, D51) and what the standup report gets of them.

A handoff's sender, receiver and the member who decided it read it; an admin or auditor in the console reads
another member's handoff only with a reason, and that read is journaled like every other history read; a token an
agent holds reads only its own member's handoffs. ``HandoffsApi.since`` lists the handoffs of a period for the
standup with the same rule.
"""

import dataclasses
import datetime as dt
import uuid

import pytest

from baton_protocol.problems import ProblemType
from baton_server.handoffs.application.api import HandoffsApi
from baton_server.handoffs.application.bodies import HandoffBodies
from baton_server.handoffs.domain.handoffs import HandoffState
from baton_server.identity.application.api import HistoryOperation
from baton_server.shared.kernel.errors import Forbidden, NotFound, ValidationFailed
from baton_server.shared.kernel.principal import OrgRole
from packages.server.tests.unit.coordination.builders import PROJECT
from packages.server.tests.unit.handoffs.world import ADMIN, ANA, BEN, CAI, DIA, World, member, person
from packages.server.tests.unit.shared.clock import START

AUDITOR = person(None, "ida", role=OrgRole.AUDITOR)
ADMINS_AGENT = person("ada-code", "admin", role=OrgRole.ADMIN)
REASON = "Reviewing the survey handover for the quarterly audit"
OTHER_PROJECT = uuid.uuid5(uuid.NAMESPACE_URL, "project:field-study")


def standup(world: World) -> HandoffsApi:
    bodies = HandoffBodies(
        world.references,
        world.people,
        world.items,
        world.coordination,
        world.claims.journal,
        world.clock,
        world.projects,
    )
    return HandoffsApi(world.service, bodies)


async def test_a_console_admin_reads_another_members_handoff_only_with_a_reason_that_is_journaled() -> None:
    world = World()
    handoff = await world.hand(ANA, to=BEN, context={"next_steps": "merge the interview notes"})
    with pytest.raises(ValidationFailed) as refused:
        await world.service.get(ADMIN, handoff.id)
    assert refused.value.code == ProblemType.REASON_REQUIRED.value
    assert world.people.history_reads == []
    read = await world.service.get(ADMIN, handoff.id, reason_header=REASON)
    assert read.id == handoff.id
    (recorded,) = world.people.history_reads
    assert (recorded.subject_member_id, recorded.operation, recorded.reason) == (
        member(ANA),
        HistoryOperation.GET_HANDOFF,
        REASON,
    )


async def test_a_console_auditor_reads_it_with_a_reason_as_well() -> None:
    world = World()
    handoff = await world.hand(ANA, to=BEN)
    assert (await world.service.get(AUDITOR, handoff.id, reason_header=REASON)).id == handoff.id
    assert [read.reader_role for read in world.people.history_reads] == [OrgRole.AUDITOR]


async def test_an_agent_held_token_of_an_admin_reads_only_its_own_members_handoffs() -> None:
    world = World()
    handoff = await world.hand(ANA, to=BEN)
    with pytest.raises(NotFound):
        await world.service.get(ADMINS_AGENT, handoff.id, reason_header=REASON)
    with pytest.raises(NotFound):
        await world.service.withdraw(ADMINS_AGENT, handoff.id)
    assert world.people.history_reads == []
    assert (await world.service.get(BEN, handoff.id)).state is HandoffState.PROPOSED


async def test_the_parties_read_without_a_reason_and_leave_no_history_read() -> None:
    world = World()
    handoff = await world.hand(ANA, to=BEN)
    assert (await world.service.get(ANA, handoff.id)).id == handoff.id
    assert (await world.service.get(BEN, handoff.id)).id == handoff.id
    with pytest.raises(NotFound):
        await world.service.get(DIA, handoff.id, reason_header=REASON)
    assert world.people.history_reads == []


async def test_the_standup_gets_a_members_own_handoffs_of_the_period_newest_first() -> None:
    world = World()
    world.live(CAI, "codex")
    first = await world.hand(ANA, to=BEN)
    world.clock.advance(minutes=5)
    second = await world.hand(CAI, to=BEN)
    world.clock.advance(minutes=5)
    await world.hand(CAI, to=DIA)
    found = await standup(world).since(BEN, START, [PROJECT])
    assert [handoff.id for handoff in found] == [second.id, first.id]
    assert await standup(world).since(BEN, START + dt.timedelta(minutes=6), [PROJECT]) == []


async def test_a_member_gets_none_of_another_members_handoffs_for_the_standup() -> None:
    world = World()
    await world.hand(ANA, to=BEN)
    assert await standup(world).since(DIA, START, [PROJECT], member_id=member(ANA)) == []
    assert await standup(world).since(ADMINS_AGENT, START, [PROJECT], member_id=member(ANA)) == []


async def test_a_console_admin_gets_every_members_handoffs_or_one_members() -> None:
    world = World()
    world.live(CAI, "codex")
    from_ana = await world.hand(ANA, to=BEN)
    world.clock.advance(minutes=1)
    from_cai = await world.hand(CAI, to=DIA)
    everyone = await standup(world).since(ADMIN, START, [PROJECT])
    assert [handoff.id for handoff in everyone] == [from_cai.id, from_ana.id]
    only_dia = await standup(world).since(ADMIN, START, [PROJECT], member_id=member(DIA))
    assert [handoff.id for handoff in only_dia] == [from_cai.id]


async def test_the_standup_reads_only_projects_the_caller_may_see() -> None:
    world = World()
    await world.hand(ANA, to=BEN)
    limited = dataclasses.replace(ADMIN, project_ids=frozenset({OTHER_PROJECT}))
    assert await standup(world).since(limited, START, [PROJECT, OTHER_PROJECT]) == []
    world.projects.visible.discard(PROJECT)
    assert await standup(world).since(ADMIN, START, [PROJECT]) == []


async def test_a_console_admin_who_is_no_party_cannot_act_as_the_receiver_and_needs_no_reason_to_be_told() -> None:
    world = World()
    handoff = await world.hand(ANA, to=BEN)
    with pytest.raises(Forbidden):
        await world.service.accept(ADMIN, handoff.id, None)
    with pytest.raises(Forbidden):
        await world.service.dismiss(ADMIN, handoff.id)
    assert world.people.history_reads == []
