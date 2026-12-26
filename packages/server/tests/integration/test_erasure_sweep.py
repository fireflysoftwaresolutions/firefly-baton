"""What an erasure's sweep erases of the texts other people wrote on records about the member, on PostgreSQL 17 with
row-level security on (D707, D715, D719; data-model.md, "Retention, partitions and erasure").

The texts an admin wrote on her data requests and their copies on her notices of them, the reasons of her project
grants in every version and entry, the texts of the journal entries others made about her (whose subject is her
member record or whose payload names her), and the reasons of her notices that no other member's notice shares lose
their body and salt and keep their commitment; a team fan-out's one reason, and the texts on Ben's records, stay with
their authors.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_server.journal.adapters.persistence import (
    ChainRepository,
    CheckpointRepository,
    JournalRepository,
    RetentionRepository,
    TextRepository,
)
from baton_server.journal.adapters.sink.directory import DirectorySink
from baton_server.journal.application.api import Journal
from baton_server.privacy.adapters.persistence.requests import SqlDataRequests
from baton_server.privacy.adapters.persistence.sweep import SqlErasureSweep
from baton_server.privacy.domain.requests import DataRequest, RequestKind
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.events import ChainRef, EntryDraft, TextField
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.clock import PostgresDatabaseClock
from packages.server.tests.integration.test_checkpoint_chain import service, verified
from packages.server.tests.integration.units import in_unit, slice_of

T0 = dt.datetime(2026, 12, 22, 9, 0, tzinfo=dt.UTC)


@pytest.fixture
async def context(baton: Any) -> AsyncIterator[ApplicationContext]:
    async with slice_of(
        baton,
        SqlDataRequests,
        SqlErasureSweep,
        JournalRepository,
        ChainRepository,
        TextRepository,
        CheckpointRepository,
        RetentionRepository,
        PostgresDatabaseClock,
        pool_size=2,
    ) as started:
        yield started


def settings(org: Any) -> TransactionSettings:
    return TransactionSettings(org.id, None, "erasure-sweep")


async def add_ben(baton: Any, org: Any) -> uuid.UUID:
    ben = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.members (org_id, id, kind, status, org_role, display_name, email) "
            "VALUES ($1, $2, 'person', 'active', 'admin', 'Ben', 'ben@example.test')",
            org.id,
            ben,
        )
    return ben


async def add_text(connection: Any, org: Any, text_id: uuid.UUID, author: uuid.UUID, body: str) -> None:
    await connection.execute(
        "INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment) "
        "VALUES ($1, $2, 'reason', $3, $4::text, substring(sha256(convert_to($4::text, 'UTF8')) FROM 1 FOR 16), "
        "sha256(convert_to($4::text, 'UTF8')))",
        org.id,
        text_id,
        author,
        body,
    )


async def written_by(baton: Any, org: Any, author: uuid.UUID, body: str) -> TextField:
    """A reason ``author`` wrote, stored as ``Journal.store_text`` stores it, ready for a record and its entry."""
    text_id = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await add_text(connection, org, text_id, author, body)
        commitment = await connection.fetchval("SELECT commitment FROM baton.texts WHERE id = $1", text_id)
    return TextField("reason", body, author, text_id=text_id, commitment=bytes(commitment))


async def recorded(org: Any, chain: ChainRef, drafts: list[EntryDraft], by: uuid.UUID) -> None:
    journal = Journal(JournalRepository(), PostgresDatabaseClock())
    attribution = Attribution(org.id, TrustLevel.CONSOLE, member_id=by)
    await in_unit(settings(org), lambda: journal.record(org.id, chain, drafts, attribution))


async def texts_after(baton: Any, org: Any, texts: list[TextField]) -> dict[str, tuple[str | None, bool, bytes]]:
    """Each text's body, whether it is erased, and its commitment, by its body as written."""
    async with baton.transaction("baton_owner", org.id, journaled=False) as connection:
        rows = await connection.fetch(
            "SELECT id, body, erased_at, commitment FROM baton.texts WHERE org_id = $1 AND id = ANY ($2::uuid[])",
            org.id,
            [text.text_id for text in texts],
        )
    by_id = {row["id"]: row for row in rows}
    return {
        text.text: (
            by_id[text.text_id]["body"],
            by_id[text.text_id]["erased_at"] is not None,
            bytes(by_id[text.text_id]["commitment"]),
        )
        for text in texts
    }


async def notice(baton: Any, org: Any, member_id: uuid.UUID, ref_type: str, reason: TextField) -> None:
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.inbox_items (org_id, id, member_id, kind, ref_type, ref_id, summary, reason_text_id) "
            "VALUES ($1, $2, $3, 'notice', $4, $5, 'A notice', $6)",
            org.id,
            uuid.uuid4(),
            member_id,
            ref_type,
            f"{ref_type}:{uuid.uuid4()}",
            reason.text_id,
        )


async def test_the_sweep_erases_what_others_wrote_on_her_data_requests_and_her_notices_of_them(
    baton: Any, context: Any, organization: Any
) -> None:
    """D707: the reasons an admin gave on the member's data requests (asked on her behalf, refused, approved), found
    through their journal entries or the request itself, and the copy on her notice of one go, body and salt cleared
    and the commitment kept; so does the reason on another notice of hers that no one else's notice shares (D719);
    the reasons on Ben's requests and notices stay, as text others wrote stays."""
    ana, ben = organization.member_id, await add_ben(baton, organization)
    store = SqlDataRequests()
    asked_for_her = await written_by(baton, organization, ben, "Ana asked at the front desk for a copy of her data")
    refused = await written_by(baton, organization, ben, "Ana's interview notes are under a records review")
    approved = await written_by(baton, organization, ben, "Approved as Ana asked by letter")
    her_notice = await written_by(baton, organization, ben, "Approved as Ana asked by letter (copy)")
    other_notice = await written_by(baton, organization, ben, "The survey board moved to the field team")
    bens_reason = await written_by(baton, organization, ben, "Ben wants his copy before he leaves")
    bens_notice = await written_by(baton, organization, ben, "Ben's copy is ready")
    before = await texts_after(
        baton, organization, [asked_for_her, refused, approved, her_notice, other_notice, bens_reason, bens_notice]
    )

    export, created = DataRequest.ask(
        id=uuid.uuid4(), org_id=organization.id, kind=RequestKind.EXPORT, member_id=ana,
        requested_by_member_id=ben, now=T0, reason=asked_for_her,
    )  # fmt: skip
    first, first_created = DataRequest.ask(
        id=uuid.uuid4(), org_id=organization.id, kind=RequestKind.ERASURE, member_id=ana,
        requested_by_member_id=ana, now=T0,
    )  # fmt: skip
    refusal = first.answer(approve=False, by_member_id=ben, reason=refused)
    second, second_created = DataRequest.ask(
        id=uuid.uuid4(), org_id=organization.id, kind=RequestKind.ERASURE, member_id=ana,
        requested_by_member_id=ana, now=T0 + dt.timedelta(minutes=1),
    )  # fmt: skip
    approval = second.answer(approve=True, by_member_id=ben, reason=approved)
    bens, bens_created = DataRequest.ask(
        id=uuid.uuid4(), org_id=organization.id, kind=RequestKind.EXPORT, member_id=ben,
        requested_by_member_id=ben, now=T0, reason=bens_reason,
    )  # fmt: skip
    for request in (export, first, second, bens):
        await in_unit(settings(organization), lambda request=request: store.add(request))
    chain = ChainRef.organization(organization.id)
    # the refusal's entry is left out, as the journal's retention removes it while the request stays: its reason is
    # then found through data_requests.refusal_text_id alone
    assert refusal.texts == (refused,)
    await recorded(organization, chain, [created, first_created, second_created, approval, bens_created], ben)
    await notice(baton, organization, ana, "data_request", her_notice)
    await notice(baton, organization, ana, "work_item", other_notice)
    await notice(baton, organization, ben, "data_request", bens_notice)

    sweep = context.get_bean(SqlErasureSweep)
    swept = await in_unit(settings(organization), lambda: sweep.sweep(organization.id, ana, "former member 4"))

    after = await texts_after(
        baton, organization, [asked_for_her, refused, approved, her_notice, other_notice, bens_reason, bens_notice]
    )
    for erased in (asked_for_her, refused, approved, her_notice, other_notice):
        assert after[erased.text][:2] == (None, True), erased.text
        assert after[erased.text][2] == before[erased.text][2], "the commitment stays"
    for kept in (bens_reason, bens_notice):
        assert after[kept.text][:2] == (kept.text, False), kept.text
    assert swept.texts == 5


async def test_the_sweep_erases_the_reasons_of_her_project_grants_in_every_version_and_keeps_bens(
    baton: Any, context: Any, organization: Any
) -> None:
    """D707: an admin's reasons for the member's project grant name her: the current one, those its earlier versions
    keep in history, and the reason a revocation gave in the journal go; Ben's grant keeps its reason."""
    ana, ben = organization.member_id, await add_ben(baton, organization)
    project = organization.project_id
    first = await written_by(baton, organization, ben, "Ana joins the survey write-up as a viewer")
    raised = await written_by(baton, organization, ben, "Ana now drafts the survey chapters")
    revoked = await written_by(baton, organization, ben, "Ana's fieldwork contract ended in March")
    again = await written_by(baton, organization, ben, "Ana is back for the second wave of interviews")
    bens = await written_by(baton, organization, ben, "Ben reviews the statistics chapter")
    async with baton.transaction("baton_app", organization.id) as connection:
        for member_id, role, reason in ((ana, "viewer", first), (ben, "contributor", bens)):
            await connection.execute(
                "INSERT INTO baton.project_grants (org_id, project_id, member_id, role, granted_by, reason_text_id) "
                "VALUES ($1, $2, $3, $4, $5, $6)",
                organization.id,
                project,
                member_id,
                role,
                ben,
                reason.text_id,
            )
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE baton.project_grants SET role = 'contributor', reason_text_id = $3 "
            "WHERE org_id = $1 AND member_id = $2",
            organization.id,
            ana,
            raised.text_id,
        )
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "DELETE FROM baton.project_grants WHERE org_id = $1 AND member_id = $2", organization.id, ana
        )
    removal = EntryDraft("project.grant_removed", "project", project, {"member": str(ana), "role": None}, (revoked,))
    await recorded(organization, ChainRef.project(project), [removal], ben)
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO baton.project_grants (org_id, project_id, member_id, role, granted_by, reason_text_id) "
            "VALUES ($1, $2, $3, 'viewer', $4, $5)",
            organization.id,
            project,
            ana,
            ben,
            again.text_id,
        )

    sweep = context.get_bean(SqlErasureSweep)
    await in_unit(settings(organization), lambda: sweep.sweep(organization.id, ana, "former member 4"))

    after = await texts_after(baton, organization, [first, raised, revoked, again, bens])
    assert {body: state[:2] for body, state in after.items()} == {
        first.text: (None, True),
        raised.text: (None, True),
        revoked.text: (None, True),
        again.text: (None, True),
        bens.text: (bens.text, False),
    }


async def test_the_sweep_erases_the_texts_others_wrote_on_entries_about_her_and_keeps_those_about_ben(
    baton: Any, context: Any, organization: Any
) -> None:
    """D715, D719: the export hands her the entries others made about her, so the sweep clears the texts they carry:
    an unlink reason and a history-read reason, whose subject is her member record, and a team removal's and a role
    change's, whose payload names her; the same entries about Ben keep their texts."""
    ana, ben = organization.member_id, await add_ben(baton, organization)
    team = organization.team_id
    unlinked = await written_by(baton, organization, ben, "Ana's old university account is unlinked")
    removed = await written_by(baton, organization, ben, "Ana left the interviews team after the complaint")
    demoted = await written_by(baton, organization, ben, "Ana only reads the survey board while on leave")
    read = await written_by(baton, organization, ben, "Reading Ana's history for the grievance review")
    bens_read = await written_by(baton, organization, ben, "Reading Ben's history for the payroll audit")
    bens_removal = await written_by(baton, organization, ben, "Ben moved to the statistics team")
    drafts = [
        EntryDraft("member.identity_unlinked", "member", ana, {"identity": str(uuid.uuid4())}, (unlinked,)),
        EntryDraft("team.member_removed", "team", team, {"member": str(ana)}, (removed,)),
        EntryDraft("team.role_changed", "team", team, {"member": str(ana), "role": "viewer"}, (demoted,)),
        EntryDraft("access.member_history_read", "member", ana, {"operation": "journal"}, (read,)),
        EntryDraft("access.member_history_read", "member", ben, {"operation": "journal"}, (bens_read,)),
        EntryDraft("team.member_removed", "team", team, {"member": str(ben)}, (bens_removal,)),
    ]
    await recorded(organization, ChainRef.organization(organization.id), drafts, ben)

    sweep = context.get_bean(SqlErasureSweep)
    swept = await in_unit(settings(organization), lambda: sweep.sweep(organization.id, ana, "former member 4"))

    after = await texts_after(baton, organization, [unlinked, removed, demoted, read, bens_read, bens_removal])
    assert {body: state[:2] for body, state in after.items()} == {
        unlinked.text: (None, True),
        removed.text: (None, True),
        demoted.text: (None, True),
        read.text: (None, True),
        bens_read.text: (bens_read.text, False),
        bens_removal.text: (bens_removal.text, False),
    }
    assert swept.texts == 4


async def test_a_reason_an_entry_about_her_shares_with_an_entry_about_ben_keeps_its_body(
    baton: Any, context: Any, organization: Any
) -> None:
    """One write removes Ana and Ben from the team with one reason, and one read of both histories gives one reason:
    each text is stored once and referenced by an entry about her and one about Ben, so it is Ben's record too and
    stays with its author, as a team fan-out's notice reason does (D719); a reason only her entry carries in the same
    write goes."""
    ana, ben = organization.member_id, await add_ben(baton, organization)
    team = organization.team_id
    shared = await written_by(baton, organization, ben, "The interviews team closed at the end of the study")
    audit = await written_by(baton, organization, ben, "Reading both histories for the payroll audit")
    hers = await written_by(baton, organization, ben, "Ana only reads the survey board while on leave")
    drafts = [
        EntryDraft("team.member_removed", "team", team, {"member": str(ana)}, (shared,)),
        EntryDraft("team.member_removed", "team", team, {"member": str(ben)}, (shared,)),
        EntryDraft("access.member_history_read", "member", ana, {"operation": "journal"}, (audit,)),
        EntryDraft("access.member_history_read", "member", ben, {"operation": "journal"}, (audit,)),
        EntryDraft("team.role_changed", "team", team, {"member": str(ana), "role": "viewer"}, (hers,)),
    ]
    await recorded(organization, ChainRef.organization(organization.id), drafts, ben)

    sweep = context.get_bean(SqlErasureSweep)
    swept = await in_unit(settings(organization), lambda: sweep.sweep(organization.id, ana, "former member 4"))

    after = await texts_after(baton, organization, [shared, audit, hers])
    assert {body: state[:2] for body, state in after.items()} == {
        shared.text: (shared.text, False),
        audit.text: (audit.text, False),
        hers.text: (None, True),
    }
    assert swept.texts == 1


async def test_a_history_read_reason_about_her_loses_body_and_salt_and_the_entry_and_chain_stay(
    baton: Any, context: Any, organization: Any, tmp_path: Path
) -> None:
    """D715: an admin's reason for reading her history keeps its commitment, so the entry that carries it is unchanged
    and its chain still verifies; only the body and the salt go. The entry is on a project's chain, which holds real
    entries only: the organization fixture's own chain starts with placeholder entries that no verification passes."""
    ana, ben = organization.member_id, await add_ben(baton, organization)
    read = await written_by(baton, organization, ben, "Reading Ana's history for the grievance review")
    drafts = [EntryDraft("access.member_history_read", "member", ana, {"operation": "journal"}, (read,))]
    await recorded(organization, ChainRef.project(organization.project_id), drafts, ben)
    entry = (
        "SELECT e.id, e.hash, e.text_refs, e.payload FROM baton.journal_entries e WHERE e.org_id = $1 "
        "AND e.type = 'access.member_history_read' AND e.subject_id = $2"
    )
    async with baton.transaction("baton_owner", organization.id, journaled=False) as connection:
        before = [dict(row) for row in await connection.fetch(entry, organization.id, str(ana))]
        chain = await connection.fetchval(
            "SELECT id FROM baton.journal_chains WHERE org_id = $1 AND project_id = $2",
            organization.id,
            organization.project_id,
        )
    commitment = (await texts_after(baton, organization, [read]))[read.text][2]

    sweep = context.get_bean(SqlErasureSweep)
    await in_unit(settings(organization), lambda: sweep.sweep(organization.id, ana, "former member 4"))

    async with baton.transaction("baton_owner", organization.id, journaled=False) as connection:
        after = [dict(row) for row in await connection.fetch(entry, organization.id, str(ana))]
        salt = await connection.fetchval(
            "SELECT salt FROM baton.texts WHERE org_id = $1 AND id = $2", organization.id, read.text_id
        )
    assert (await texts_after(baton, organization, [read]))[read.text] == (None, True, commitment)
    assert salt is None
    assert len(before) == 1
    assert after == before, "the entry, its text reference and its hash stay"
    result = await verified(organization, service(DirectorySink(tmp_path)), chain)
    assert result.verified, result.failure


async def test_her_notice_reason_no_one_else_shares_is_erased_and_a_team_fan_outs_reason_stays(
    baton: Any, context: Any, organization: Any
) -> None:
    """D719: a reason on one of her notices that no other member's notice carries is hers to lose; a team fan-out
    gives every member's notice the same text, which stays for Ben."""
    ana, ben = organization.member_id, await add_ben(baton, organization)
    hers = await written_by(baton, organization, ben, "Ana's draft moved to the archive team")
    shared = await written_by(baton, organization, ben, "The interviews board moved to the field team")
    await notice(baton, organization, ana, "work_item", hers)
    await notice(baton, organization, ana, "work_item", shared)
    await notice(baton, organization, ben, "work_item", shared)

    sweep = context.get_bean(SqlErasureSweep)
    swept = await in_unit(settings(organization), lambda: sweep.sweep(organization.id, ana, "former member 4"))

    after = await texts_after(baton, organization, [hers, shared])
    assert {body: state[:2] for body, state in after.items()} == {
        hers.text: (None, True),
        shared.text: (shared.text, False),
    }
    assert swept.texts == 1
