"""What an erasure leaves of the erased member in the views other people read, through the running server on
PostgreSQL 17 (ADR 0016, R9.10, AC-45): baton words a person's name, and the name of her device, into inbox summaries it
stores, and an approved erasure rewrites each of them to her pseudonyms in every member's inbox, however the summary
spelled them; an import's map keeps no device name of hers beside her identity."""

from __future__ import annotations

import json
import uuid
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.handoffs.application.services import released_notice
from baton_server.privacy.application.work import DataRequestWork, Outcome
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_erasure_inbox_summaries import notice, summaries
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    add_member,
    application,
    organization,
    port,
)

pytestmark = pytest.mark.asyncio(loop_scope="module")

MARIA = "Maria Fernanda Gonzalez de la Vega Rodriguez y Alvarez-Montenegro"


async def rename(baton: Any, org: Organization, member_id: uuid.UUID, display_name: str) -> None:
    """The member's new name, in a unit of its own: the name before it becomes a version in her history."""
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE baton.members SET display_name = $3, version = version + 1 WHERE org_id = $1 AND id = $2",
            org.id,
            member_id,
            display_name,
        )


async def erase(application: Running, baton: Any, org: Organization, member_id: uuid.UUID) -> str:  # noqa: F811
    """Deactivate the member, approve her erasure and run it as the job does; answers the pseudonym it gave her."""
    request = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE baton.members SET status = 'deactivated' WHERE org_id = $1 AND id = $2", org.id, member_id
        )
        await connection.execute(
            "INSERT INTO baton.data_requests (org_id, id, kind, member_id, requested_by_member_id, state, "
            "approved_by_member_id, due_at) VALUES ($1, $2, 'erasure', $3, $3, 'approved', $4, now())",
            org.id,
            request,
            member_id,
            org.member_id,
        )
    work = application.bean(DataRequestWork)
    assert await application.in_unit(org.id, None, lambda: work.process(org.id, request)) is Outcome.ERASED
    async with baton.transaction("baton_app", org.id, journaled=False) as connection:
        return str(
            await connection.fetchval(
                "SELECT display_name FROM baton.members WHERE org_id = $1 AND id = $2", org.id, member_id
            )
        )


async def test_an_erasure_rewrites_the_names_she_had_before_in_other_members_inbox_summaries(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    baton: Any,
) -> None:
    """Lea Svensson breaks a claim of Ben's, and his inbox reads "Lea Svensson broke your claim on …". She renames
    herself Lea Park, then takes DOC-3 from him ("… changed by Lea Park"). Her erasure leaves neither name in his
    inbox: both read her pseudonym, though her member record held only the second name when she was erased."""
    lea = await add_member(baton, organization, "Lea Svensson")
    ben = await add_member(baton, organization, "Ben Okafor")
    await notice(baton, organization, ben.member_id, "Lea Svensson broke your claim on report/market-sizing/germany.md")
    await rename(baton, organization, lea.member_id, "Lea Park")
    await notice(baton, organization, ben.member_id, "DOC-3 is no longer yours, changed by Lea Park")

    gone = await erase(application, baton, organization, lea.member_id)

    assert [summary for member, summary in await summaries(baton, organization) if member == ben.member_id] == [
        f"{gone} broke your claim on report/market-sizing/germany.md",
        f"DOC-3 is no longer yours, changed by {gone}",
    ]


async def test_an_erasure_rewrites_her_name_where_a_notice_cut_it_to_fit(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    baton: Any,
) -> None:
    """The token of Maria's session on her work laptop is revoked while her handoff of five study folders waits for
    Ben. His notice names the five claims it lost, so it cuts her 65-character name to 40 to fit ("Maria Fernanda
    Gonzalez de la Vega Rodr…"). Her erasure leaves no part of her name in his inbox: the cut name reads her
    pseudonym."""
    maria = await add_member(baton, organization, MARIA)
    ben = await add_member(baton, organization, "Ben Okafor")
    lost = released_notice([f"docs/area-{n}/study/**" for n in range(5)], MARIA, "work laptop", token=True, lost=False)
    cut = "Maria Fernanda Gonzalez de la Vega Rodr\u2026"
    assert f"{cut}'s handoff" in lost
    await notice(baton, organization, ben.member_id, lost)

    gone = await erase(application, baton, organization, maria.member_id)

    after = [summary for member, summary in await summaries(baton, organization) if member == ben.member_id]
    assert after == [lost.replace(cut, gone)]


async def test_an_erasure_leaves_another_members_name_that_starts_with_hers(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    baton: Any,
) -> None:
    """Ana, one word, is erased while Ana Ruiz is another member. Ben's inbox reads "Ana Ruiz broke your claim on …"
    and "DOC-3 is no longer yours, changed by Ana": the first is about Ana Ruiz and stays as it is, the second reads
    Ana's pseudonym."""
    ana = await add_member(baton, organization, "Ana")
    await add_member(baton, organization, "Ana Ruiz")
    ben = await add_member(baton, organization, "Ben Okafor")
    broke = "Ana Ruiz broke your claim on report/market-sizing/germany.md"
    await notice(baton, organization, ben.member_id, broke)
    await notice(baton, organization, ben.member_id, "DOC-3 is no longer yours, changed by Ana")

    gone = await erase(application, baton, organization, ana.member_id)

    assert [summary for member, summary in await summaries(baton, organization) if member == ben.member_id] == [
        broke,
        f"DOC-3 is no longer yours, changed by {gone}",
    ]


async def rename_device(baton: Any, org: Organization, device_id: uuid.UUID, name: str) -> None:
    """The device's new name, in a unit of its own: the name before it becomes a version in the device's history."""
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE baton.devices SET name = $3 WHERE org_id = $1 AND id = $2", org.id, device_id, name
        )


async def test_an_erasure_rewrites_her_device_names_in_other_members_inbox_summaries(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    baton: Any,
) -> None:
    """Lea Park's handoff to Ben waits while her device, named Lea's MacBook Pro then, is revoked, and his inbox
    reads "… because Lea Park's device Lea's MacBook Pro was revoked"; she renames it "studio laptop", whose session's
    token is revoked later. Her erasure leaves neither device name in his inbox: each reads the device's pseudonym."""
    lea = await add_member(baton, organization, "Lea Park")
    ben = await add_member(baton, organization, "Ben Okafor")
    await rename_device(baton, organization, lea.device_id, "Lea's MacBook Pro")
    revoked = released_notice(["report/germany/**"], "Lea Park", "Lea's MacBook Pro", token=False, lost=False)
    assert "Lea Park's device Lea's MacBook Pro was revoked" in revoked
    await notice(baton, organization, ben.member_id, revoked)
    await rename_device(baton, organization, lea.device_id, "studio laptop")
    token = released_notice(["report/france/**"], "Lea Park", "studio laptop", token=True, lost=False)
    await notice(baton, organization, ben.member_id, token)

    gone = await erase(application, baton, organization, lea.member_id)

    async with baton.transaction("baton_app", organization.id, journaled=False) as connection:
        device = await connection.fetchval(
            "SELECT name FROM baton.devices WHERE org_id = $1 AND id = $2", organization.id, lea.device_id
        )
    assert [summary for member, summary in await summaries(baton, organization) if member == ben.member_id] == [
        revoked.replace("Lea Park", gone).replace("Lea's MacBook Pro", device),
        token.replace("Lea Park", gone).replace("studio laptop", device),
    ]
    assert device == "former device 1"


async def device_notice(baton: Any, org: Organization, member_id: uuid.UUID, device_id: uuid.UUID, name: str) -> str:
    """The notice execution gives a member when a copied token of her device is used, about that device."""
    summary = f"baton revoked the tokens of your device {name}: a copied token was used. Sign in on it again."
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.inbox_items (org_id, id, member_id, kind, ref_type, ref_id, summary) "
            "VALUES ($1, $2, $3, 'notice', 'device', $4, $5)",
            org.id,
            uuid.uuid4(),
            member_id,
            encode("dev", device_id),
            summary,
        )
    return summary


async def test_an_erasure_rewrites_her_device_name_in_her_own_notice_about_that_device(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    baton: Any,
) -> None:
    """A copied token of Lea's laptop, "Lea's MacBook Pro", is used, and her inbox reads "baton revoked the tokens of
    your device Lea's MacBook Pro: …"; Ben's laptop has that name too, and his inbox has the same notice about his.
    Her erasure leaves her device's name nowhere in her inbox: her notice names its pseudonym, and Ben's is as it
    was."""
    lea = await add_member(baton, organization, "Lea Park")
    ben = await add_member(baton, organization, "Ben Okafor")
    for member in (lea, ben):
        await rename_device(baton, organization, member.device_id, "Lea's MacBook Pro")
    hers = await device_notice(baton, organization, lea.member_id, lea.device_id, "Lea's MacBook Pro")
    his = await device_notice(baton, organization, ben.member_id, ben.device_id, "Lea's MacBook Pro")

    await erase(application, baton, organization, lea.member_id)

    assert [summary for _, summary in await summaries(baton, organization)] == [
        hers.replace("Lea's MacBook Pro", "former device 1"),
        his,
    ]


async def started(
    baton: Any, org: Organization, member_id: uuid.UUID, identity_map: dict[str, Any], *, done: bool = False
) -> uuid.UUID:
    """An import the member started with ``identity_map``, open or completed (an organization has one open import)."""
    imported = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.imports (org_id, id, source_system, source_ref, dry_run, identity_map, "
            "started_by_member_id, state, completed_at) VALUES ($1, $2, 'devkit', $3, false, $4::jsonb, $5, "
            "CASE WHEN $6 THEN 'completed' ELSE 'open' END, CASE WHEN $6 THEN now() END)",
            org.id,
            imported,
            f"handoff {imported}",
            json.dumps(identity_map),
            member_id,
            done,
        )
    return imported


async def identity_map_of(baton: Any, org: Organization, imported: uuid.UUID) -> Any:
    async with baton.transaction("baton_app", org.id, journaled=False) as connection:
        found = await connection.fetchval(
            "SELECT identity_map::text FROM baton.imports WHERE org_id = $1 AND id = $2", org.id, imported
        )
    return json.loads(found)


async def test_an_erasure_leaves_no_device_name_of_hers_beside_her_identity_in_an_import_map(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    baton: Any,
) -> None:
    """Ana Ruiz imports her history with her laptop mapped to her as "Ana Ruiz's MacBook Pro", the name of the device
    the import made for it. Ben imports a shared history that maps his laptop to him and her old laptop, whose records
    are not imported yet, to her as "Ana's old ThinkPad". Her erasure leaves neither name in a map: her laptop's entry
    names the device's pseudonym, her old laptop's no device, and Ben's is as it was."""
    ana = await add_member(baton, organization, "Ana Ruiz")
    ben = await add_member(baton, organization, "Ben Okafor")
    await rename_device(baton, organization, ana.device_id, "Ana Ruiz's MacBook Pro")
    hers, his = encode("mbr", ana.member_id), encode("mbr", ben.member_id)
    laptop = await started(
        baton,
        organization,
        ana.member_id,
        {"ana@m-a1b2c3d4": {"member": hers, "device_name": "Ana Ruiz's MacBook Pro"}},
        done=True,
    )
    shared = {
        "ana@old-laptop": {"member": hers, "device_name": "Ana's old ThinkPad"},
        "ben@m-e5f6g7h8": {"member": his, "device_name": "Ben's laptop"},
    }
    old = await started(baton, organization, ben.member_id, shared)

    gone = await erase(application, baton, organization, ana.member_id)

    assert await identity_map_of(baton, organization, laptop) == {
        gone: {"member": hers, "device_name": "former device 1"}
    }
    assert await identity_map_of(baton, organization, old) == {
        gone: {"member": hers},
        "ben@m-e5f6g7h8": {"member": his, "device_name": "Ben's laptop"},
    }


async def test_an_erasure_erases_each_placeholder_merged_into_her(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    baton: Any,
) -> None:
    """Ben imports a shared history whose records name ana@old-laptop, which his map leaves out: it becomes a
    placeholder with a device, and an admin merges it into Ana (R32.3). Her erasure leaves her old laptop's identity
    nowhere: not as the placeholder's identity, now or in its history, and not in Ben's import report; the
    placeholder's device has a pseudonym."""
    ana = await add_member(baton, organization, "Ana Ruiz")
    ben = await add_member(baton, organization, "Ben Okafor")
    placeholder, device = uuid.uuid4(), uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO baton.members (org_id, id, kind, status, org_role, display_name, placeholder_identity) "
            "VALUES ($1, $2, 'placeholder', 'active', 'member', 'unmapped person 1', 'ana@old-laptop')",
            organization.id,
            placeholder,
        )
        await connection.execute(
            "INSERT INTO baton.devices (org_id, id, member_id, kind, name) "
            "VALUES ($1, $2, $3, 'local', 'imported device 1')",
            organization.id,
            device,
            placeholder,
        )
    imported = await started(
        baton, organization, ben.member_id, {"ben@m-e5f6g7h8": {"member": encode("mbr", ben.member_id)}}, done=True
    )
    report = {
        "problems": [{"message": "2 records of ana@old-laptop name no member: they are a placeholder's"}],
        "_state": {"applied_identities": ["ana@old-laptop", "ben@m-e5f6g7h8"]},
    }
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE baton.imports SET report = $3::jsonb WHERE org_id = $1 AND id = $2",
            organization.id,
            imported,
            json.dumps(report),
        )
        await connection.execute(  # the merge, as identity's Member.merge_into writes it
            "UPDATE baton.members SET merged_into_member_id = $3, status = 'deactivated', version = version + 1 "
            "WHERE org_id = $1 AND id = $2",
            organization.id,
            placeholder,
            ana.member_id,
        )

    await erase(application, baton, organization, ana.member_id)

    async with baton.transaction("baton_app", organization.id, journaled=False) as connection:
        kept = await connection.fetchval(
            "SELECT count(*) FROM (SELECT placeholder_identity FROM baton.members WHERE org_id = $1 "
            "UNION ALL SELECT placeholder_identity FROM baton.members_history WHERE org_id = $1) p "
            "WHERE placeholder_identity = 'ana@old-laptop'",
            organization.id,
        )
        named = await connection.fetchval(
            "SELECT name FROM baton.devices WHERE org_id = $1 AND id = $2", organization.id, device
        )
        stored = await connection.fetchval(
            "SELECT report::text FROM baton.imports WHERE org_id = $1 AND id = $2", organization.id, imported
        )
    assert (kept, named, "ana@old-laptop" in stored) == (0, "former device 1", False)
