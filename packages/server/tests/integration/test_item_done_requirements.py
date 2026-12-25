"""Done needs the checks and approvals the item's template requires (R41.4, R49.5), through the running server on
PostgreSQL 17: a document item (its template requires a passed peer review on a document version and one
contributor's approval) with its done-when criterion checked is refused done with a reason and no review, naming what
is missing, and stays in progress; once Cara's peer review passed on Ana's version and Ben approved it, done is
allowed."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import decode, encode
from baton_server.ledger.application.commands import ApproveResult
from baton_server.ledger.application.results import ResultService
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_approver_wrote import in_console, posted
from packages.server.tests.integration.test_closed_work_take_requests import Served, confirmed_post
from packages.server.tests.mcp import conftest as served
from packages.server.tests.mcp.conftest import Running, add_member
from packages.server.tests.mcp.support import http
from packages.server.tests.mcp.test_who_does_what import join_team
from packages.server.tests.web.support import answer

pytestmark = pytest.mark.asyncio(loop_scope="module")

port, application, organization, issue = served.port, served.application, served.organization, served.issue

CRITERION = "The approved version is recorded with its hash."
VERSION = {
    "uri": "https://docs.acme.example/reports/instant-payout-fees.docx",
    "document_version_id": "v6",
    "content_hash": "ab" * 32,
}
NO_REVIEW = "the client needs it today"


async def started_document(application: Running, org: Organization, token: str) -> str:
    """Ana's document item with its done-when criterion checked, started: answers its human id."""
    body = {
        "type": "document",
        "title": "Instant payout fees report",
        "project": encode("prj", org.project_id),
        "criteria": [{"text": CRITERION, "checked": True}],
        "fields": {"audience": "Merchant success", "purpose": "Compare instant payout fees across the EU"},
    }
    async with http(token) as rest:
        created = await posted(rest, f"{application.url}/v1/items", body)
    ref = str(created["id"])
    url = f"{application.url}/v1/items/{ref}/transitions"
    started = await confirmed_post(application, org, org.member_id, token, url, {"event": "start"})
    assert answer(started, "transitionItem", 200)["state"] == "in_progress"
    return ref


async def done(application: Running, org: Organization, token: str, ref: str) -> Served:
    url = f"{application.url}/v1/items/{ref}/transitions"
    return await confirmed_post(application, org, org.member_id, token, url, {"event": "done", "reason": NO_REVIEW})


async def test_a_reason_does_not_replace_the_peer_review_and_approval_a_document_requires(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """AC-202 (R41.4, R49.5): Ana marks the document done with the reason "the client needs it today" before any
    review: refused naming the missing peer review and approval, and the item is not done."""
    await join_team(baton, organization)
    ana = await issue(organization)
    ref = await started_document(application, organization, ana)

    refused = answer(await done(application, organization, ana, ref), "transitionItem", 409)

    assert (refused["slug"], refused["missing"]) == (
        "exit-criteria-unmet",
        ["1 passed peer_review check on document_version by someone independent", "1 approval by contributor"],
    )
    # the problem as transitionItem's contract names it: its type, its status and a detail naming the first need
    assert (refused["type"], refused["status"], refused["detail"]) == (
        "https://baton.firefly.dev/problems/exit-criteria-unmet",
        409,
        f"{ref} cannot be done yet: it needs 1 passed peer_review check on document_version by someone independent; "
        "no reason replaces a required check or approval.",
    )
    async with http(ana) as rest:
        assert (await rest.get(f"{application.url}/v1/items/{ref}")).json()["state"] == "in_progress"


async def test_a_document_with_its_peer_review_passed_and_a_contributors_approval_is_done(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """Cara's peer review of Ana's version passed and Ben, a contributor, approved it from the console: done."""
    await join_team(baton, organization)
    ben, cara = await add_member(baton, organization, "Ben"), await add_member(baton, organization, "Cara")
    ana, caras = await issue(organization), await issue(organization, member=cara)
    ref = await started_document(application, organization, ana)
    async with http(ana) as rest:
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
    async with http(caras) as rest:
        review = await posted(
            rest, f"{application.url}/v1/results/{version['id']}/checks", {"kind": "peer_review", "outcome": "passed"}
        )
    async with http(ana) as rest:
        covers = (await rest.get(f"{application.url}/v1/results/{version['id']}")).json()["version"]
    approve = ApproveResult(
        in_console(organization, ben),
        decode(version["id"], "res"),
        evidence=(decode(review["id"], "chk"),),
        covers_version=covers,
    )
    service = application.bean(ResultService)
    await application.in_unit(organization.id, ben.member_id, lambda: service.decide(approve))

    closed = answer(await done(application, organization, ana, ref), "transitionItem", 200)

    assert closed["state"] == "done"


async def test_a_review_by_the_versions_own_author_and_no_approval_still_leave_the_document_open(
    application: Running, organization: Organization, issue: Callable[..., Any], baton: Any
) -> None:
    """Ana's own peer review of her version is not independent, and nobody approved: done still names both."""
    await join_team(baton, organization)
    ana = await issue(organization)
    ref = await started_document(application, organization, ana)
    async with http(ana) as rest:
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
        await posted(
            rest, f"{application.url}/v1/results/{version['id']}/checks", {"kind": "peer_review", "outcome": "passed"}
        )

    refused = answer(await done(application, organization, ana, ref), "transitionItem", 409)

    assert refused["missing"] == [
        "1 passed peer_review check on document_version by someone independent",
        "1 approval by contributor",
    ]
