"""Imported text keeps its authors, through the whole server on PostgreSQL 17 with real tokens.

An admin imports a handoff repository that two other people wrote (Ana and Ben, mapped to their members) on the
one-hour admin token, which holds the ``admin``, ``read`` and ``import`` scopes and no ``work`` scope. Every text devkit
holds is stored as its original member wrote it (a reason as its changelog entry's member wrote it), a record devkit
names nobody for is created and written by nobody (D371, D372), each journal entry stays the importing admin's with
trust ``imported``, and an initiative's items and documents import on the ``import`` scope alone. An audit record
is the audit trail of the member its chain's machine maps to, whatever actor the record names (D653).
"""

from __future__ import annotations

import asyncio
import json
import shutil
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx2
import pytest
import pytest_asyncio

from baton_import import ImportOutcome, run_import
from baton_protocol.ids import encode
from baton_server.identity.application.device_login import ADMIN_SCOPES
from baton_server.identity.domain.tokens import AGENT_SCOPES, TokenKind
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
from packages.server.tests.unit.devkit.fakes import line, v2

pytestmark = pytest.mark.asyncio(loop_scope="module")

FIXTURE = Path(__file__).resolve().parents[3] / "devkit-import" / "tests" / "fixtures" / "handoff"
ANA, BEN = "ana@m-a1b2c3d4", "ben@m-e5f6g7h8"
NO_AUTHOR_ITEM, NO_AUTHOR_PLAN = "T-iabc00gggggg", "P-iabc00ffffff"
OTHER_ACTOR_CHAIN = f"{ANA}/2026-12"


def other_actor_month() -> list[dict[str, Any]]:
    """A month of Ana's machine whose approvals name Carol as actor, whom no identity map names."""
    records, prev = [], ""
    for n in (1, 2):
        record = v2(
            n, prev, action="plan.approve", time=f"2026-12-0{n}T10:00:00Z", actor={"user": "carol", "host": "desk"}
        )
        records.append(record)
        prev = record["hash"]
    return records


class ImportProblem(Exception):  # noqa: N818 (named for what it carries, as the SDK's BatonProblemError)
    """A problem answer with its HTTP status and details, which the importer reads (an ``import-open``)."""

    def __init__(self, status: int, problem: dict[str, Any]) -> None:
        super().__init__(f"{status}: {problem}")
        self.status = status
        self.problem = problem


class ImportClient:
    """The importer's client (``request(method, path, json=, idempotency_key=)``) on one token; it runs in a thread
    of its own, so the server keeps serving on the test's event loop."""

    def __init__(self, url: str, token: str) -> None:
        self._client = httpx2.Client(
            base_url=url, headers={"Authorization": f"Bearer {token}"}, timeout=httpx2.Timeout(60.0)
        )

    def request(self, method: str, path: str, *, json: object = None, idempotency_key: str | None = None) -> Any:
        headers = {"Idempotency-Key": idempotency_key} if idempotency_key else {}
        answer = self._client.request(method, path, json=json, headers=headers)
        if answer.status_code >= 400:
            raise ImportProblem(answer.status_code, answer.json())
        return answer


@dataclass(frozen=True)
class Imported:
    outcome: ImportOutcome
    importer: uuid.UUID
    ana: Member
    ben: Member
    reader: str


def handoff(target: Path) -> Path:
    """The fixture repository, plus a plan and an item whose files name nobody (no ``created_by``, no changelog)."""
    root = Path(shutil.copytree(FIXTURE, target))
    (root / "plans" / "globex" / "billing" / "2026-11-21-settlement.md").write_text(
        f"---\nid: {NO_AUTHOR_PLAN}\ntitle: Settlement report\nkind: plan\nscope: globex/billing\nstatus: draft\n"
        "version: 1\nbody_sha: 0000000000000000\ncreated: 2026-11-21T08:00:00Z\nsupersedes:\n---\n"
        "# Settlement report\n\nOne report a day for finance.\n",
        encoding="utf-8",
    )
    (root / "items" / "globex" / "billing" / f"{NO_AUTHOR_ITEM}.md").write_text(
        f"---\nid: {NO_AUTHOR_ITEM}\ntype: task\ntitle: Daily settlement file\nscope: globex/billing\nstatus: todo\n"
        "bucket: next\npriority: normal\nassignee:\nclaimed_by:\nclaimed_at:\nlock_expires:\ndue:\nlinks: []\n"
        "version: 1\ncreated: 2026-11-21T08:00:00Z\nupdated: 2026-11-21T08:00:00Z\n---\n"
        "# Daily settlement file\n\nFinance reads it at nine.\n",
        encoding="utf-8",
    )
    (root / "audit" / f"{OTHER_ACTOR_CHAIN}.jsonl").write_bytes(b"".join(line(r) for r in other_actor_month()))
    return root


@pytest_asyncio.fixture(loop_scope="module")
async def imported(
    baton: Any,
    application: Running,  # noqa: F811 - the running server's fixture
    organization: Organization,  # noqa: F811 - the running server's fixture
    issue: Callable[..., Any],  # noqa: F811 - the running server's fixture
    tmp_path: Path,
) -> Imported:
    ana = await add_member(baton, organization, "Ana")
    ben = await add_member(baton, organization, "Ben")
    admin = await issue(organization, kind=TokenKind.ADMIN, scopes=ADMIN_SCOPES)
    identity_map = {ANA: {"member": encode("mbr", ana.member_id)}, BEN: {"member": encode("mbr", ben.member_id)}}
    root = handoff(tmp_path / ".handoff")
    outcome = await asyncio.to_thread(
        run_import, ImportClient(application.url, admin), root, dry_run=False, identity_map=identity_map
    )
    reader = await issue(organization, kind=TokenKind.DEVICE, scopes=AGENT_SCOPES)
    return Imported(outcome, organization.member_id, ana, ben, reader)


async def read(url: str, token: str, path: str, **query: Any) -> Any:
    async with http(token) as client:
        answer = await client.get(f"{url}{path}", params=query)
    assert answer.status_code == 200, answer.text
    return answer.json()


def mbr(member: Member | uuid.UUID) -> str:
    return encode("mbr", member.member_id if isinstance(member, Member) else member)


async def test_an_initiatives_items_and_documents_import_on_the_admin_tokens_import_scope(
    imported: Imported,
    application: Running,  # noqa: F811 - the running server's fixture
) -> None:
    assert imported.outcome.state == "completed", imported.outcome.report
    refused = [p for p in imported.outcome.report["problems"] if "scope" in p["message"]]
    assert refused == []
    item = await read(application.url, imported.reader, "/v1/items/F-iabc00cccccc")
    assert item["initiative"] is not None


async def test_an_items_texts_name_who_wrote_them_and_its_entries_name_the_importer(
    imported: Imported,
    application: Running,  # noqa: F811 - the running server's fixture
) -> None:
    item = await read(application.url, imported.reader, "/v1/items/T-iabc00aaaaaa")
    assert {text["author"]["id"] for text in item["description"].values() if text is not None} == {mbr(imported.ben)}
    page = await read(application.url, imported.reader, "/v1/items/T-iabc00aaaaaa/changelog", limit=50)
    reasons = {
        entry["reason"]["text"].split()[0]: entry["reason"]["author"]["id"]
        for entry in page["items"]
        if entry["reason"]
    }
    assert reasons == {"name": mbr(imported.ben), "picking": mbr(imported.ana)}
    assert {(entry["attribution"]["member"]["id"], entry["attribution"]["trust"]) for entry in page["items"]} == {
        (mbr(imported.importer), "imported")
    }


async def test_a_record_devkit_names_nobody_for_is_created_and_written_by_nobody(
    imported: Imported,
    baton: Any,
    application: Running,  # noqa: F811 - the running server's fixture
    organization: Organization,  # noqa: F811 - the running server's fixture
) -> None:
    item = await read(application.url, imported.reader, f"/v1/items/{NO_AUTHOR_ITEM}")
    assert [text["author"] for text in item["description"].values() if text is not None] == [None]
    plan = await read(application.url, imported.reader, f"/v1/plans/{NO_AUTHOR_PLAN}")
    assert plan["body"]["author"] is None
    assert plan["owner"]["id"] == mbr(imported.importer)  # the importer answers for its work (D371)
    async with baton.transaction("baton_app", organization.id) as connection:
        created_by = await connection.fetchval(
            "SELECT created_by_member_id FROM work_items WHERE human_id = $1", NO_AUTHOR_ITEM
        )
        revised_by = await connection.fetch(
            "SELECT r.member_id FROM plan_revisions r JOIN plans p ON (p.org_id, p.id) = (r.org_id, r.plan_id) "
            "WHERE p.human_id = $1",
            NO_AUTHOR_PLAN,
        )
    assert (created_by, [row["member_id"] for row in revised_by]) == (None, [None])


async def test_audit_records_naming_another_actor_are_their_machines_members_and_make_no_placeholder(
    imported: Imported,
    baton: Any,
    organization: Organization,  # noqa: F811 - the running server's fixture
) -> None:
    """AC-461: An imported audit record belongs to its chain's member."""
    hashes = [record["hash"] for record in other_actor_month()]
    async with baton.transaction("baton_app", organization.id) as connection:
        rows = await connection.fetch(
            "SELECT payload FROM baton.journal_entries WHERE org_id = $1 AND type = 'imported.audit_record' "
            "AND payload->>'original_hash' = ANY($2::text[]) ORDER BY seq",
            organization.id,
            hashes,
        )
        carol = await connection.fetchval(
            "SELECT count(*) FROM baton.members WHERE org_id = $1 AND placeholder_identity = 'carol@desk'",
            organization.id,
        )
    payloads = [json.loads(row["payload"]) if isinstance(row["payload"], str) else row["payload"] for row in rows]
    assert [(p["original_member"], p["link_checked"]) for p in payloads] == [(str(imported.ana.member_id), True)] * 2
    assert carol == 0
    assert "carol@desk" not in imported.outcome.report["unmapped_identities"]
    lines = [p["message"] for p in imported.outcome.report["problems"] if OTHER_ACTOR_CHAIN in p["message"]]
    assert lines == [
        f"2 audit records of the chain {OTHER_ACTOR_CHAIN} name an actor other than its machine {ANA}; "
        "they are imported as the audit trail of the member that machine maps to"
    ]
