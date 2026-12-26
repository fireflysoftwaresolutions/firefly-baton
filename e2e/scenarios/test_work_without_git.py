"""A project with no repository works end to end (R41.6): an item, a claim on a named question and a cited finding,
then the next session's briefing, and nothing asks for a repository."""

# ruff: noqa: F811 (the scenarios take the fixtures they import from test_document_handoff)
from __future__ import annotations

import json
from collections.abc import Iterator

import pytest

from e2e.harness.world import CONNECTOR_SCOPES, Acme, DocumentSeat, Project, document_seat
from e2e.scenarios.test_document_handoff import claude_connectors, ok, open_session, revoke_connector  # noqa: F401

KEY = "acme/market-study-eu"
WITH_LEDGER = (*CONNECTOR_SCOPES, "ledger")  # findings and activities are the ledger's
QUESTION = "question:eu-pricing-de"
CITATION = {
    "uri": "https://www.bundesbank.de/resource/blob/payments-study-2026.pdf",
    "retrieved_at": "2026-12-24T09:00:00Z",
    "selector": {"type": "TextQuoteSelector", "exact": "German merchants paid 0.25% on debit cards"},
}


@pytest.fixture
def market_study(acme: Acme) -> Project:
    """Lea's project with no source: no repository, no folder, no library."""
    if KEY not in acme.projects:
        lea = acme.members["lea"].api
        body = {"key": KEY, "name": "EU market study", "team": acme.team_id}
        created = lea.call("createProject", body=body).expect(201).json()
        acme.projects[KEY] = Project(KEY, created["id"], "")
    return acme.projects[KEY]


@pytest.fixture
def ana_cowork_on_the_study(acme: Acme, claude_connectors: None, market_study: Project) -> Iterator[DocumentSeat]:
    taken = document_seat(acme, "ana", "Claude Cowork", project=KEY, scopes=WITH_LEDGER)
    yield taken
    revoke_connector(taken)


@pytest.mark.criteria("AC-201")
async def test_a_project_with_no_repository_takes_an_item_a_claim_and_a_finding_and_briefs_the_next_session(
    acme: Acme, market_study: Project, ana_cowork_on_the_study: DocumentSeat
) -> None:
    seat = ana_cowork_on_the_study
    sources = acme.members["lea"].api.call("listBindings", path={"projectId": market_study.id}).expect(200)
    assert sources.body == [], "the project has no source"
    texts: list[str] = []
    async with seat.connector() as claude:
        session = await open_session(claude, seat, "Claude Cowork")
        task = {
            "type": "research",
            "project": market_study.id,
            "title": "German card fees",
            "assignee_member": seat.member.id,
            "bucket": "now",  # the briefing lists its member's Now items
        }
        added = await claude.call("baton_task_add", task)
        item = str(ok(added)["id"])
        question = {"kind": "named", "named": QUESTION}
        claimed = await claude.call(
            "baton_claim", {"session": session, "resource": question, "mode": "exclusive", "reason": "German prices"}
        )
        assert ok(claimed)["claim"]["state"] == "granted"
        recorded = await claude.call(
            "baton_finding_record",
            {
                "session": session,
                "statement": "German merchants pay about 0.25% on debit cards",
                "confidence": "medium",
                "topic": QUESTION,
                "citations": [CITATION],
            },
        )
        ok(recorded)
        texts += [added.text, claimed.text, recorded.text]

    # Her next session: a new chat while the first one idles, as a Cowork chat does; nothing ended its claim.
    async with seat.connector() as claude:
        briefing = await claude.call("baton_session", {"project": KEY, "agent_label": "Claude Cowork"})
        shown = json.dumps(ok(briefing))
        texts.append(briefing.text)
    assert item in shown, briefing.text
    assert f"- {QUESTION} (exclusive)" in briefing.text.splitlines(), briefing.text
    assert not [text for text in texts if "repository" in text.lower()], texts
