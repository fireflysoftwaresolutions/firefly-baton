"""Erasing a member who signs in, on PostgreSQL 17 (ADR 0016, ADR 0036, ADR 0049 decision 3, D382).

Revision 0047 gave every member with a sign-in subject an identity. The erasure unlinks those identities as erased
before ``baton_erase_member_history``, which refuses while one still names the member: afterwards no issuer, subject
or pairwise subject is left in ``member_identities`` or its history, the subject hash no longer equals the SHA-256 of
issuer and subject, and the journal says each identity was unlinked.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pyfly.context import ApplicationContext

from baton_server.identity.adapters.persistence.identity import (
    SqlAwayPeriods,
    SqlConnectorRevocations,
    SqlDevices,
    SqlInvitations,
    SqlMembers,
    SqlOrganizations,
    SqlRunnerSubjects,
)
from baton_server.identity.adapters.persistence.sign_in import (
    SqlIdentityLinks,
    SqlMemberIdentities,
    SqlProviderTests,
    SqlSignInPolicies,
)
from baton_server.identity.application.erasure import MemberErasure
from baton_server.journal.adapters.persistence import ChainRepository, JournalRepository, TextRepository
from baton_server.journal.adapters.persistence.journal import RetentionRepository
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.clock import PostgresDatabaseClock
from packages.server.tests.integration.units import in_unit, slice_of

ISSUER = "https://id.baton.test/realms/operator"


@pytest.fixture
async def context(baton: Any) -> AsyncIterator[ApplicationContext]:
    beans = (
        SqlMembers,
        SqlOrganizations,
        SqlDevices,
        SqlInvitations,
        SqlAwayPeriods,
        SqlMemberIdentities,
        SqlSignInPolicies,
        SqlProviderTests,
        SqlIdentityLinks,
        SqlConnectorRevocations,
        SqlRunnerSubjects,
        JournalRepository,
        ChainRepository,
        TextRepository,
        RetentionRepository,
    )
    async with slice_of(baton, *beans, pool_size=2) as started:
        yield started


def erasure() -> MemberErasure:
    texts = TextRepository()
    journal = Journal(
        JournalRepository(),
        PostgresDatabaseClock(),
        reader=ChainRepository(),
        texts=texts,
        text_writer=texts,
        retention=RetentionRepository(),
    )
    return MemberErasure(
        SqlMembers(),
        SqlOrganizations(),
        SqlDevices(),
        SqlInvitations(),
        SqlAwayPeriods(),
        journal,
        PostgresDatabaseClock(),
        SqlMemberIdentities(),
        SqlSignInPolicies(),
        SqlProviderTests(),
        SqlIdentityLinks(),
        SqlConnectorRevocations(),
        SqlRunnerSubjects(),
    )


async def backfilled_member(baton: Any, org: Any) -> uuid.UUID:
    """Ben, deactivated, with the identity revision 0047's backfill gives a member with a sign-in subject."""
    ben = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.members (org_id, id, kind, status, display_name, email, oidc_issuer, oidc_subject) "
            "VALUES ($1, $2, 'person', 'deactivated', 'Ben Okafor', 'ben@acme.test', $3, 'ben-sub')",
            org.id,
            ben,
            ISSUER,
        )
        await connection.execute(
            "INSERT INTO baton.member_identities (org_id, id, member_id, provider_id, issuer, subject, subject_hash, "
            "linked_via) VALUES ($1, $2, $3, NULL, $4, 'ben-sub', $5, 'backfill')",
            org.id,
            uuid.uuid4(),
            ben,
            ISSUER,
            hashlib.sha256(ISSUER.encode() + b"\x00" + b"ben-sub").digest(),
        )
    return ben


async def test_erasing_a_backfilled_member_leaves_no_issuer_or_subject_and_journals_the_unlink(
    baton: Any, context: Any, organization: Any
) -> None:
    ben = await backfilled_member(baton, organization)
    settings = TransactionSettings(organization.id, None, "erasure")

    await in_unit(settings, lambda: erasure().erase(organization.id, ben))

    async with baton.transaction("baton_owner", organization.id, journaled=False) as connection:
        current = await connection.fetch(
            "SELECT issuer, subject, pairwise_sub, subject_hash, unlinked_reason FROM baton.member_identities "
            "WHERE member_id = $1",
            ben,
        )
        history = await connection.fetch(
            "SELECT issuer, subject, pairwise_sub FROM baton.member_identities_history WHERE member_id = $1", ben
        )
        entries = await connection.fetch(
            "SELECT type, payload::text AS payload FROM baton.journal_entries WHERE org_id = $1 "
            "ORDER BY recorded_at, seq",
            organization.id,
        )
    recomputed = hashlib.sha256(ISSUER.encode() + b"\x00" + b"ben-sub").digest()
    assert [(row["issuer"], row["subject"], row["pairwise_sub"], row["unlinked_reason"]) for row in current] == [
        (None, None, None, "erased")
    ]
    assert bytes(current[0]["subject_hash"]) != recomputed
    assert all((row["issuer"], row["subject"], row["pairwise_sub"]) == (None, None, None) for row in history)
    kinds = [row["type"] for row in entries]
    assert kinds[-2:] == ["member.identity_unlinked", "member.erased"]
    unlinked = json.loads(entries[-2]["payload"])
    assert (unlinked["provider"], unlinked["reason"]) == (None, "erased")


async def test_an_erased_members_subject_hash_is_replaced_in_the_row_and_every_version(
    baton: Any, context: Any, organization: Any
) -> None:
    """D382: a hash a member row held (a restored or imported row) outlives the erasure neither in ``members`` nor in
    ``members_history``."""
    ben = await backfilled_member(baton, organization)
    held = hashlib.sha256(ISSUER.encode() + b"\x00" + b"ben-sub").digest()
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE baton.members SET subject_hash = $3, version = version + 1 WHERE org_id = $1 AND id = $2",
            organization.id,
            ben,
            held,
        )

    await in_unit(TransactionSettings(organization.id, None, "erasure"), lambda: erasure().erase(organization.id, ben))

    async with baton.transaction("baton_owner", organization.id, journaled=False) as connection:
        live = await connection.fetchval("SELECT subject_hash FROM baton.members WHERE id = $1", ben)
        versions = await connection.fetch("SELECT subject_hash FROM baton.members_history WHERE id = $1", ben)
    assert live is not None
    assert bytes(live) != held
    assert versions, "the member had earlier versions"
    assert all(row["subject_hash"] is not None and bytes(row["subject_hash"]) == bytes(live) for row in versions)


async def person(baton: Any, org: Any, name: str, email: str, status: str = "deactivated") -> uuid.UUID:
    member = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.members (org_id, id, kind, status, display_name, email) "
            "VALUES ($1, $2, 'person', $3, $4, $5)",
            org.id,
            member,
            status,
            name,
            email,
        )
    return member


async def add_text(connection: Any, org: Any, author: uuid.UUID, body: str) -> uuid.UUID:
    text_id = uuid.uuid4()
    await connection.execute(
        "INSERT INTO baton.texts (org_id, id, field, author_member_id, body, salt, commitment) "
        "VALUES ($1, $2, 'reason', $3, $4::text, substring(sha256(convert_to($4::text, 'UTF8')) FROM 1 FOR 16), "
        "sha256(convert_to($4::text, 'UTF8')))",
        org.id,
        text_id,
        author,
        body,
    )
    return text_id


async def links_moving(baton: Any, org: Any, moves: list[tuple[uuid.UUID, str, str]]) -> dict[str, uuid.UUID]:
    """One identity link per ``(member, state, reason)`` to a provider of the organization, each reason a text the
    organization's admin wrote; a reason named twice is one text both links share, as one request writes it."""
    texts: dict[str, uuid.UUID] = {}
    provider = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO baton.identity_providers (org_id, id, kind, name, status, issuer, client_id, "
            "secret_ciphertext, secret_nonce, secret_key_id, secret_last4, secret_ends_on, secret_set_at, groups_from, "
            "created_by_member_id) VALUES ($1, $2, 'oidc', 'Company sign-in', 'off', $3, 'baton-console', "
            "'\\x00'::bytea, $4, 'k1', 'wxyz', current_date + 365, now(), 'none', $5)",
            org.id,
            provider,
            f"https://login.{org.slug}.test/oidc",
            b"n" * 12,
            org.member_id,
        )
        for member_id, state, reason in moves:
            if reason not in texts:
                texts[reason] = await add_text(connection, org, org.member_id, reason)
            await connection.execute(
                "INSERT INTO baton.identity_links (org_id, id, member_id, provider_id, state, created_by_member_id, "
                "reason_text_id, expires_at) VALUES ($1, $2, $3, $4, $5, $6, $7, now() + interval '7 days')",
                org.id,
                uuid.uuid4(),
                member_id,
                provider,
                state,
                org.member_id,
                texts[reason],
            )
    return texts


async def stored_texts(baton: Any, org: Any, text_ids: list[uuid.UUID]) -> dict[uuid.UUID, Any]:
    async with baton.transaction("baton_owner", org.id, journaled=False) as connection:
        rows = await connection.fetch(
            "SELECT id, body, salt, erased_at, commitment FROM baton.texts WHERE org_id = $1 AND id = ANY ($2::uuid[])",
            org.id,
            text_ids,
        )
    return {row["id"]: row for row in rows}


def erasing(org: Any) -> TransactionSettings:
    return TransactionSettings(org.id, None, "erasure")


async def test_erasure_deletes_every_runner_subject_that_names_her_and_keeps_bens(
    baton: Any, context: Any, organization: Any
) -> None:
    ana = await person(baton, organization, "Ana Lima", "ana.lima@acme.test")
    ben = await person(baton, organization, "Ben Okafor", "ben.okafor@acme.test", "active")
    environment = uuid.uuid4()
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "INSERT INTO baton.runner_environments (org_id, id, platform, name, issuer, audience, jwks_uri, "
            "environment_claim, environment_value, member_claim, created_by_member_id) VALUES ($1, $2, "
            "'codex-cloud', 'Field research runners', 'https://issuer.example', 'baton', "
            "'https://issuer.example/jwks', 'env', 'research', 'sub', $3)",
            organization.id,
            environment,
            organization.member_id,
        )
        for subject, member_id in (("ana-desk", ana), ("ana-survey", ana), ("ben-desk", ben)):
            await connection.execute(
                "INSERT INTO baton.runner_member_subjects (org_id, environment_id, subject, member_id) "
                "VALUES ($1, $2, $3, $4)",
                organization.id,
                environment,
                subject,
                member_id,
            )

    await in_unit(erasing(organization), lambda: erasure().erase(organization.id, ana))

    async with baton.transaction("baton_owner", organization.id, journaled=False) as connection:
        left = await connection.fetch(
            "SELECT subject, member_id FROM baton.runner_member_subjects WHERE org_id = $1 ORDER BY subject",
            organization.id,
        )
    assert [(row["subject"], row["member_id"]) for row in left] == [("ben-desk", ben)]


async def test_erasure_erases_the_reason_of_a_link_that_moved_her_keeping_its_commitment_and_bens_reason(
    baton: Any, context: Any, organization: Any
) -> None:
    ana = await person(baton, organization, "Ana Lima", "ana.lima@acme.test")
    ben = await person(baton, organization, "Ben Okafor", "ben.okafor@acme.test", "active")
    texts = await links_moving(
        baton,
        organization,
        [
            (ana, "revoked", "Ana Lima's survey account moves to the company sign-in"),
            (ben, "open", "Ben Okafor's account moves to the company sign-in"),
        ],
    )
    hers, bens = (
        texts["Ana Lima's survey account moves to the company sign-in"],
        texts["Ben Okafor's account moves to the company sign-in"],
    )
    before = await stored_texts(baton, organization, [hers, bens])

    await in_unit(erasing(organization), lambda: erasure().erase(organization.id, ana))

    after = await stored_texts(baton, organization, [hers, bens])
    assert (after[hers]["body"], after[hers]["salt"]) == (None, None)
    assert after[hers]["erased_at"] is not None
    assert bytes(after[hers]["commitment"]) == bytes(before[hers]["commitment"])
    assert after[bens]["body"] == "Ben Okafor's account moves to the company sign-in"
    assert after[bens]["erased_at"] is None


async def test_a_reason_one_request_gave_her_link_and_another_persons_is_erased_for_both(
    baton: Any, context: Any, organization: Any
) -> None:
    """D706: the reason of a request that moved several people names them all; the erasure cannot tell whether it
    names her, so it goes, and the other person's link keeps its commitment."""
    ana = await person(baton, organization, "Ana Lima", "ana.lima@acme.test")
    carl = await person(baton, organization, "Carl Nyberg", "carl.nyberg@acme.test", "active")
    reason = "Ana Lima and Carl Nyberg move to the company sign-in"
    texts = await links_moving(baton, organization, [(ana, "revoked", reason), (carl, "open", reason)])

    await in_unit(erasing(organization), lambda: erasure().erase(organization.id, ana))

    shared = (await stored_texts(baton, organization, [texts[reason]]))[texts[reason]]
    assert (shared["body"], shared["erased_at"] is not None) == (None, True)


async def test_erasure_deletes_her_connector_revocation_watermarks_and_keeps_bens(
    baton: Any, context: Any, organization: Any
) -> None:
    ana = await person(baton, organization, "Ana Lima", "ana.lima@acme.test")
    ben = await person(baton, organization, "Ben Okafor", "ben.okafor@acme.test", "active")
    async with baton.transaction("baton_app", organization.id) as connection:
        for member_id, client in ((ana, "claude-ai"), (ana, "chatgpt"), (ben, "claude-ai")):
            await connection.execute(
                "INSERT INTO baton.connector_revocations (org_id, member_id, mcp_client_id, not_before) "
                "VALUES ($1, $2, $3, now())",
                organization.id,
                member_id,
                client,
            )

    await in_unit(erasing(organization), lambda: erasure().erase(organization.id, ana))

    async with baton.transaction("baton_owner", organization.id, journaled=False) as connection:
        left = await connection.fetch(
            "SELECT member_id, mcp_client_id FROM baton.connector_revocations WHERE org_id = $1", organization.id
        )
    assert [(row["member_id"], row["mcp_client_id"]) for row in left] == [(ben, "claude-ai")]


async def test_erasure_deletes_an_invitation_at_a_case_and_unicode_variant_of_her_email(
    baton: Any, context: Any, organization: Any
) -> None:
    """Invitations compare emails by ``joining.email_key`` (trimmed, NFC, case-folded; D342): an invitation an admin
    typed in another case and in decomposed form names her too, and goes; another person's stays."""
    anais = await person(baton, organization, "Ana\u00efs Lima", "ana\u00efs.lima@acme.test")  # NFC, as she signed in
    async with baton.transaction("baton_app", organization.id) as connection:
        for email in ("ANAI\u0308S.LIMA@acme.test", "ben.okafor@acme.test"):  # decomposed, in upper case
            await connection.execute(
                "INSERT INTO baton.invitations (org_id, id, email, invited_by, expires_at) "
                "VALUES ($1, $2, $3, $4, now() + interval '7 days')",
                organization.id,
                uuid.uuid4(),
                email,
                organization.member_id,
            )

    await in_unit(erasing(organization), lambda: erasure().erase(organization.id, anais))

    async with baton.transaction("baton_owner", organization.id, journaled=False) as connection:
        left = await connection.fetch("SELECT email FROM baton.invitations WHERE org_id = $1", organization.id)
    assert [row["email"] for row in left] == ["ben.okafor@acme.test"]
