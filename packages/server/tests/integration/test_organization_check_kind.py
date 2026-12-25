"""AC-248 (R44.3): an organization adds a check kind, through the running server on PostgreSQL 17. An admin publishes
the check kind ``legal_review`` (a check kind's name is a snake_case wire key, so the criterion's ``legal-review`` is
spelled with an underscore) and an item type whose template requires one passed on a document version; an item of
that type is refused done naming ``legal_review`` until Cara's legal review of Ana's version
passes, and is done after it."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.identity.application.device_login import ADMIN_SCOPES
from baton_server.identity.domain.tokens import TokenKind
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_approver_wrote import posted
from packages.server.tests.integration.test_closed_work_take_requests import confirmed_post
from packages.server.tests.integration.test_item_done_requirements import VERSION
from packages.server.tests.mcp import conftest as served
from packages.server.tests.mcp.conftest import Running, add_member
from packages.server.tests.mcp.support import http
from packages.server.tests.mcp.test_who_does_what import join_team
from packages.server.tests.web.support import answer

pytestmark = pytest.mark.asyncio(loop_scope="module")

port, application, organization, issue = served.port, served.application, served.organization, served.issue

REASON = "Contracts go out only after a legal review."
LEGAL_REVIEW = {
    "title": "Legal review",
    "description": "Counsel reviews the document version against the organization's contract rules.",
    "key": "legal_review",
    "independent": True,
    "applies_to": ["document_version"],
    "evidence_schema": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
}


def contract_template(check_kind: str) -> dict[str, Any]:
    return {
        "title": "Contract",
        "description": "A contract sent to a customer.",
        "fields": [],
        "sections": [],
        "done_when": [],
        "required_checks": [{"kind": check_kind, "on": "document_version", "min": 1}],
        "required_approvals": [],
        "result_kinds": [],
        "procedure": "baton:playbook/single-step@1",
    }


async def test_an_item_whose_template_requires_the_organizations_legal_review_is_done_only_once_one_passed(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    await join_team(baton, organization)
    cara = await add_member(baton, organization, "Cara")
    admin = await issue(organization, kind=TokenKind.ADMIN, scopes=ADMIN_SCOPES)
    ana, caras = await issue(organization), await issue(organization, member=cara)
    async with http(admin) as rest:
        kind = await posted(
            rest,
            f"{application.url}/v1/schemas/check-kind/legal_review/versions",
            {"document": LEGAL_REVIEW, "reason": REASON},
        )
        body = {"key": "contract", "name": "Contract", "prefix": "CT", "template": contract_template(kind["name"])}
        await posted(rest, f"{application.url}/v1/item-types", {**body, "reason": REASON})
    async with http(ana) as rest:
        item = await posted(
            rest,
            f"{application.url}/v1/items",
            {"type": "contract", "title": "Acme master services", "project": encode("prj", organization.project_id)},
        )
        ref = str(item["id"])
        transitions = f"{application.url}/v1/items/{ref}/transitions"
        started = await confirmed_post(
            application, organization, organization.member_id, ana, transitions, {"event": "start"}
        )
        assert answer(started, "transitionItem", 200)["state"] == "in_progress"
        version = await posted(
            rest,
            f"{application.url}/v1/results",
            {
                "kind": "document_version",
                "details": VERSION,
                "project": encode("prj", organization.project_id),
                "item": ref,
            },
        )

    def done() -> Any:
        return confirmed_post(application, organization, organization.member_id, ana, transitions, {"event": "done"})

    refused = answer(await done(), "transitionItem", 409)
    async with http(caras) as rest:
        await posted(
            rest, f"{application.url}/v1/results/{version['id']}/checks", {"kind": "legal_review", "outcome": "passed"}
        )
    closed = answer(await done(), "transitionItem", 200)

    assert (refused["slug"], refused["missing"]) == (
        "exit-criteria-unmet",
        ["1 passed legal_review check on document_version by someone independent"],
    )
    assert closed["state"] == "done"
