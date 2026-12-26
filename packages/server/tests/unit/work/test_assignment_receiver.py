"""Who accepted a handoff, as the assignment rule sees them (R35.6, ADR 0044 decision 7): the channel of the call
that accepted it (``channel_of``), never a guess from its agent id. A device token names no agent, so the person's
device token without a used person confirmation and the device credential at ``/mcp`` accept as an agent, as the
agent's session token does; the console accepts as the person, and so does baton's own handover of a removed
member's work, which no call carries."""

import dataclasses
import uuid

import pytest

from baton_server.handoffs.domain.events import HandoffAccepted
from baton_server.shared.kernel.assignment import Channel
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.principal import Principal, Surface
from packages.server.tests.unit.work.test_work_services import (
    ANA,
    ANAS_AGENT,
    BEN,
    ORG,
    SESSION_TOKEN,
    TEAM,
    Harness,
    principal,
)


@pytest.fixture
async def harness() -> Harness:
    built = Harness()
    await built.setup()
    return built


def device_write() -> Principal:
    """Ana's device token on a mutating REST request, as the authentication filter marks it (ADR 0047)."""
    return dataclasses.replace(principal(ANA), token_id=uuid.uuid4(), confirmation_required=True)


ACCEPTERS: dict[str, tuple[Principal | None, Channel, uuid.UUID | None]] = {
    "her device token without a confirmation": (device_write(), Channel.AGENT, None),
    "her device credential at /mcp": (
        dataclasses.replace(principal(ANA), trust=TrustLevel.MCP_DEVICE),
        Channel.AGENT,
        None,
    ),
    "her agent's session token": (
        dataclasses.replace(principal(ANA), agent_id=ANAS_AGENT, token_kind=SESSION_TOKEN),
        Channel.AGENT,
        ANAS_AGENT,
    ),
    "her console": (
        dataclasses.replace(
            principal(ANA),
            trust=TrustLevel.CONSOLE,
            surface=Surface.CONSOLE,
            token_kind=None,
            console_session_id=uuid.uuid4(),
        ),
        Channel.PERSON,
        None,
    ),
    "baton's handover of a removed member's work": (None, Channel.PERSON, None),
}


@pytest.mark.parametrize("accepted_through", list(ACCEPTERS))
async def test_the_receiver_acts_through_the_channel_of_the_call_that_accepted(
    accepted_through: str, harness: Harness
) -> None:
    accepter, channel, agent = ACCEPTERS[accepted_through]

    actor = await harness.assignments.receiver(ORG, ANA, principal=accepter)

    assert (actor.member_id, actor.channel, actor.agent_id, actor.team_ids) == (ANA, channel, agent, {TEAM})


async def test_an_accepted_handoffs_items_go_to_the_receiver_whoever_accepted_for_them(harness: Harness) -> None:
    human_id = await harness.new("Export invoices", by=BEN, assignee_member_id=BEN)
    item = harness.items.stored(human_id)

    await harness.service.on_handoff_accepted(
        HandoffAccepted(
            org_id=ORG,
            handoff_id=uuid.UUID(int=7),
            project_id=harness.project,
            from_member_id=BEN,
            to_member_id=ANA,
            session_id=None,
            item_ids=(item.id,),
            run_ids=(),
            attribution=principal(ANA).attribution(),
            principal=device_write(),
        )
    )

    assert harness.items.stored(human_id).assignee_member_id == ANA
