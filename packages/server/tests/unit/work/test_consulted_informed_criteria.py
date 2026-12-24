"""The consulted and the informed of a work item (R54.3, R37.6): the consulted person hears once that she is
consulted, and nothing waits for her: the responsible starts and submits the item as if she were not there.

Ana leads the project's team; Ben is responsible for DOC-3; Dana, of the same team, is consulted (Cara in the
criteria); the team and Ana's agent are informed."""

import uuid
from typing import cast

from baton_server.work.application.assignments import AssigneeSpec, RoleChange
from baton_server.work.application.services import TransitionInput
from packages.server.tests.unit.work.test_work_services import (
    ANA,
    ANAS_AGENT,
    BEN,
    CARL_IN_PROJECT,
    TEAM,
    Harness,
    harness,
    principal,
)

__all__ = ["harness"]  # the work service fixture

DANA = CARL_IN_PROJECT


async def test_the_consulted_hears_once_and_nothing_waits_for_her(harness: Harness) -> None:
    """AC-293 (in part: the members of an informed team are told of no state change, and an informed agent's
    briefing is not read): DOC-3 has Dana as consulted and the team and Ana's agent as informed. Dana gets one inbox
    notice of kind consulted; Ben starts DOC-3 and submits it for review, and neither waits for Dana or tells her
    again; Ana's inbox gets nothing for her agent."""
    harness.directory.agent(ANAS_AGENT, ANA)
    doc = await harness.new("Write the DE section", by=ANA, assignee_member_id=BEN)
    change = RoleChange(
        consulted_add=(AssigneeSpec(member_id=DANA),),
        informed_add=(AssigneeSpec(team_id=TEAM), AssigneeSpec(agent_id=ANAS_AGENT)),
    )
    await harness.service.assign_item(principal(ANA), doc, change, based_on=None)

    started = await harness.service.transition_item(principal(BEN), doc, TransitionInput(event="start"))
    assert started.item.state.value == "in_progress"
    submitted = await harness.service.transition_item(principal(BEN), doc, TransitionInput(event="submit"))
    assert submitted.item.state.value == "in_review"

    told = [(cast("list[uuid.UUID]", entry["members"]), entry["kind"]) for entry in harness.inbox.notified]
    assert [kind for members, kind in told if DANA in members] == ["consulted"]
    assert [kind for members, kind in told if ANA in members] == []
