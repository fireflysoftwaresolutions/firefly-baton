"""The ledger's records read as of a past moment on PostgreSQL 17 through the running server (ADR 0036, R51): a
result's approvals, the newest version of each dataset an analysis read (its ``input_changed`` mark), and the newest
live result of a ``commit:`` and a ``file:`` node (a finding's ``used_by``), as they stood at a journal position.

The examples are a data team's churn analysis on the orders dataset, approved once a reviewer validated the dataset
version it read and marked once a newer version arrived, and a finding about tax rounding that a commit and a file
were derived from, before the commit was rebased and the file moved.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx2
import pytest

from baton_protocol.ids import decode, encode
from baton_server.identity.application.device_login import ADMIN_SCOPES
from baton_server.identity.domain.tokens import TokenKind
from baton_server.journal.application.api import Journal
from baton_server.ledger.application.ports import FindingRepository
from baton_server.shared.kernel.principal import Scope
from baton_server.shared.kernel.transactions import TransactionSettings
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.units import in_unit
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    add_member,
    application,
    issue,
    organization,
    port,
    start_session,
)
from packages.server.tests.mcp.support import http

pytestmark = pytest.mark.asyncio(loop_scope="module")

ORDERS = {"namespace": "postgres://db.acme.example:5432", "name": "sales.public.orders"}
FIRST_SHA, REBASED_SHA = "1" * 40, "2" * 40
BLOB = "b" * 40


def once(name: str) -> dict[str, str]:
    """The headers of a write retried safely under ``name``."""
    return {"Idempotency-Key": name.replace(" ", "-")}


async def recorded(rest: httpx2.AsyncClient, url: str, org: Organization, name: str, **body: Any) -> str:
    """Record a result of the organization's project under ``name``; answers its id."""
    answer = await rest.post(
        f"{url}/v1/results", json={"project": encode("prj", org.project_id), **body}, headers=once(name)
    )
    assert answer.status_code == 201, answer.text
    return answer.json()["id"]


def dataset_version(tool_ref: str, row_count: int) -> dict[str, Any]:
    details = {"dataset": ORDERS, "tool": "lakefs", "tool_ref": tool_ref, "row_count": row_count}
    return {"kind": "dataset_version", "details": {**details, "schema_digest": "a" * 64}}


async def position(rest: httpx2.AsyncClient, url: str) -> int:
    return int((await rest.get(url)).headers["Baton-Journal-Position"])


async def test_an_approval_and_a_newer_dataset_version_are_absent_as_of_the_moment_before_them(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    analyst = await issue(organization)
    ben = await add_member(baton, organization, "Ben")
    reviewer = await issue(organization, member=ben)
    approver = await issue(organization, kind=TokenKind.ADMIN, scopes=ADMIN_SCOPES | {Scope.LEDGER}, member=ben)
    url = application.url
    async with http(analyst) as rest:
        version = await recorded(rest, url, organization, "orders v1", **dataset_version("c0ffee01", 48120))
        analysis = await recorded(
            rest,
            url,
            organization,
            "churn analysis",
            kind="analysis",
            details={
                "inputs": [version],
                "method_uri": "https://notebooks.acme.example/churn/2026-12.sql",
                "method_sha256": "c" * 64,
                "language": "sql",
                "output_digest": "d" * 64,
            },
        )
    async with http(reviewer) as rest:
        validated = await rest.post(
            f"{url}/v1/results/{version}/checks",
            json={
                "kind": "data_validation",
                "outcome": "passed",
                "evidence": {
                    "validator": "great_expectations",
                    "rules": [{"name": "no null ids", "outcome": "passed"}],
                },
            },
            headers=once("validate orders v1"),
        )
        assert validated.status_code == 201, validated.text
        then = await position(rest, f"{url}/v1/results/{version}")
    async with http(approver) as rest:
        approved = await rest.post(
            f"{url}/v1/results/{version}:approve",
            json={"evidence": [validated.json()["id"]], "reason": "The ids and totals match the warehouse"},
            headers=once("approve orders v1"),
        )
        assert approved.status_code == 201, approved.text
    async with http(analyst) as rest:
        newer = await recorded(rest, url, organization, "orders v2", **dataset_version("c0ffee02", 49007))
        at = {"as_of": str(then)}
        versions = [await rest.get(f"{url}/v1/results/{version}", params=params) for params in (at, {})]
        analyses = [await rest.get(f"{url}/v1/results/{analysis}", params=params) for params in (at, {})]
    assert [answer.status_code for answer in (*versions, *analyses)] == [200] * 4, versions[0].text
    assert [[a["id"] for a in answer.json()["approvals"]] for answer in versions] == [[], [approved.json()["id"]]]
    assert [answer.json()["state"] for answer in versions] == ["passed", "approved"]
    assert [[(m["mark"], m["because"]) for m in answer.json()["marks"]] for answer in analyses] == [
        [],
        [("input_changed", newer)],
    ]
    assert [answer.headers["Baton-Journal-Position"] for answer in (versions[0], analyses[0])] == [str(then)] * 2
    assert all("Baton-As-Of" in answer.headers for answer in (versions[0], analyses[0]))
    assert "Baton-As-Of" not in versions[1].headers


async def test_a_findings_used_by_names_the_commit_and_file_results_live_at_the_moment(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    start_session: Callable[..., Any],  # noqa: F811
) -> None:
    """A ``commit:`` node names its newest live result by SHA and a ``file:`` node by content hash: as of the moment
    the commit and the file were derived from the finding, those first results; now the rebased commit superseded the
    first (its SHA has no live result) and the same content lives at a new path. The session that made the commit
    records it and its rebase, as only the producing session replaces a result."""
    device = await issue(organization)
    token = await issue(organization, kind=TokenKind.SESSION, session_id=await start_session(device, organization))
    url = application.url
    repository = encode("src", organization.source_id)
    async with http(token) as rest:
        found = await rest.post(
            f"{url}/v1/findings",
            json={
                "statement": "Rounding tax per line loses a cent on about 3 percent of orders.",
                "confidence": "high",
                "project": encode("prj", organization.project_id),
                "citations": [
                    {
                        "uri": "https://wiki.acme.example/finance/tax-rounding-audit",
                        "retrieved_at": "2026-12-20T09:30:00Z",
                        "selector": {"type": "TextQuoteSelector", "exact": "one cent short on 312 of 10,400 orders"},
                    }
                ],
            },
            headers=once("rounding finding"),
        )
        assert found.status_code == 201, found.text
        finding = found.json()["result"]["id"]
        commit = await recorded(
            rest, url, organization, "first commit", kind="commit", details={"repository": repository, "sha": FIRST_SHA}
        )
        file = await recorded(
            rest,
            url,
            organization,
            "first file",
            kind="file",
            details={"repository": repository, "path": "billing/tax.py", "content_hash": BLOB},
        )
        for node, name in ((f"commit:{FIRST_SHA}", "derive commit"), (f"file:{BLOB}", "derive file")):
            link = await rest.post(
                f"{url}/v1/trace/links",
                json={"from": node, "relation": "wasDerivedFrom", "to": f"finding:{finding}"},
                headers=once(name),
            )
            assert link.status_code == 201, link.text
        then = await position(rest, f"{url}/v1/findings/{finding}")
        await recorded(
            rest,
            url,
            organization,
            "rebased commit",
            kind="commit",
            details={"repository": repository, "sha": REBASED_SHA},
            supersedes=commit,
        )
        moved = await recorded(
            rest,
            url,
            organization,
            "moved file",
            kind="file",
            details={"repository": repository, "path": "billing/rounding.py", "content_hash": BLOB},
        )
        read = [await rest.get(f"{url}/v1/findings/{finding}", params=params) for params in ({"as_of": str(then)}, {})]
    assert [answer.status_code for answer in read] == [200, 200], read[0].text
    assert [set(answer.json()["used_by"]) for answer in read] == [{commit, file}, {moved}]
    assert read[0].headers["Baton-Journal-Position"] == str(then)
    assert "Baton-As-Of" in read[0].headers


async def test_a_finding_recorded_after_the_moment_is_absent_from_the_findings_read_as_of_it(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
) -> None:
    """``FindingRepository.many`` as of a moment answers only the findings recorded by then.

    Through the API its past and present answers cannot differ: a finding's row is written once, in the unit that
    records its result, and never changes (its citations' outcomes come from the insert-only checks, read as of the
    moment on their own), and every reader asks for it only after the result itself was read as of the moment, which
    answers 404 ``did_not_exist_as_of`` for a finding recorded later. So the repository is read here directly."""
    token = await issue(organization)
    url = application.url

    def iberian(statement: str) -> dict[str, Any]:
        return {
            "statement": statement,
            "project": encode("prj", organization.project_id),
            "citations": [
                {
                    "uri": "https://stats.example.org/heat-pumps/iberia-2025",
                    "retrieved_at": "2026-12-21T10:00:00Z",
                    "selector": {"type": "TextQuoteSelector", "exact": statement},
                }
            ],
        }

    async with http(token) as rest:
        earlier = await rest.post(
            f"{url}/v1/findings",
            json=iberian("Heat pump installs in Spain rose by a quarter in 2025."),
            headers=once("earlier finding"),
        )
        assert earlier.status_code == 201, earlier.text
        then = await position(rest, f"{url}/v1/findings/{earlier.json()['result']['id']}")
        later = await rest.post(
            f"{url}/v1/findings",
            json=iberian("Heat pump installs in Portugal doubled in 2025."),
            headers=once("later finding"),
        )
        assert later.status_code == 201, later.text
    findings = [answer.json()["result"]["id"] for answer in (earlier, later)]
    repository, journal = application.bean(FindingRepository), application.bean(Journal)
    wanted = [decode(found, "res") for found in findings]

    async def read(at: int | None) -> set[str]:
        moment = await journal.resolve_as_of(organization.id, at) if at is not None else None
        return {encode("res", key) for key in await repository.many(organization.id, wanted, moment=moment)}

    settings = TransactionSettings(organization.id, organization.member_id, "req-findings-as-of")
    past = await in_unit(settings, lambda: read(then), snapshot=True)
    now = await in_unit(settings, lambda: read(None), snapshot=True)
    assert (past, now) == ({findings[0]}, set(findings))
