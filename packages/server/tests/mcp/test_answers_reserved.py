"""A refusal's text for a claim reserved after an accepted handoff, against the running server (contracts/mcp.md
"Answers", claims.md "Conflict answers").

Ana hands the study's market sections to Ben, who accepts with no session in the project, so the claim is reserved
for his next one. When Ana's agent asks for the same sections again, the model must read that the claim waits for
Ben's next session, not that a session holds it, and must not be told to ask for the handoff that already happened.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import decode, encode
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import Running, add_member
from packages.server.tests.mcp.support import MODERN, VERSIONS, connected, path_claim, problem, text_of

pytestmark = pytest.mark.asyncio(loop_scope="module")


@pytest.mark.parametrize("version", VERSIONS)
async def test_a_claim_reserved_after_an_accepted_handoff_is_refused_as_reserved_for_its_member(
    version: str,
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
    baton: Any,
) -> None:
    ana = await issue(organization)
    ana_session = encode("ses", await start_session(ana, organization))
    ben_member = await add_member(baton, organization, "Ben")
    ben = await issue(organization, member=ben_member)
    sections = path_claim(organization, "study/market/**")
    async with connected(application.url, ana, version) as client:
        held = await client.call_tool("baton_claim", {**sections, "session": ana_session})
        claim = (held.structured_content or {})["claim"]
        handed = await client.call_tool(
            "baton_handoff",
            {
                "session": ana_session,
                "receiver": {"kind": "member", "member": encode("mbr", ben_member.member_id)},
                "claims": [{"claim": claim["id"], "fencing_token": claim["fencing_token"]}],
                "context": {"current_state": "Drafted the sizing.", "next_steps": "Check the 2025 survey figures."},
            },
        )
    async with connected(application.url, ben, version) as client:
        accepted = await client.call_tool(
            "baton_handoff_respond", {"handoff": (handed.structured_content or {})["id"], "action": "accept"}
        )
    async with connected(application.url, ana, version) as client:
        refused = await client.call_tool("baton_claim", {**sections, "session": ana_session})
    assert not accepted.is_error, text_of(accepted)
    assert "Its claims are parked for your next session in the project, until " in text_of(accepted), "D413"
    assert "reserved" not in text_of(accepted)
    assert refused.is_error, text_of(refused)
    conflicts = problem(refused)["conflicts"]
    assert [conflict["lease_class"] for conflict in conflicts] == ["parked"]
    text = text_of(refused)
    assert len(text) <= 600
    assert conflicts[0]["parked_project"] == {"id": encode("prj", organization.project_id), "name": "Repo"}
    assert f"claim {conflicts[0]['claim']} parked for Ben's next session in Repo, until " in text, "D413"
    assert "held by Ben" not in text
    assert "baton_request_handoff" not in text


async def test_a_claim_a_pending_handoff_carries_is_refused_as_waiting_in_that_handoff_for_its_receiver(
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
    baton: Any,
) -> None:
    """Ana hands the sections to Ben and Ben has not answered yet: her other session meets the claim waiting in the
    handoff for Ben, not held by "your other session", and is not told to ask for the handoff under way. The
    coordination detail and the structured conflict say the same."""
    ana = await issue(organization)
    sending = encode("ses", await start_session(ana, organization))
    other = encode("ses", await start_session(ana, organization))
    ben_member = await add_member(baton, organization, "Ben Okafor")
    sections = path_claim(organization, "study/market/**")
    async with connected(application.url, ana, MODERN) as client:
        claim = ((await client.call_tool("baton_claim", {**sections, "session": sending})).structured_content or {})[
            "claim"
        ]
        handed = await client.call_tool(
            "baton_handoff",
            {
                "session": sending,
                "receiver": {"kind": "member", "member": encode("mbr", ben_member.member_id)},
                "claims": [{"claim": claim["id"], "fencing_token": claim["fencing_token"]}],
                "context": {"current_state": "Drafted the sizing.", "next_steps": "Check the 2025 survey figures."},
            },
        )
        refused = await client.call_tool("baton_claim", {**sections, "session": other})
    handoff = (handed.structured_content or {})["id"]
    conflicts = problem(refused)["conflicts"]
    text = text_of(refused)
    assert conflicts[0]["carried_by"] == {"handoff": handoff, "receiver": "Ben Okafor"}
    assert len(text) <= 600
    assert f"claim {claim['id']} waits in handoff {handoff} to Ben Okafor until " in text
    assert "your other session" not in text
    assert "baton_request_handoff" not in text
    assert f"waits in handoff {handoff} to Ben Okafor, until " in problem(refused)["detail"]


async def handed_to_ana(
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
    baton: Any,
) -> tuple[str, str]:
    """Ben's handoff of the study's pricing sections to Ana, proposed from his session: Ana's token and the id."""
    ana = await issue(organization)
    ben_member = await add_member(baton, organization, "Ben")
    ben = await issue(organization, member=ben_member)
    ben_session = encode("ses", await start_session(ben, organization))
    async with connected(application.url, ben, MODERN) as client:
        held = await client.call_tool(
            "baton_claim", {**path_claim(organization, "study/pricing/**"), "session": ben_session}
        )
        claim = (held.structured_content or {})["claim"]
        handed = await client.call_tool(
            "baton_handoff",
            {
                "session": ben_session,
                "receiver": {"kind": "member", "member": encode("mbr", organization.member_id)},
                "claims": [{"claim": claim["id"], "fencing_token": claim["fencing_token"]}],
                "context": {"current_state": "Drafted the pricing.", "next_steps": "Check the 2025 survey figures."},
            },
        )
    return ana, (handed.structured_content or {})["id"]


async def test_accepting_with_park_reserves_every_claim_for_the_receivers_next_session(
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
    baton: Any,
) -> None:
    """HandoffAccept.park at /mcp (ADR 0046): Ana accepts with park while a session of hers is live in the project,
    and the claims still park for her next session instead of going to that one."""
    ana, handoff = await handed_to_ana(application, organization, issue, start_session, baton)
    project = encode("prj", organization.project_id)
    async with connected(application.url, ana, MODERN) as client:
        await client.call_tool("baton_session", {"project": project})
        accepted = await client.call_tool(
            "baton_handoff_respond", {"handoff": handoff, "action": "accept", "park": True}
        )
    assert not accepted.is_error, text_of(accepted)
    body = accepted.structured_content or {}
    assert body["state"] == "accepted"
    assert body["claims_parked_until"] is not None
    assert body["accepting_session"] is None, "the claims did not go to her live session"
    assert "Its claims are parked for your next session in the project, until " in text_of(accepted)


@pytest.mark.parametrize(
    "arguments",
    [{"action": "decline", "reason": "Not mine to finish this week"}, {"action": "accept", "claims_session": "ses_x"}],
    ids=["with-another-action", "with-claims-session"],
)
async def test_park_with_another_action_or_a_claims_session_answers_422_and_changes_nothing(
    arguments: dict[str, Any],
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
    baton: Any,
) -> None:
    ana, handoff = await handed_to_ana(application, organization, issue, start_session, baton)
    if "claims_session" in arguments:
        arguments = {**arguments, "claims_session": encode("ses", await start_session(ana, organization))}
    async with connected(application.url, ana, MODERN) as client:
        refused = await client.call_tool("baton_handoff_respond", {"handoff": handoff, "park": True, **arguments})
    assert (problem(refused)["status"], problem(refused)["slug"]) == (422, "validation")
    async with baton.transaction("baton_app", organization.id) as connection:
        state = await connection.fetchval(
            "SELECT state FROM handoffs WHERE org_id = $1 AND id = $2", organization.id, decode(handoff, "hof")
        )
    assert state == "proposed"
