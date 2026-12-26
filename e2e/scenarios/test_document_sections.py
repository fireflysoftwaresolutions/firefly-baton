"""Two agents on one document's sections (R43.2, R46.3, D519): sections overlap by their heading paths, a claim on
the whole document overlaps every section, and a request that waits counts its own session's earlier waiter.

Ana drafts the market study with Claude Cowork; Ben works on it with Claude in claude.ai. Both reach baton only
through ``/mcp``; the document is in the EU fee launch project's SharePoint library, so the claims are advisory.
"""

# ruff: noqa: F811 (the scenarios take the fixtures they import from test_document_handoff)
from __future__ import annotations

from typing import Any

import pytest

from baton_protocol.ids import decode
from e2e.harness.world import Acme, DocumentSeat
from e2e.scenarios.steps import get_claim, journal, only
from e2e.scenarios.test_document_handoff import (  # noqa: F401 (pytest fixtures)
    ana_cowork,
    ben_chat,
    claude_connectors,
    ok,
    open_session,
)

STUDY = "https://acme.sharepoint.com/sites/eu-fee/Shared%20Documents/market-study.docx"


def study(session: str, *heading: str) -> dict[str, Any]:
    """A claim with wait on one heading path of the study, or on the whole document with no heading."""
    if heading:
        part = {"scheme": "heading", "path": list(heading), "label": "/".join(heading)}
        resource: dict[str, Any] = {"kind": "doc_part", "uri": STUDY, "part": part}
    else:
        resource = {"kind": "doc", "uri": STUDY}
    return {"session": session, "resource": resource, "mode": "exclusive", "wait": True}


@pytest.mark.criteria("AC-206")
async def test_bens_agent_waits_behind_anas_section_is_granted_another_and_the_whole_document_waits_behind_both(
    acme: Acme, ana_cowork: DocumentSeat, ben_chat: DocumentSeat
) -> None:
    async with ana_cowork.connector() as anas_claude, ben_chat.connector() as bens_claude:
        anas_session = await open_session(anas_claude, ana_cowork, "Claude Cowork")
        bens_session = await open_session(bens_claude, ben_chat, "Claude")
        europe = ok(await anas_claude.call("baton_claim", study(anas_session, "Market sizing", "Europe")))["claim"]
        assert europe["state"] == "granted"

        spain_answer = await bens_claude.call("baton_claim", study(bens_session, "Market sizing", "Europe", "Spain"))
        spain = ok(spain_answer)
        asia = ok(await bens_claude.call("baton_claim", study(bens_session, "Market sizing", "Asia")))["claim"]
        whole = ok(await bens_claude.call("baton_claim", study(bens_session)))["claim"]

        assert (spain["claim"]["state"], [c["claim"] for c in spain["conflicts"]]) == ("waiting", [europe["id"]])
        assert "Market sizing/Europe" in spain_answer.text, spain_answer.text
        assert asia["state"] == "granted"
        assert (whole["state"], get_claim(ben_chat.member.api, whole["id"])["queue_position"]) == ("waiting", 2)

        released = await anas_claude.call(
            "baton_release", {"session": anas_session, "claim": europe["id"], "fencing_token": europe["fencing_token"]}
        )
        ok(released)
        api = ben_chat.member.api
        granted = [get_claim(api, spain["claim"]["id"]), get_claim(api, whole["id"])]
        assert [claim["state"] for claim in granted] == ["granted", "granted"]
        assert 0 < granted[0]["fencing_token"] < granted[1]["fencing_token"], "Spain first, then the whole document"
    queued = [
        e for e in journal(api, project=ben_chat.project.id, type="claim.queued") if e["subject"]["id"] == whole["id"]
    ]
    blocked_by = only(queued, "queue entry of the whole document")["payload"]["blocked_by"]
    assert blocked_by == [str(decode(europe["id"], "clm")), str(decode(spain["claim"]["id"], "clm"))]
