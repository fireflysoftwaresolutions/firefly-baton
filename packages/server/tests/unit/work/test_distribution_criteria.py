"""A distribution never touches work in progress, and only a person applies one (R55.2, R55.6, R46.7): the preview
says who is working on a unit and offers no change for it; the apply assigns only what the preview offered; an
agent's apply needs its person, whose own chat applies it through the host-confirmed tool.

Ana owns the plan (Lea in the criteria); Dana works on DOC-3 (Ben in the criteria); the plan's step "write the
report" is pending and unassigned."""

import dataclasses
import uuid

import pytest

from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.shared.kernel.assignment import Holder
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.errors import PersonRequired, ValidationFailed
from baton_server.shared.kernel.principal import Surface
from baton_server.work.application.assignments import AssigneeSpec
from baton_server.work.application.services import TransitionInput
from packages.server.tests.unit.inbox.test_inbox_services import OAUTH_KIND
from packages.server.tests.unit.work.test_distribution import (
    AGENT_SESSION_KIND,
    BENS_AGENT,
    DANA,
    STAFFING,
    Distribution,
    _StepRuns,
    dist,
    with_steps,
)
from packages.server.tests.unit.work.test_plan_work import _Step
from packages.server.tests.unit.work.test_work_services import ANA, BEN, principal

__all__ = ["dist"]  # the distribution fixture

STEP = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a042")
RUN = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000a002")


async def test_a_distribution_by_hand_offers_nothing_for_work_in_progress_and_applies_only_the_step(
    dist: Distribution,
) -> None:
    """AC-300 (R55.2): DOC-3 is in progress under Dana's lock and the step "write the report" is pending and
    unassigned. Ana previews a distribution by hand that reassigns not started work: it offers no change for DOC-3
    and says "Dana is working on it.", and offers the step. An apply that names Ben for both is refused and changes
    nothing; one that names him for the step assigns only the step."""
    plan, (doc,) = await dist.plan_with("DOC-3")
    await dist.harness.service.transition_item(principal(DANA), doc, TransitionInput("start", branch="feat/de"))
    before = (await dist.harness.service.item(principal(ANA), doc)).item
    runs = _StepRuns(_Step(RUN, None, STEP, 1, "write the report", project_id=dist.harness.project))
    service = with_steps(dist, runs)
    preview = await service.preview(principal(ANA), plan, by=("hand",), reassign_not_started=True)
    by_unit = {
        (f"item:{p.unit.item.item.human_id}" if p.unit.item else f"step:{encode('stp', STEP)}"): p
        for p in preview.proposals
    }
    item_unit, step_unit = f"item:{doc}", f"step:{encode('stp', STEP)}"
    assert (by_unit[item_unit].offered, by_unit[item_unit].why) == (False, "Dana is working on it.")
    assert by_unit[step_unit].offered is True

    both = [(item_unit, AssigneeSpec(member_id=BEN)), (step_unit, AssigneeSpec(member_id=BEN))]
    with pytest.raises(ValidationFailed):
        await service.apply(
            principal(ANA), plan, by=("hand",), reassign_not_started=True, inputs_sha256=preview.inputs_sha256,
            changes=both, reason=STAFFING,
        )  # fmt: skip
    assert runs.applied == []
    await service.apply(
        principal(ANA), plan, by=("hand",), reassign_not_started=True, inputs_sha256=preview.inputs_sha256,
        changes=both[1:], reason=STAFFING,
    )  # fmt: skip
    assert runs.applied == [(STEP, Holder.person(BEN), False)]
    after = (await dist.harness.service.item(principal(ANA), doc)).item
    assert (after.version, after.assignee_member_id, after.state) == (before.version, None, before.state)
    assert dist.harness.entries("item.assigned") == []


async def test_an_agents_apply_needs_its_person_and_her_chat_applies_it_through_the_confirmed_tool(
    dist: Distribution,
) -> None:
    """AC-301: Ana's coding agent asks to apply a distribution of her plan: refused with 403 person-required, with
    the preview, the console page and the command, and nothing changes. Her own chat applies one through the tool
    the host asks her to confirm: the unit is assigned, and its journal entry names Ana with her chat's agent."""
    plan, (first,) = await dist.plan_with("Interview five distributors")
    coding = dataclasses.replace(principal(ANA), agent_id=BENS_AGENT, token_kind=AGENT_SESSION_KIND)
    preview = await dist.service.preview(coding, plan, by=("load",), reassign_not_started=False)
    change = [(f"item:{first}", AssigneeSpec(member_id=BEN))]
    with pytest.raises(PersonRequired) as refused:
        await dist.service.apply(
            coding, plan, by=("load",), reassign_not_started=False, inputs_sha256=preview.inputs_sha256,
            changes=change, reason=STAFFING,
        )  # fmt: skip
    assert refused.value.slug is ProblemType.PERSON_REQUIRED
    assert refused.value.extensions["how"]["console_path"] == f"/plans/{plan}"
    assert refused.value.extensions["how"]["command"].startswith(f"baton plan distribute {plan} --apply")
    shown = refused.value.extensions.get("fresh")
    assert getattr(shown, "inputs_sha256", None) == preview.inputs_sha256  # the preview it may not apply
    assert (await dist.harness.service.item(principal(ANA), first)).item.assignee_member_id is None

    chat = dataclasses.replace(
        principal(ANA),
        agent_id=BENS_AGENT,
        trust=TrustLevel.MCP_CONNECTOR,
        surface=Surface.CLAUDE_CONNECTORS,
        token_kind=OAUTH_KIND,
    )
    applied = await dist.service.apply(
        chat, plan, by=("load",), reassign_not_started=False, inputs_sha256=preview.inputs_sha256,
        changes=change, reason=STAFFING, confirmed_tool=True, session_is_own_chat=True,
    )  # fmt: skip
    assert [view.item.assignee_member_id for view in applied.views] == [BEN]
    (entry,) = [e for e in dist.harness.entries("item.assigned") if e.payload.get("via") == "distribution"]
    assert (entry.attribution.member_id, entry.attribution.agent_id) == (ANA, BENS_AGENT)
