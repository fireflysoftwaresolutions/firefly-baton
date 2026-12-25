"""A playbook adds requirements to its item type's template, never removes them (R16.14, ADR 0034): publishing one
whose steps no longer ask for a check its template requires on a result kind is refused, and nothing is published."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from packages.server.tests.unit.registry.test_registry_services import REASON
from packages.server.tests.web.support import answer, bearer
from packages.server.tests.web.test_registry import Web, catalog, publish, web

__all__ = ["catalog", "web"]  # the web registry's fixtures

PLAYBOOK = Path(__file__).resolve().parents[4] / "contracts" / "playbooks" / "document-generation.v1.json"


def edited(*, peer_review: bool) -> dict[str, Any]:
    """The built-in document playbook as Lea edits it, its peer reviews kept or taken out of every step."""
    playbook = copy.deepcopy(json.loads(PLAYBOOK.read_text(encoding="utf-8")))
    for step in playbook["steps"]:
        if not peer_review:
            step["checks"] = [check for check in step["checks"] if check["kind"] != "peer_review"]
            step["exit_criteria"] = [c for c in step["exit_criteria"] if c["type"] != "checks_passed" or step["checks"]]
    for drop in ("ref", "kind", "name", "version", "meta", "built_in"):
        playbook.pop(drop, None)
    playbook["title"] = "Market study document"
    return playbook


def test_a_document_playbook_that_drops_the_peer_review_is_refused_with_422_and_nothing_is_published(
    web: Web,
) -> None:
    """AC-275 (in part: the API; the console's editor names the problem and offers no publishing): the document type
    requires a peer review of the document version; Lea's document playbook whose steps no longer ask for it is
    refused with 422 naming the requirement, in words and in fields a client places it by, and the playbook has no
    version."""
    refused = publish(web, "ada", "playbook", "market-study-doc", document=edited(peer_review=False), reason=REASON)
    problem = answer(refused, "publishSchemaVersion", 422)
    listed = web.client.get("/v1/schemas/playbook/market-study-doc/versions", headers=bearer("may"))

    assert (problem["detail"], problem["errors"]) == (
        "A playbook can add requirements, never remove them.",
        [
            {
                "pointer": "/document/steps",
                "message": "the document template requires a peer_review check on document_version: no step asks"
                " for it",
                "required_check": {"item_type": "document", "kind": "peer_review", "on": "document_version"},
            }
        ],
    )
    assert listed.status_code == 404 or listed.json()["items"] == []


def test_a_document_playbook_that_keeps_the_peer_review_is_published(web: Web) -> None:
    """The same edit with the peer reviews kept is published."""
    published = publish(web, "ada", "playbook", "market-study-doc", document=edited(peer_review=True), reason=REASON)

    assert answer(published, "publishSchemaVersion", 201)["ref"] == "org:playbook/market-study-doc@1"
