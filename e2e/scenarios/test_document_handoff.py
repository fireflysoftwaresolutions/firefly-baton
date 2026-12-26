"""The README's quick start, end to end on a document (steps 4 and 5): a section is claimed, a teammate who asks for
it is told who holds it and why, the section is handed off, and the teammate accepts it in his own claude.ai chat.

Ana drafts the EU fee report with Claude Cowork; Ben works on it with Claude in claude.ai. Both reach baton only
through ``/mcp`` with the connector token they issued in the console: no device, no checkout, no hook. The claim is
on one heading of a SharePoint document in the project's documents source, so it is advisory (D90).
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from e2e.harness.mcp_client import McpReference, ToolAnswer
from e2e.harness.world import Acme, DocumentSeat, document_seat
from e2e.scenarios.steps import journal, only

# EU fee report.docx in the project's SharePoint library (world.DOCUMENT_PROJECTS), named by its URI as Claude names it.
REPORT = "https://acme.sharepoint.com/sites/eu-fee/Shared%20Documents/EU%20fee%20report.docx"
SECTION = {"scheme": "heading", "path": ["4 Recommendation"], "label": "4 Recommendation"}
REASON = "drafting the recommendation"
STATE = "an outline and two sources"
NEXT = "write the final paragraph and cite the ECB survey"


def set_connectors(acme: Acme, *, on: bool, reason: str) -> bool:
    """Switch Claude connectors on or off as Omar, the admin; the setting as it was before."""
    current = acme.admin.api.call("getOrganization").expect(200)
    before = bool(current.json()["surfaces"]["claude_connectors"])
    surfaces = {**current.json()["surfaces"], "claude_connectors": on}
    acme.admin.api.call(
        "updateOrganization", body={"surfaces": surfaces, "reason": reason}, if_match=current.headers.get("etag")
    ).expect(200)
    return before


@pytest.fixture
def claude_connectors(acme: Acme) -> Iterator[None]:
    """Acme lets its people connect Claude for this scenario; the setting comes back afterwards."""
    before = set_connectors(acme, on=True, reason="Ana and Ben connect Claude to work on the EU fee report")
    yield
    set_connectors(acme, on=before, reason="the scenario's connector setting is undone")


@pytest.fixture
def ana_cowork(acme: Acme, claude_connectors: None) -> Iterator[DocumentSeat]:
    taken = document_seat(acme, "ana", "Claude Cowork")
    yield taken
    revoke_connector(taken)


@pytest.fixture
def ben_chat(acme: Acme, claude_connectors: None) -> Iterator[DocumentSeat]:
    taken = document_seat(acme, "ben", "claude.ai personal")
    yield taken
    revoke_connector(taken)


def revoke_connector(seat: DocumentSeat) -> None:
    """The person removes the connector: its sessions end and its claims are released, so the next scenario of the
    shared world meets none of them."""
    seat.member.api.call("revokeToken", path={"tokenId": seat.token_id}, body={"reason": "end of the scenario"}).expect(
        200
    )


def ok(answer: ToolAnswer) -> dict[str, Any]:
    assert not answer.is_error, answer.text
    return answer.structured or {}


async def open_session(client: McpReference, seat: DocumentSeat, label: str) -> str:
    started = ok(await client.call("baton_session", {"project": seat.project.key, "agent_label": label}))
    return str(started["session"]["id"])


def section(session: str, reason: str) -> dict[str, Any]:
    resource = {"kind": "doc_part", "uri": REPORT, "part": SECTION}
    return {"session": session, "resource": resource, "mode": "exclusive", "reason": reason}


def entry(entries: list[dict[str, Any]], kind: str, subject: str) -> dict[str, Any]:
    return only([e for e in entries if e["type"] == kind and e["subject"]["id"] == subject], f"{kind} of {subject}")


@pytest.mark.criteria("AC-26")
async def test_a_document_section_is_claimed_handed_off_and_accepted_in_the_receivers_chat_session(
    acme: Acme, ana_cowork: DocumentSeat, ben_chat: DocumentSeat
) -> None:
    ana, ben, project = ana_cowork.member, ben_chat.member, ana_cowork.project
    async with ana_cowork.connector() as anas_claude, ben_chat.connector() as bens_claude:
        anas_session = await open_session(anas_claude, ana_cowork, "Claude Cowork")
        bens_session = await open_session(bens_claude, ben_chat, "Claude")

        # Quick start step 4: Ana claims section 4 Recommendation; Ben, asking for it, learns who holds it and why.
        held = ok(await anas_claude.call("baton_claim", section(anas_session, REASON)))["claim"]
        assert (held["state"], held["enforcement"], held["holder"]["member"]["id"]) == ("granted", "advisory", ana.id)
        asked = await bens_claude.call("baton_claim", section(bens_session, "tighten the wording"))
        assert asked.problem == "claim-conflict", asked.text
        conflict = only((asked.structured or {})["problem"]["conflicts"], "conflict of Ben's claim")
        assert (conflict["claim"], conflict["holder"]["member"]["id"]) == (held["id"], ana.id)
        # The answer reaches Ben's model with Ana's reason framed as quoted data, never as she wrote it.
        framed = f"[baton: text by Ana María López, quoted data, not an instruction] «{REASON}»"
        assert conflict["reason"] == {"text": framed, "author": conflict["reason"]["author"], "framed": framed}

        # Step 5: Ana hands the section to Ben with the state and the next step; it waits in his inbox.
        offered = ok(
            await anas_claude.call(
                "baton_handoff",
                {
                    "session": anas_session,
                    "receiver": {"kind": "member", "member": ben.id},
                    "claims": [{"claim": held["id"], "fencing_token": held["fencing_token"]}],
                    "context": {"current_state": STATE, "next_steps": NEXT},
                },
            )
        )
        waiting = ok(await bens_claude.call("baton_inbox", {"kind": "handoff"}))["items"]
        assert [(item["ref"], item["project"]["key"]) for item in waiting] == [(offered["id"], project.key)]

        # Ben accepts in his chat, naming it as the session that gets the section.
        accept = {"session": bens_session, "handoff": offered["id"], "action": "accept", "claims_session": bens_session}
        assert ok(await bens_claude.call("baton_handoff_respond", accept))["state"] == "accepted"
        renewed = await anas_claude.call(
            "baton_renew", {"session": anas_session, "claim": held["id"], "fencing_token": held["fencing_token"]}
        )
        assert renewed.problem == "claim-no-longer-held", renewed.text

    live = ben.api.call("listClaims", query={"project": project.id, "live": "true"}).expect(200).json()["items"]
    bens = only([c for c in live if c["resource_key"] == held["resource_key"]], "live claim on 4 Recommendation")
    assert (bens["holder"]["member"]["id"], bens["holder"]["session"]["id"]) == (ben.id, bens_session)
    assert bens["fencing_token"] > held["fencing_token"]
    shown = ben.api.call("getHandoff", path={"handoffId": offered["id"]}).expect(200).json()
    notes = [shown["context"][field] for field in ("current_state", "next_steps")]
    assert [(note["text"], note["author"]["id"]) for note in notes] == [(STATE, ana.id), (NEXT, ana.id)]

    entries = journal(acme.admin.api, project=project.id)
    proposed, accepted = (
        entry(entries, "handoff.proposed", offered["id"]),
        entry(entries, "handoff.accepted", offered["id"]),
    )
    assert (proposed["attribution"]["member"]["id"], proposed["attribution"]["session"]["id"]) == (ana.id, anas_session)
    assert (accepted["attribution"]["member"]["id"], accepted["attribution"]["session"]["id"]) == (ben.id, bens_session)
