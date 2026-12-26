"""An imported audit chain the organization holds cannot be restarted with another past, through the whole server on
PostgreSQL 17 (C-MG-04): each import's chain check starts from the head the organization's earlier imports applied,
read from the database. Another record at a held position refuses its batch by chain and position; an import resumed
after an abandon counts what the abandoned one applied unchanged; and records that go on from the held head are
verified only because they seal to the organization's record before them.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio

from baton_import import plan_import, run_import
from baton_protocol.ids import encode
from baton_server.identity.application.device_login import ADMIN_SCOPES
from baton_server.identity.domain.tokens import TokenKind
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_import_attribution import ImportClient, ImportProblem
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    application,
    issue,
    organization,
    port,
)
from packages.server.tests.unit.devkit.fakes import MACHINE, chain_lines, line, v2

pytestmark = pytest.mark.asyncio(loop_scope="module")

CHAIN = f"{MACHINE}/2026-11"
MONTH = f"audit/{CHAIN}.jsonl"


def month(root: Path, lines: list[bytes]) -> Path:
    """A handoff repository that holds one machine's month of audit records."""
    path = root / MONTH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"".join(lines))
    return root


def forked(count: int, position: int) -> list[bytes]:
    """``chain_lines(count)`` with other records from ``position`` on, each sealed to the one before it."""
    lines = chain_lines(position - 1)
    head = json.loads(lines[-1])["hash"] if lines else ""
    for n in range(position, count + 1):
        record = v2(n, head, action="item.delete")
        lines.append(line(record))
        head = record["hash"]
    return lines


def own(organization: Organization) -> dict[str, dict[str, str]]:  # noqa: F811 - the running server's fixture
    """The identity map of the admin's import of their own machine's audit trail."""
    return {MACHINE: {"member": encode("mbr", organization.member_id)}}


def wire(root: Path) -> list[dict[str, Any]]:
    return [record.wire() for record in plan_import(root).records if record.kind == "audit_record"]


@pytest_asyncio.fixture(loop_scope="module")
async def admin(
    application: Running,  # noqa: F811 - the running server's fixture
    organization: Organization,  # noqa: F811 - the running server's fixture
    issue: Callable[..., Any],  # noqa: F811 - the running server's fixture
) -> ImportClient:
    token = await issue(organization, kind=TokenKind.ADMIN, scopes=ADMIN_SCOPES)
    return ImportClient(application.url, token)


async def imported(baton: Any, organization: Organization) -> list[tuple[str, bool, bool]]:  # noqa: F811
    """The organization's ``imported.audit_record`` entries in journal order: (original hash, hash and link checked)."""
    async with baton.transaction("baton_app", organization.id) as connection:
        rows = await connection.fetch(
            "SELECT payload FROM baton.journal_entries WHERE org_id = $1 AND type = 'imported.audit_record' "
            "ORDER BY seq",
            organization.id,
        )
    payloads = [json.loads(row["payload"]) if isinstance(row["payload"], str) else row["payload"] for row in rows]
    return [(p["original_hash"], p["hash_checked"], p["link_checked"]) for p in payloads]


async def call(client: ImportClient, method: str, path: str, body: object = None, key: str | None = None) -> Any:
    """One request in a thread of its own, so the server keeps serving on the test's event loop."""
    answer = await asyncio.to_thread(client.request, method, path, json=body, idempotency_key=key)
    return answer.json()


async def opened(client: ImportClient, source_ref: str, identity_map: dict[str, dict[str, str]]) -> str:
    body = {"source_system": "devkit", "source_ref": source_ref, "dry_run": False, "identity_map": identity_map}
    return str((await call(client, "POST", "/v1/imports", body, key=f"open:{source_ref}"))["id"])


@pytest.mark.parametrize("position", [1, 3])
async def test_another_record_at_a_held_position_refuses_its_batch_by_chain_and_position(
    baton: Any,
    admin: ImportClient,
    organization: Organization,  # noqa: F811 - the running server's fixture
    tmp_path: Path,
    position: int,
) -> None:
    mapped = own(organization)
    held = await asyncio.to_thread(
        run_import, admin, month(tmp_path / "held", chain_lines(4)), dry_run=False, identity_map=mapped
    )
    assert held.state == "completed", held.report
    before = await imported(baton, organization)
    with pytest.raises(ImportProblem) as refused:
        await asyncio.to_thread(
            run_import, admin, month(tmp_path / "forged", forked(4, position)), dry_run=False, identity_map=mapped
        )
    problem = refused.value.problem
    assert (refused.value.status, problem["type"].rsplit("/", 1)[-1]) == (409, "import-chain-broken")
    assert (problem["chain"], problem["position"]) == (CHAIN, position)
    assert await imported(baton, organization) == before  # nothing of the forged month is journaled
    still = (await call(admin, "GET", "/v1/imports"))["items"][0]
    assert (still["state"], still["report"]["counts"]) == ("open", {})


async def test_a_resume_after_an_abandon_and_an_import_that_goes_on_extend_the_held_chain_verified(
    baton: Any,
    admin: ImportClient,
    organization: Organization,  # noqa: F811 - the running server's fixture
    tmp_path: Path,
) -> None:
    root = month(tmp_path / "month", chain_lines(6))
    records = wire(root)
    mapped = own(organization)
    stopped = await opened(admin, "fp:stopped", mapped)
    await call(admin, "POST", f"/v1/imports/{stopped}/batches", {"records": records[:3]}, key="batch:stopped")
    await call(admin, "POST", f"/v1/imports/{stopped}:abandon", None, key="abandon:stopped")
    resumed = await asyncio.to_thread(run_import, admin, root, dry_run=False, identity_map=mapped)
    assert resumed.report["counts"]["audit_record"] == {"created": 3, "updated": 0, "unchanged": 3, "skipped": 0}
    longer = wire(month(root, chain_lines(8)))
    goes_on = await opened(admin, "fp:goes-on", mapped)
    report = await call(admin, "POST", f"/v1/imports/{goes_on}/batches", {"records": longer[6:]}, key="batch:goes-on")
    assert (report["counts"]["audit_record"]["created"], report["unverified_audit_records"]) == (2, 0)
    entries = await imported(baton, organization)
    assert [hash_ for hash_, _, _ in entries] == [r["payload"]["record"]["hash"] for r in longer]
    assert {(hashed, linked) for _, hashed, linked in entries} == {(True, True)}
