"""Erasing a member through the served application leaves her personal data in no view or export and keeps every
journal she wrote in verifiable, on PostgreSQL 17 (R9.8, R9.10, ADR 0016): an admin asks for her erasure and
deactivates her, another approves it over the REST API, and the job carries it out. Her name, email, identity subject,
device names, her user@machine identity and the reasons she and others wrote about her then leave every view and
export for pseudonyms (the journal's entries and exports, her member record, her devices, another member's inbox, an
import's map and report, her data request), while no entry's hashed content ever held them, so each chain still
verifies. The one stated exception (D964): the summary of a person confirmation that names her through its request's
body stays, read by its member only, until the hourly cleanup removes the confirmation a day after it expires."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from baton_protocol.ids import decode, encode
from baton_server.handoffs.application.services import released_notice
from baton_server.journal.application.api import Journal
from baton_server.privacy.application.jobs import DataRequestJobs
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.events import ChainRef, EntryDraft
from baton_server.shared.persistence.maintenance import MaintenanceJobs
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_assignments import Study, human
from packages.server.tests.integration.test_compromised_session_token import admin_console
from packages.server.tests.integration.test_data_requests_flow import (  # noqa: F401 - with a checkpoint sink
    application,
)
from packages.server.tests.integration.test_erasure_inbox_summaries import notice
from packages.server.tests.integration.test_erasure_traces import device_notice, rename_device, started
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Member,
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
LAPTOP = "Ana's MacBook Pro"  # not her name: a device name that holds it would leave with her name
IDENTITY = "ana@m-a1b2c3d4"
RS_12 = human("rs12")
ASKED = "Ana Ruiz left Acme and asked to be erased."
LEFT = "Ana Ruiz left Acme on Friday."


async def call(served: Running, method: str, path: str, headers: dict[str, str], body: Any = None) -> httpx.Response:
    async with httpx.AsyncClient(base_url=served.url, timeout=30) as client:
        return await client.request(method, path, json=body, headers={**headers, "Idempotency-Key": uuid.uuid4().hex})


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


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


async def her_claims_and_entries(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
    ana: Member,
) -> list[str]:
    """Ana's agent claims 40 parts of the ledger, each with a reason of hers, and her session records edits until she
    has 2,000 journal entries; answers the reasons."""
    device = bearer(await issue(organization, member=ana))
    start = {
        "host_kind": "claude-code",
        "host_session_id": uuid.uuid4().hex,
        "project": encode("prj", organization.project_id),
    }
    started_session = await call(application, "POST", "/v1/sessions", device, start)
    assert started_session.status_code == 201, started_session.text
    agent = bearer(started_session.json()["session_token"]["token"])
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
    return reasons


async def lea_asks_to_assign_rs_12_to_ana(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
    lea: Member,
    ana: Member,
) -> tuple[dict[str, str], str]:
    """Lea's CLI asks to make Ana responsible for RS-12, Lea's item, a change only Lea herself may approve: answers
    the token that asked and the person confirmation it waits for."""
    await Study(application, organization, baton).item(RS_12, "Size the refund market", member=lea.member_id)
    cli = bearer(await issue(organization, member=lea))
    asked = await call(
        application, "POST", f"/v1/items/{RS_12}:assign", cli, {"responsible": {"member": encode("mbr", ana.member_id)}}
    )
    assert (asked.status_code, asked.json()["slug"]) == (403, "person-confirmation-required"), asked.text
    return cli, asked.json()["confirmation"]["id"]


async def the_hourly_cleanup_a_day_after_it_expired(application: Running, baton: Any, confirmation: str) -> None:  # noqa: F811
    """The confirmation asked at 09:00 expired at 09:05; the hourly cleanup that runs a day after that, at 10:05 the
    next day at the latest, removes it with its summary."""
    async with baton.connect() as connection, connection.transaction():
        await connection.execute("SET LOCAL session_replication_role = replica")
        await connection.execute(
            "UPDATE baton.person_confirmations SET created_at = now() - interval '1 day 5 minutes 1 second', "
            "expires_at = now() - interval '1 day 1 second' WHERE id = $1",
            decode(confirmation, "pcf"),
        )
    await application.bean(MaintenanceJobs).remove_expired_rows()


async def test_an_erasure_leaves_her_personal_data_in_no_view_or_export_and_every_journal_verifies(
    application: Running,  # noqa: F811 - the fixture imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """AC-45: Ana has 2,000 journal entries and wrote 40 claim reasons, and at 09:00 Lea's CLI asked to assign RS-12
    to Ana, so the summary of Lea's person confirmation names Ana; Ben's inbox holds notices naming Ana and her laptop,
    her own inbox the notice about her laptop, and an import maps her identity and laptop. Omar asks for her erasure
    and deactivates her at 09:30, Ida approves it, and the job erases her at 10:00. Then no view or export shows her
    name, email, identity subject, device names, identity or reasons, they show a pseudonym, and every chain she wrote
    in verifies as before; no entry's hashed content held them, only her ids and each reason's hash. The summary of
    Lea's confirmation still names Ana, only Lea reads it, and the hourly cleanup removes it by 10:05 the next day."""
    ana = await add_member(baton, organization, NAME)
    lea = await add_member(baton, organization, "Lea Park")
    ben = await add_member(baton, organization, "Ben Okafor")
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(  # her deployment provider identity, linked at her first sign-in
            "INSERT INTO member_identities (org_id, id, member_id, provider_id, issuer, subject, subject_hash, "
            "linked_via) VALUES ($1, $2, $3, NULL, $4, $5, "
            "sha256(convert_to($4, 'UTF8') || '\\x00'::bytea || convert_to($5, 'UTF8')), 'sign_in')",
            organization.id,
            uuid.uuid4(),
            ana.member_id,
            "https://id.example.org/realms/acme",
            SUBJECT,
        )
        email, first_device_name = await connection.fetchrow(
            "SELECT m.email, d.name FROM members m JOIN devices d ON d.org_id = m.org_id AND d.member_id = m.id "
            "WHERE m.org_id = $1 AND m.id = $2",
            organization.id,
            ana.member_id,
        )
    await rename_device(baton, organization, ana.device_id, LAPTOP)
    reasons = await her_claims_and_entries(application, organization, issue, baton, ana)
    cli, confirmation = await lea_asks_to_assign_rs_12_to_ana(application, organization, issue, baton, lea, ana)
    await notice(baton, organization, ben.member_id, f"{NAME} broke your claim on ledger/0/**")
    await notice(
        baton,
        organization,
        ben.member_id,
        released_notice(["report/germany/**"], NAME, LAPTOP, token=False, lost=False),
    )
    await device_notice(baton, organization, ana.member_id, ana.device_id, LAPTOP)
    hers = encode("mbr", ana.member_id)
    imported = await started(
        baton, organization, ana.member_id, {IDENTITY: {"member": hers, "device_name": LAPTOP}}, done=True
    )
    report = {
        "counts": {},
        "chain_breaks": [{"file": f"audit/{IDENTITY}/2026-11.jsonl", "first_bad_line": 4}],
        "problems": [{"source_id": "T-ihu5cyodam75", "message": f"2 records of {IDENTITY} name a folder that is gone"}],
    }
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE baton.imports SET report = $3::jsonb WHERE org_id = $1 AND id = $2",
            organization.id,
            imported,
            json.dumps(report),
        )

    omar = {**await admin_console(application, baton, organization, "Omar"), "X-Baton-Access-Reason": "erasure audit"}
    ida = await admin_console(application, baton, organization, "Ida")
    chains = await chains_of(baton, organization, ana.member_id)
    before = {chain: await verification(application, omar, chain) for chain in chains}
    asked = await call(
        application, "POST", "/v1/data-requests", omar, {"kind": "erasure", "member": hers, "reason": ASKED}
    )
    assert asked.status_code == 201, asked.text
    request = asked.json()["id"]
    left = await call(
        application,
        "POST",
        f"/v1/members/{hers}:deactivate",
        omar,
        {"successor": encode("mbr", ben.member_id), "reason": LEFT},
    )
    assert left.status_code == 200, left.text
    approved = await call(application, "POST", f"/v1/data-requests/{request}:approve", ida, {"approve": True})
    assert approved.status_code == 200, approved.text

    await application.bean(DataRequestJobs).run()

    done = await call(application, "GET", f"/v1/data-requests/{request}", omar)
    assert done.json()["state"] == "completed", done.text
    member = await call(application, "GET", f"/v1/members/{hers}", omar)
    pseudonym = member.json()["display_name"]
    hidden = [NAME, email, SUBJECT, first_device_name, LAPTOP, IDENTITY, ASKED, LEFT, *reasons]
    views: list[str] = [done.text, member.text]
    cursor = ""
    while True:
        page = await call(application, "GET", f"/v1/journal/entries?member={hers}&limit=500{cursor}", omar)
        assert page.status_code == 200, page.text
        views.append(page.text)
        assert {item["attribution"]["member"]["display_name"] for item in page.json()["items"]} == {pseudonym}
        if page.json()["next_cursor"] is None:
            break
        cursor = f"&cursor={page.json()['next_cursor']}"
    devices = await call(application, "GET", f"/v1/devices?member={hers}", omar)
    members = await call(application, "GET", "/v1/members", omar)
    inbox = await call(application, "GET", "/v1/inbox", bearer(await issue(organization, member=ben)))
    import_read = await call(application, "GET", f"/v1/imports/{encode('imp', imported)}", omar)
    theirs = [
        await call(application, "GET", f"/v1/auth/confirmations/{confirmation}", reader)
        for reader in (bearer(await issue(organization, member=ben)), omar)
    ]
    for response in (devices, members, inbox, import_read):
        assert response.status_code == 200, response.text
    views += [devices.text, members.text, inbox.text, import_read.text, *(response.text for response in theirs)]
    after = {chain: await verification(application, omar, chain) for chain in chains}
    for chain in chains:
        exported = await call(application, "GET", f"/v1/journal/export?chain={encode('chn', chain)}", omar)
        assert exported.status_code == 200, exported.text
        views.append(exported.text)
    lea_reads = await call(application, "GET", f"/v1/auth/confirmations/{confirmation}", cli)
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
        her_inbox = [
            row["summary"]
            for row in await connection.fetch(
                "SELECT summary FROM inbox_items WHERE org_id = $1 AND member_id = $2", organization.id, ana.member_id
            )
        ]
        project_chain = await connection.fetchval(
            "SELECT id FROM journal_chains WHERE org_id = $1 AND kind = 'project' AND project_id = $2",
            organization.id,
            organization.project_id,
        )

    assert [value for value in hidden if any(value in view for view in views)] == []
    assert [value for value in hidden if any(value in summary for summary in her_inbox)] == []
    assert pseudonym.startswith("former member ")
    assert {device["name"] for device in devices.json()["items"]} == {pseudonym.replace("member", "device")}
    assert pseudonym in import_read.json()["identity_map"]
    assert [summary for summary in (item["summary"] for item in inbox.json()["items"]) if pseudonym in summary]
    assert [response.status_code for response in theirs] == [404, 404], "only Lea reads her confirmation"
    assert held == 0, "no entry's hashed content held her personal data or a reason"
    assert after == before, "the erasure changes no chain's verification"
    assert after[project_chain] == (True, None, None), "the project chain of her 1,999 entries and 40 reasons verifies"
    assert len(texts) == REASONS
    assert all(text["body"] is None and len(text["commitment"]) == 32 for text in texts)
    assert hashed == REASONS, "each reason's entry keeps only the reason's hash, which the erased text still has"
    assert lea_reads.status_code == 200, lea_reads.text
    assert NAME in lea_reads.json()["summary"], "the stated exception: Lea's confirmation names Ana until it goes"

    await the_hourly_cleanup_a_day_after_it_expired(application, baton, confirmation)

    gone = await call(application, "GET", f"/v1/auth/confirmations/{confirmation}", cli)
    async with baton.transaction("baton_app", organization.id) as connection:
        kept = await connection.fetchval(
            "SELECT count(*) FROM person_confirmations WHERE org_id = $1 AND member_id = $2",
            organization.id,
            lea.member_id,
        )
    assert (gone.status_code, kept, NAME in gone.text) == (404, 0, False)
