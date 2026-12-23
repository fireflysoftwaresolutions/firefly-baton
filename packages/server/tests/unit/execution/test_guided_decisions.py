"""A guided decision waits for its person and only the person takes it (R37.7, AC-134): a call that acts as the
person (``channel_of``) decides it; the person's agent, a device token without a used person confirmation and the
device credential at ``/mcp`` answer 403 ``person-required``, and the decision stays open."""

import dataclasses
import uuid

import pytest

from baton_server.execution.domain.work import Decision, DecisionState, RunMode
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.confirmations import confirmed
from baton_server.shared.kernel.errors import PersonRequired
from baton_server.shared.kernel.principal import Principal
from packages.server.tests.unit.execution.world import (
    ANA,
    PROJECT,
    World,
    console_principal,
    device_principal,
    session_principal,
)


def device_write() -> Principal:
    """Ana's device token on a mutating REST request, as the authentication filter marks it (ADR 0047)."""
    return dataclasses.replace(device_principal(), token_id=uuid.uuid4(), confirmation_required=True)


async def waiting_for_ana(world: World) -> tuple[Decision, uuid.UUID]:
    """A guided decision Ana's agent asks her, and the session it asks from."""
    session = (await world.start()).session
    decision = await world.runs.open_decision(
        session_principal(session.id),
        question="Ship the budget?",
        options=[("A", "Ship"), ("B", "Wait")],
        recommended="B",
        mode=RunMode.GUIDED,
        run_id=None,
        project_id=PROJECT.project_id,
        addressee_member_id=ANA,
    )
    return decision, session.id


@pytest.mark.parametrize(
    "through",
    ["her agent's session token", "her device token without a confirmation", "her device credential at /mcp"],
)
async def test_the_persons_agent_never_takes_a_guided_decision(through: str) -> None:
    world = World()
    decision, session_id = await waiting_for_ana(world)
    caller = {
        "her agent's session token": session_principal(session_id),
        "her device token without a confirmation": device_write(),
        "her device credential at /mcp": dataclasses.replace(device_principal(), trust=TrustLevel.MCP_DEVICE),
    }[through]

    with pytest.raises(PersonRequired) as refused:
        await world.runs.decide(caller, decision.id, "A", base_version=decision.version)

    assert refused.value.extensions["how"] == {"console_path": "/inbox"}
    stored = await world.runs.decision(console_principal(), decision.id)
    assert (stored.state, stored.chosen, stored.version) == (DecisionState.OPEN, None, 1)
    assert "decision.taken" not in world.types()


async def test_the_decision_rule_counts_a_device_token_as_the_person_only_inside_a_used_confirmation() -> None:
    """The service's rule reads ``channel_of``, as every person-only write does. Through REST a device token never
    gets that far: ``decideDecision`` is no confirmable operation, since the person answers a guided decision in the
    console's inbox, so no confirmation is ever used for it there and the device token is refused."""
    world = World()
    decision, _ = await waiting_for_ana(world)
    device = device_write()

    with pytest.raises(PersonRequired):
        await world.runs.decide(device, decision.id, "A", base_version=decision.version)
    with confirmed(device):
        taken = await world.runs.decide(device, decision.id, "A", base_version=decision.version)

    assert (taken.state, taken.chosen) == (DecisionState.TAKEN, "A")
