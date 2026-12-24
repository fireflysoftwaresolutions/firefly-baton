"""An approval keeps the inputs its approver wrote, on PostgreSQL 17 through the running server (D454, R44.7,
AC-427): ``approvals.approver_wrote`` holds result ids and versions, read back now and as of a past moment from the
row and its history, each input named by its title when the approval is read.

The work is a market study: Ana's report on instant payout fees uses Ben's finding "NL fees"; Cara peer-reviews it and
Ben approves it from the console. Later Ben writes "BE fees", which the report also uses: his approval still names only
what he had written when he gave it.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import decode, encode
from baton_server.ledger.application.commands import ApproveResult
from baton_server.ledger.application.results import ResultService
from baton_server.shared.kernel.attribution import TrustLevel
from baton_server.shared.kernel.principal import OrgRole, Principal, PrincipalKind, Scope, Surface
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Member,
    Running,
    add_member,
    application,
    issue,
    organization,
    port,
)
from packages.server.tests.mcp.support import http
from packages.server.tests.mcp.test_who_does_what import join_team

pytestmark = pytest.mark.asyncio(loop_scope="module")

REPORT = {
    "uri": "https://docs.acme.example/reports/instant-payout-fees.docx",
    "document_version_id": "v6",
    "content_hash": "ab" * 32,
}


async def posted(rest: Any, url: str, body: dict[str, Any]) -> dict[str, Any]:
    answer = await rest.post(url, json=body, headers={"Idempotency-Key": uuid.uuid4().hex})
    assert answer.status_code in (200, 201), (url, answer.status_code, answer.text[:300])
    return dict(answer.json())


def fees(org: Organization, country: str) -> dict[str, Any]:
    page = f"https://fees.example.org/{country.lower()}/instant-payouts"
    passage = f"Instant payouts in {country} carry a fee of 1.5 percent."
    return {
        "statement": f"{country} merchants pay 1.5 percent on instant payouts.",
        "confidence": "high",
        "topic": f"topic:{country} fees",
        "project": encode("prj", org.project_id),
        "citations": [
            {
                "uri": page,
                "retrieved_at": "2026-12-20T16:05:00Z",
                "selector": {"type": "TextQuoteSelector", "exact": passage},
            }
        ],
    }


def in_console(org: Organization, member: Member) -> Principal:
    """The member in the console: an approval there is the person's own."""
    return Principal(
        org_id=org.id,
        kind=PrincipalKind.MEMBER,
        scopes=frozenset(Scope) - {Scope.ADMIN},
        trust=TrustLevel.CONSOLE,
        surface=Surface.CONSOLE,
        member_id=member.member_id,
        console_session_id=uuid.uuid4(),
        org_role=OrgRole.MEMBER,
    )


async def test_an_approval_keeps_what_its_approver_wrote_as_it_was_now_and_as_of_its_moment(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    await join_team(baton, organization)
    ben, cara = await add_member(baton, organization, "Ben"), await add_member(baton, organization, "Cara")
    ana, bens, caras = (
        await issue(organization),
        await issue(organization, member=ben),
        await issue(organization, member=cara),
    )
    url, project = application.url, encode("prj", organization.project_id)
    async with http(bens) as rest:
        nl = (await posted(rest, f"{url}/v1/findings", fees(organization, "NL")))["result"]["id"]
    async with http(ana) as rest:
        report = (await posted(rest, f"{url}/v1/results", {"kind": "report", "details": REPORT, "project": project}))[
            "id"
        ]
        derived = {"from": f"document:{report}", "relation": "wasDerivedFrom", "to": f"finding:{nl}"}
        await posted(rest, f"{url}/v1/trace/links", derived)
    async with http(caras) as rest:
        review = await posted(rest, f"{url}/v1/results/{report}/checks", {"kind": "peer_review", "outcome": "passed"})
    service = application.bean(ResultService)
    approve = ApproveResult(
        in_console(organization, ben), decode(report, "res"), evidence=(decode(review["id"], "chk"),), covers_version=2
    )
    await application.in_unit(organization.id, ben.member_id, lambda: service.decide(approve))
    async with http(ana) as rest:
        moment = (await rest.get(f"{url}/v1/results/{report}")).headers["Baton-Journal-Position"]
    async with http(bens) as rest:
        be = (await posted(rest, f"{url}/v1/findings", fees(organization, "BE")))["result"]["id"]
    async with http(ana) as rest:
        await posted(rest, f"{url}/v1/trace/links", {**derived, "to": f"finding:{be}"})
        reads = [await rest.get(f"{url}/v1/results/{report}", params=params) for params in ({}, {"as_of": moment})]
    assert [answer.status_code for answer in reads] == [200, 200], reads[1].text
    kept = {"count": 1, "inputs": [{"result": {"id": nl, "kind": "finding", "title": "NL fees"}, "version": 1}]}
    assert [[a.get("approver_wrote") for a in answer.json()["approvals"]] for answer in reads] == [[kept], [kept]]
    async with baton.transaction("baton_app", organization.id) as connection:
        stored = await connection.fetchval(
            "SELECT approver_wrote::text FROM approvals WHERE org_id = $1 AND target_id = $2",
            organization.id,
            decode(report, "res"),
        )
    assert stored is not None
    assert (str(decode(nl, "res")) in stored, "NL fees" in stored) == (True, False)
