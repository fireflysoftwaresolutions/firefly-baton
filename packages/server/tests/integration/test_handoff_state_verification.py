"""A pending handoff's carried claims and state verification on PostgreSQL 17 (R50.8, ADR 0035 decision 8, claims.md
P10): the real claim, handoff and journal services write the proposal, then ``verifyState``'s handler folds the
claims' ``after`` objects and compares them with their rows.

Carrying a claim sets its ``carried_by`` and moves its version, so the proposal journals the claim's ``after`` too
(events.md "The verified state"): a handoff still waiting for its receiver, as the demo world leaves one, agrees
with the journal.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_server.coordination.application.api import HeldToken
from baton_server.coordination.application.claims import ClaimSpec
from baton_server.coordination.domain.claims import ResourceKind
from baton_server.execution.application.sessions import SessionStartRequest
from baton_server.handoffs.application.ports import SessionFacts
from baton_server.handoffs.application.services import HandoffSpec, ReceiverSpec
from baton_server.handoffs.domain.handoffs import ReceiverKind
from packages.server.tests.integration import test_handoff_flow as handoffs
from packages.server.tests.integration import test_state_verification as verification
from packages.server.tests.integration.units import slice_of


@pytest.fixture
async def context(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(baton, *verification.REPOSITORIES, pool_size=6) as started:
        yield started


async def test_a_pending_handoffs_carried_claim_agrees_with_the_journal(
    context: ApplicationContext, baton: Any, organization: Any
) -> None:
    ben = await handoffs.second_member(baton, organization)
    flow = handoffs.flow_for(organization, ben)
    start = SessionStartRequest(
        host_kind="claude-code", host_session_id="ana-1", remote=f"github.com/{organization.slug}/repo"
    )
    started = await flow.unit(
        organization.member_id,
        lambda: flow.sessions.start(
            handoffs.caller(organization, organization.member_id, organization.device_id), start
        ),
    )
    ana = handoffs.caller(organization, organization.member_id, organization.device_id, started.session.id)
    flow.executions.sessions[started.session.id] = SessionFacts(
        started.session.id, organization.member_id, organization.project_id
    )
    spec = ClaimSpec(kind=ResourceKind.PATH, source_id=organization.source_id, patterns=("drafts/**",), reason="launch")
    held = (await flow.unit(organization.member_id, lambda: flow.claims.request(ana, spec))).claim
    proposal = HandoffSpec(
        receiver=ReceiverSpec(ReceiverKind.MEMBER, member_id=ben.member_id),
        context={"next_steps": "finish the launch drafts"},
        claims=(HeldToken(held.id, held.fencing_token or 0),),
    )
    proposed = await flow.unit(organization.member_id, lambda: flow.handoffs.propose(ana, proposal))

    answer = await verification.verify(organization)

    assert answer["difference"] is None, answer["difference"]
    assert answer["agree"] is True
    async with baton.connect() as connection:
        carried = await connection.fetchrow(
            "SELECT type, payload FROM baton.journal_entries WHERE org_id = $1 AND subject_type = 'claim' "
            "AND subject_id = $2 ORDER BY seq DESC LIMIT 1",
            organization.id,
            str(held.id),
        )
    assert carried["type"] == "claim.carried"
    assert f'"carried_by": "{proposed.id}"' in carried["payload"]
