"""A one-member organization's agent approvals are labeled (R33.8): an approval by the only member's agent from a
session other than the producing one is allowed and labeled "self-approved (one-member organization)" in the trace
and in the journal the export carries; the producing session's own approval is refused."""

import uuid

import pytest

from baton_protocol.ids import encode
from baton_protocol.problems import ProblemType
from baton_server.ledger.application.commands import ApproveResult, RecordCheck, WalkTrace
from baton_server.ledger.domain.refs import NodeType
from baton_server.shared.kernel.errors import Forbidden
from baton_server.shared.kernel.pagination import PageRequest
from packages.server.tests.unit.ledger.test_ledger_services import AGENT, ANA, ANAS_SESSION, Harness, principal

CLAUDE_CODE = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-5e5510000004")
CODEX = uuid.UUID("0193e2a4-5b1c-7d2e-8f00-a6e170000002")


@pytest.fixture
async def harness() -> Harness:
    built = Harness()
    await built.setup()
    return built


async def test_the_only_members_other_session_approves_labeled_and_the_producing_session_is_refused(
    harness: Harness,
) -> None:
    """AC-156: Solo's only member is Ana; her Codex session (the producing one) recorded the commit and its check
    passed. Her Claude Code session approves it: accepted, labeled in the trace, and journaled with the label the
    export carries. Then the Codex session that produced it approves it: refused as self-approval."""
    harness.members.members = 1
    result_id = await harness.commit()
    check = await harness.service.record_check(RecordCheck(principal(ANA), result_id, "pytest", "passed"))

    approved = await harness.service.decide(
        ApproveResult(principal(ANA, session=CLAUDE_CODE, agent=AGENT), result_id, evidence=(check.check.id,))
    )
    with pytest.raises(Forbidden) as producing:
        await harness.service.decide(
            ApproveResult(principal(ANA, session=ANAS_SESSION, agent=CODEX), result_id, evidence=(check.check.id,))
        )

    walked = await harness.trace.walk(
        WalkTrace(principal(ANA), f"result:{encode('res', result_id)}", PageRequest.of(50, None))
    )
    (node,) = [node for node in walked.nodes if node.ref.type is NodeType.APPROVAL]
    (entry,) = harness.entries("approval.recorded")
    assert node.label == "self-approved (one-member organization)"
    assert (entry.payload["self_approved_single_member"], approved.approval.self_approved_single_member) == (True, True)
    assert (producing.value.status, producing.value.slug) == (403, ProblemType.SELF_APPROVAL)
