"""A handoff proposed at the instant its sender's device is revoked never keeps a claim of that device's session, on
PostgreSQL 17 with row-level security (R17.4, D461, claims.md P13): the claim, session, handoff and journal
repositories are the real ones, as in test_revocation_race.py, whose flow this file reuses.

The suite's first member is the sender: their coding session on the laptop ``ana-mbp`` holds two claims on the
market-sizing report, France and Germany, and proposes a handoff of both to the second member (the receiver) while
the laptop is revoked. The proposal and the revocation serialize on the claims' scope lock, held by the test so each
asks for it in the order under test.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_server.coordination.application.api import HeldToken
from baton_server.coordination.application.claims import ClaimSpec
from baton_server.coordination.domain.claims import ResourceKind
from baton_server.execution.application.sessions import SessionStartRequest
from baton_server.handoffs.application.ports import SessionFacts
from baton_server.handoffs.application.services import HandoffSpec, ReceiverSpec
from baton_server.handoffs.domain.handoffs import HandoffState, ReceiverKind
from baton_server.shared.kernel.errors import Conflict
from packages.server.tests.integration.test_handoff_flow import caller, second_member
from packages.server.tests.integration.test_revocation_race import (  # noqa: F401 - context is the slice fixture
    STEP,
    Revocation,
    claim_rows,
    context,
    entries,
    revocation_for,
    scope_held,
    waiting_for_scope_locks,
)

pytestmark = pytest.mark.asyncio

SECTIONS = ("report/market-sizing/france.md", "report/market-sizing/germany.md")


async def sessions_two_claims(flow: Revocation) -> tuple[uuid.UUID, Any, list[Any]]:
    """The sender's coding session and its claims on France and Germany: its id, its caller and the claims."""
    org = flow.org
    start = SessionStartRequest(host_kind="claude-code", host_session_id="xps-1", remote=f"github.com/{org.slug}/repo")
    started = await flow.unit(
        org.member_id, lambda: flow.sessions.start(caller(org, org.member_id, org.device_id), start)
    )
    sender = caller(org, org.member_id, org.device_id, started.session.id)
    flow.executions.sessions[started.session.id] = SessionFacts(started.session.id, org.member_id, org.project_id)
    claims = []
    for section in SECTIONS:
        spec = ClaimSpec(kind=ResourceKind.PATH, source_id=org.source_id, patterns=(section,))
        claims.append((await flow.unit(org.member_id, lambda spec=spec: flow.claims.request(sender, spec))).claim)
    return started.session.id, sender, claims


def proposal(flow: Revocation, claims: list[Any]) -> HandoffSpec:
    return HandoffSpec(
        receiver=ReceiverSpec(ReceiverKind.MEMBER, member_id=flow.ben.member_id),
        context={"next_steps": "finish the German and French sizing"},
        claims=tuple(HeldToken(claim.id, claim.fencing_token or 0) for claim in claims),
    )


async def handoffs(baton: Any, org: Any) -> list[tuple[uuid.UUID, str, list[uuid.UUID]]]:
    """Every handoff of the organization with its state and the claims it still carries."""
    async with baton.transaction("baton_app", org.id) as connection:
        rows = await connection.fetch("SELECT id, state FROM baton.handoffs WHERE org_id = $1", org.id)
        carried = await connection.fetch(
            "SELECT handoff_id, ref_id FROM baton.handoff_items WHERE org_id = $1 AND kind = 'claim'", org.id
        )
    return [(row["id"], row["state"], [c["ref_id"] for c in carried if c["handoff_id"] == row["id"]]) for row in rows]


async def test_a_proposal_that_commits_first_stays_pending_without_the_claims_and_the_receiver_hears_once(
    context: ApplicationContext,  # noqa: F811 - the fixture imported above
    baton: Any,
    organization: Any,
) -> None:
    """AC-425, the proposal first: both claims end ``device_lost`` naming the laptop; the handoff stays proposed to
    the receiver with no claim, and the receiver gets one notice that names both sections."""
    org = organization
    flow = revocation_for(org, await second_member(baton, org))
    session_id, sender, claims = await sessions_two_claims(flow)

    async with scope_held(baton, org, f"path:{org.source_id}"):
        proposing = asyncio.create_task(
            flow.unit(org.member_id, lambda: flow.handoffs.propose(sender, proposal(flow, claims)))
        )
        await asyncio.wait_for(waiting_for_scope_locks(baton, 1), STEP)
        revoking = asyncio.create_task(flow.revoke_laptop(session_id))
        await asyncio.wait_for(waiting_for_scope_locks(baton, 2), STEP)
    proposed, ended = await asyncio.wait_for(asyncio.gather(proposing, revoking), STEP)

    assert (ended.sessions_ended, ended.claims_released) == (1, 2)
    rows = await claim_rows(baton, org, *(claim.id for claim in claims))
    assert {claim: row[:3] for claim, row in rows.items()} == {
        claim.id: ("released", "device_lost", None) for claim in claims
    }, "no handoff keeps a claim of the revoked device's session"
    assert await handoffs(baton, org) == [(proposed.id, HandoffState.PROPOSED.value, [])]
    told = [item for item in flow.inbox.of(flow.ben.member_id) if "left" in item.summary]
    assert [item.summary for item in told] == [
        f"2 claims left Ana's handoff because Ana's device ana-mbp was revoked: {SECTIONS[0]}, {SECTIONS[1]}"
    ]


async def test_a_revocation_that_commits_first_ends_the_session_and_no_handoff_is_proposed(
    context: ApplicationContext,  # noqa: F811 - the fixture imported above
    baton: Any,
    organization: Any,
) -> None:
    """AC-425, the revocation first: the session is ended, both claims end ``device_lost``, and the proposal that
    waited is refused, so no handoff exists and the receiver hears nothing of one."""
    org = organization
    flow = revocation_for(org, await second_member(baton, org))
    session_id, sender, claims = await sessions_two_claims(flow)

    async with scope_held(baton, org, f"path:{org.source_id}"):
        revoking = asyncio.create_task(flow.revoke_laptop(session_id))
        await asyncio.wait_for(waiting_for_scope_locks(baton, 1), STEP)
        proposing = asyncio.create_task(
            flow.unit(org.member_id, lambda: flow.handoffs.propose(sender, proposal(flow, claims)))
        )
        await asyncio.wait_for(waiting_for_scope_locks(baton, 2), STEP)
    ended, refused = await asyncio.wait_for(asyncio.gather(revoking, proposing, return_exceptions=True), STEP)

    assert not isinstance(ended, BaseException), ended
    assert (ended.sessions_ended, ended.claims_released) == (1, 2)
    assert isinstance(refused, Conflict), f"the proposal after the revocation is refused, not {refused!r}"
    assert refused.code == "claim-no-longer-held"
    rows = await claim_rows(baton, org, *(claim.id for claim in claims))
    assert {claim: row[:3] for claim, row in rows.items()} == {
        claim.id: ("released", "device_lost", None) for claim in claims
    }
    assert await handoffs(baton, org) == []
    assert await entries(baton, org, "handoff.proposed") == []
    (session_end,) = await entries(baton, org, "session.ended")
    assert session_end[2]["reason"] == "token_revoked"
