"""A step closes only with its required evidence (R45.3, R49.4, R49.1): a step that needs every finding cited with a
passed fact check refuses to close while one is not, naming that finding, and stays running."""

import uuid
from typing import Any

from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.execution.domain.work import StepState
from baton_server.ledger.application.api import EvidenceResult, StepEvidence
from packages.server.tests.unit.execution.test_playbook_runs import close, refused, started, step_of
from packages.server.tests.unit.execution.world import World

FACT_CHECKED: dict[str, Any] = {  # an organization's copy of market research, cut to its fact check step
    "ref": "baton:playbook/market-research-cited@1",
    "name": "market-research-cited",
    "title": "Market research whose fact check covers every finding",
    "start": "fact-check",
    "steps": [
        {
            "key": "fact-check",
            "name": "Fact check",
            "performer": {"role": "contributor"},
            "checks": [],
            "exit_criteria": [{"type": "findings_cited"}],
            "transitions": [{"on": "done", "to": "end"}],
        }
    ],
}


async def test_the_fact_check_step_refuses_to_close_naming_the_finding_left_unchecked() -> None:
    """AC-215: the fact check step needs every finding cited with a passed fact check; its assignee closes it with
    the EU fee finding checked and the US one not: closing is refused naming the US finding, and the step stays
    running."""
    world = World()
    world.playbooks_registry.documents[FACT_CHECKED["ref"]] = FACT_CHECKED
    principal, run = await started(world, "market-research-cited")
    fact_check = step_of(run, "fact-check")
    eu, us = (EvidenceResult(uuid.uuid4(), "finding", "recorded") for _ in range(2))
    world.ledger.evidence[fact_check.id] = StepEvidence(results=(eu, us), uncited_findings=(us.id,))

    error = await refused(ProblemType.EXIT_CRITERIA_UNMET, close(world, principal, run, "fact-check"))

    assert error.status == 409
    assert (
        error.detail
        == f"Step 1 cannot close yet: it needs finding {encode('res', us.id)} cited with a passed fact check."
    )
    assert error.extensions["criterion"] == {"type": "findings_cited"}
    assert (await world.runs.run(principal, run.id)).step(fact_check.id).state is StepState.RUNNING
