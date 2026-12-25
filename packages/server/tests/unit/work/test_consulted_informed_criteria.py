"""The consulted and the informed of a work item (R54.3, R37.6): the consulted person hears once that she is
consulted, and nothing waits for her: the responsible starts and submits the item as if she were not there. Each
member of an informed team who may see the project is told of every state change.

Ana leads the project's team; Ben is responsible for DOC-3; Dana, of the same team, is consulted (Cara in the
criteria); the Web team (Research in the criteria) and Ana's agent are informed. Carl leads the Web team and Eve is
one of its members, both with a viewer grant on the project; Hal, also of the Web team, has no access to it, and Ivy
only views the team's work, with a viewer grant too (ADR 0048)."""

import uuid

from baton_server.work.application.assignments import AssigneeSpec, RoleChange
from baton_server.work.application.services import TransitionInput
from packages.server.tests.unit.work.test_work_services import (
    ANA,
    ANAS_AGENT,
    BEN,
    CARL,
    CARL_IN_PROJECT,
    OTHER_TEAM,
    Harness,
    harness,
    principal,
)

__all__ = ["harness"]  # the work service fixture

DANA = CARL_IN_PROJECT
EVE = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000e0e0")
HAL = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000f0f0")
IVY = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-00000000f1f1")
GRANTED = "reads the study's results for the Web team"


async def test_the_consulted_hears_once_and_nothing_waits_for_her(harness: Harness) -> None:
    """AC-293 (the agent's briefing lists the changes: tests/mcp/test_agent_notices.py): DOC-3 has Dana as consulted and
    the Web team and Ana's agent as informed. Dana gets one inbox notice of kind consulted; Ben starts DOC-3 and
    submits it for review, and neither waits for Dana or tells her again; Carl and Eve, of the Web team, are told of
    both state changes, and neither Hal, who may not see the project, nor Ivy, a viewer of the team, of either; Ana's
    inbox gets nothing for her agent."""
    harness.directory.agent(ANAS_AGENT, ANA)
    for member, name, role in ((EVE, "Eve", "member"), (HAL, "Hal", "member"), (IVY, "Ivy", "viewer")):
        harness.directory.person(member, name)
        harness.directory.join(member, OTHER_TEAM, role)
    for member in (CARL, EVE, IVY):
        await harness.portfolio.put_grant(principal(ANA), harness.project, member, role="viewer", reason=GRANTED)
    doc = await harness.new("Write the DE section", by=ANA, assignee_member_id=BEN)
    change = RoleChange(
        consulted_add=(AssigneeSpec(member_id=DANA),),
        informed_add=(AssigneeSpec(team_id=OTHER_TEAM), AssigneeSpec(agent_id=ANAS_AGENT)),
    )
    await harness.service.assign_item(principal(ANA), doc, change, based_on=None)
    assigned = len(harness.inbox.summaries)

    started = await harness.service.transition_item(principal(BEN), doc, TransitionInput(event="start"))
    assert started.item.state.value == "in_progress"
    submitted = await harness.service.transition_item(principal(BEN), doc, TransitionInput(event="submit"))
    assert submitted.item.state.value == "in_review"

    def heard(member: uuid.UUID) -> list[str]:
        return [summary for members, _, summary in harness.inbox.summaries[assigned:] if member in members]

    states = [f"{doc} is in progress", f"{doc} is in review"]
    assert (heard(CARL), heard(EVE), heard(HAL), heard(IVY)) == (states, states, [], [])
    assert [kind for members, kind, _ in harness.inbox.summaries if DANA in members] == ["consulted"]
    assert [kind for members, kind, _ in harness.inbox.summaries if ANA in members] == []
