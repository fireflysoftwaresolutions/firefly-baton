"""Erasing a member keeps every journal she wrote in verifiable, through the whole served application on PostgreSQL 17
(R9.8, R9.10, ADR 0016): her name, email, identity subject, device name and the reasons she wrote leave every view
and export for pseudonyms, while no entry's hashed content ever held them, so each chain still verifies."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from baton_protocol.ids import encode
from baton_server.identity.application.erasure import MemberErasure
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.events import ChainRef, EntryDraft
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_compromised_session_token import admin_console
from packages.server.tests.integration.test_data_requests_flow import (  # noqa: F401 - with a checkpoint sink
    application,
)
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    add_member,
    issue,
    organization,
)

pytestmark = pytest.mark.asyncio(loop_scope="module")

ENTRIES = 2_000
REASONS = 40
NAME = "Ana Ruiz"
SUBJECT = "ana-subject-7f3q"


async def call(served: Running, method: str, path: str, headers: dict[str, str], body: Any = None) -> httpx.Response:
    async with httpx.AsyncClient(base_url=served.url, timeout=30) as client:
        return await client.request(method, path, json=body, headers={**headers, "Idempotency-Key": uuid.uuid4().hex})


async def her_entries(baton: Any, org: Organization, member_id: uuid.UUID) -> int:
    async with baton.transaction("baton_app", org.id) as connection:
        return int(
            await connection.fetchval(
                "SELECT count(*) FROM journal_entries WHERE org_id = $1 AND member_id = $2", org.id, member_id
            )
        )


async def chains_of(baton: Any, org: Organization, member_id: uuid.UUID) -> list[uuid.UUID]:
    """The chains with an entry attributed to the member: the journals her erasure affects."""
    async with baton.transaction("baton_app", org.id) as connection:
        rows = await connection.fetch(
            "SELECT DISTINCT chain_id FROM journal_entries WHERE org_id = $1 AND member_id = $2", org.id, member_id
        )
    return [row["chain_id"] for row in rows]


async def verification(served: Running, admin: dict[str, str], chain: uuid.UUID) -> tuple[bool, str | None, int | None]:
    """``verifyJournal``'s verdict on the chain: whether it verified, the failure and the sequence it names.

    The suite's organization chain never verifies: its fixture entries carry no real hashes (``fixture_entry`` of
    tests/integration/conftest.py), so it fails the same way before and after."""
    answer = await call(served, "POST", "/v1/journal/verifications", admin, {"chain": encode("chn", chain)})
    assert answer.status_code == 200, answer.text
    return answer.json()["verified"], answer.json()["failure"], answer.json()["at_seq"]


async def test_an_erased_members_journals_show_pseudonyms_and_still_verify(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """AC-45: Ana has 2,000 journal entries and wrote 40 claim reasons; once her personal data is erased, no view or
    export shows her name, email, identity subject, device name or reasons, they show a pseudonym, every chain she
    wrote in verifies, and no entry held her name, email, device name or a reason: only her ids and each reason's
    hash."""
    ana = await add_member(baton, organization, NAME)
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE members SET oidc_issuer = 'https://id.example.org/realms/acme', oidc_subject = $3 "
            "WHERE org_id = $1 AND id = $2",
            organization.id,
            ana.member_id,
            SUBJECT,
        )
        email, device_name = await connection.fetchrow(
            "SELECT m.email, d.name FROM members m JOIN devices d ON d.org_id = m.org_id AND d.member_id = m.id "
            "WHERE m.org_id = $1 AND m.id = $2",
            organization.id,
            ana.member_id,
        )
    device = {"Authorization": f"Bearer {await issue(organization, member=ana)}"}
    start = {
        "host_kind": "claude-code",
        "host_session_id": uuid.uuid4().hex,
        "project": encode("prj", organization.project_id),
    }
    started = await call(application, "POST", "/v1/sessions", device, start)
    assert started.status_code == 201, started.text
    agent = {"Authorization": f"Bearer {started.json()['session_token']['token']}"}
    reasons = [f"Ana's own reason {number}: the refund ledger needs its totals checked" for number in range(REASONS)]
    for number, reason in enumerate(reasons):
        resource = {
            "kind": "path",
            "source": encode("src", organization.source_id),
            "patterns": [f"ledger/{number}/**"],
        }
        claimed = await call(
            application, "POST", "/v1/claims", agent, {"resource": resource, "mode": "exclusive", "reason": reason}
        )
        assert claimed.status_code == 200, claimed.text
    async with baton.transaction("baton_app", organization.id) as connection:
        session_id = await connection.fetchval(
            "SELECT id FROM sessions WHERE org_id = $1 AND member_id = $2", organization.id, ana.member_id
        )
    hers = Attribution(
        organization.id,
        TrustLevel.DEVICE_HOOK,
        member_id=ana.member_id,
        agent_id=ana.agent_id,
        device_id=ana.device_id,
        session_id=session_id,
    )
    journal = application.bean(Journal)
    while (missing := ENTRIES - await her_entries(baton, organization, ana.member_id)) > 0:
        edits = [
            EntryDraft("tool.recorded", "session", session_id, {"tool": "Edit", "paths": [f"ledger/{n}.csv"]})
            for n in range(min(missing, 250))
        ]

        async def record(drafts: list[EntryDraft] = edits) -> None:
            await journal.record(
                organization.id,
                ChainRef.project(organization.project_id),
                drafts,
                hers,
                project_id=organization.project_id,
            )

        await application.in_unit(organization.id, ana.member_id, record)
    assert await her_entries(baton, organization, ana.member_id) == ENTRIES
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE members SET status = 'deactivated' WHERE org_id = $1 AND id = $2", organization.id, ana.member_id
        )

    admin = {**await admin_console(application, baton, organization, "Omar"), "X-Baton-Access-Reason": "erasure audit"}
    chains = await chains_of(baton, organization, ana.member_id)
    before = {chain: await verification(application, admin, chain) for chain in chains}
    erasure = application.bean(MemberErasure)
    erased = await application.in_unit(
        organization.id, organization.member_id, lambda: erasure.erase(organization.id, ana.member_id)
    )

    hidden = [NAME, email, SUBJECT, device_name, *reasons]
    views: list[str] = []
    cursor = ""
    while True:
        page = await call(
            application, "GET", f"/v1/journal/entries?member={encode('mbr', ana.member_id)}&limit=500{cursor}", admin
        )
        assert page.status_code == 200, page.text
        views.append(page.text)
        attributions = [item["attribution"] for item in page.json()["items"]]
        assert {a["member"]["display_name"] for a in attributions} == {f"former member {erased.pseudonym_no}"}
        if page.json()["next_cursor"] is None:
            break
        cursor = f"&cursor={page.json()['next_cursor']}"
    member = await call(application, "GET", f"/v1/members/{encode('mbr', ana.member_id)}", admin)
    devices = await call(application, "GET", f"/v1/devices?member={encode('mbr', ana.member_id)}", admin)
    views += [member.text, devices.text]
    async with baton.transaction("baton_app", organization.id) as connection:
        held = await connection.fetchval(
            "SELECT count(*) FROM journal_entries WHERE org_id = $1 AND (payload::text || text_refs::text) "
            "LIKE ANY ($2::text[])",
            organization.id,
            [f"%{value}%" for value in hidden],
        )
        texts = await connection.fetch(
            "SELECT body, commitment FROM texts WHERE org_id = $1 AND author_member_id = $2",
            organization.id,
            ana.member_id,
        )
        hashed = await connection.fetchval(
            "SELECT count(*) FROM journal_entries e CROSS JOIN LATERAL jsonb_array_elements(e.text_refs) r "
            "JOIN texts t ON t.org_id = e.org_id AND t.id = (r ->> 'text_id')::uuid "
            "WHERE e.org_id = $1 AND e.member_id = $2 AND r ->> 'commitment' = encode(t.commitment, 'hex')",
            organization.id,
            ana.member_id,
        )
        project_chain = await connection.fetchval(
            "SELECT id FROM journal_chains WHERE org_id = $1 AND kind = 'project' AND project_id = $2",
            organization.id,
            organization.project_id,
        )
    after = {chain: await verification(application, admin, chain) for chain in chains}
    for chain in chains:
        exported = await call(application, "GET", f"/v1/journal/export?chain={encode('chn', chain)}", admin)
        assert exported.status_code == 200, exported.text
        views.append(exported.text)

    assert erased.texts_erased == REASONS
    assert [value for value in hidden if any(value in view for view in views)] == []
    assert member.json()["display_name"] == f"former member {erased.pseudonym_no}"
    assert {device["name"] for device in devices.json()["items"]} == {f"former device {erased.pseudonym_no}"}
    assert held == 0, "no entry's hashed content held her personal data or a reason"
    assert after == before, "the erasure changes no chain's verification"
    assert after[project_chain] == (True, None, None), "the project chain of her 1,999 entries and 40 reasons verifies"
    assert len(texts) == REASONS
    assert all(text["body"] is None and len(text["commitment"]) == 32 for text in texts)
    assert hashed == REASONS, "each reason's entry keeps only the reason's hash, which the erased text still has"
