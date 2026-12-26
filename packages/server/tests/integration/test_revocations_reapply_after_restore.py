"""After a restore, ``baton-server revocations reapply`` applies again the revocations the restore lost, on PostgreSQL
17, as an operator runs it (ADR 0037, the backups threat; docs/operations/runbooks/restore.md).

A backup of the database is taken while everything below is live: Ana's tokens (one later revoked as compromised, one
later rotated, one never touched), her old laptop and her Claude connector, her delegation to a survey bot with its
delegated token, the bot's own token, her console session, Bob and Cy, admins, Dee and Gus, members, and a second
organization whose only admin is Zed. After it, the live database journals the revocations: the compromised token, the
rotation, the lost laptop, the delegation, Bob's deactivation and then his demotion to member, Cy lowered to member,
Dee raised to admin then lowered to auditor, Gus's deactivation naming Fay, who joined after the backup, Zed's
deactivation and demotion, a later watermark of Ana's connector client, and one of each kind for what the backup never
held (a token, a device, a delegation and two members created after it, and Fay with a watermark). It also journals the
sign-in changes (an organization has one provider at a time): Ana's company sign-in provider turned off, Kim's
organization's provider turned off and removed, Lee's turned off and on again, Bob's identity link revoked, a verified
domain removed, the cleaner service account disabled, the porter service account disabled, which revoked its token,
and then enabled again, a legal hold set on Ana's organization and released on Zed's, and
Zed's provider turned off, which his organization still requires in the backup; and one sign-in change of each kind
for what the backup never held.
``deploy/postgres/revocations.sql`` lists them from the restored moment on, and the command applies them to the
restored backup:

- each kind the backup holds is revoked again, as ``system``; each it never held is ``absent``;
- Bob, deactivated again first, is still lowered to member, though Ana is the only active admin left by then;
- Gus's successor is not in the backup: nothing is handed over, Ana is told, and his chat connector loses its sign-ins
  as at any deactivation, though the live database's list holds no watermark of his;
- Dee is a member in the backup, below the auditor role the list names: a role is never raised (``already revoked``);
- Zed is his organization's only active admin there: both his lines are ``last admin``, nothing of his changes, and the
  command exits 1;
- the sign-in changes and the service account are applied again as ``system``, and never turn anything on: the
  provider turned on again stays as the backup holds it, with no line; Zed's provider stays on, ``still required``, and
  Zed is told; the legal holds are applied again, set and released, and Zed is told of the release, as the
  runbook's check of each release line finds it in the live journal;
- the porter account, enabled again, stays active, but the token its disable revoked is revoked again: sent to
  ``baton-server`` running on the restored backup, it answers 401 ``token-revoked``;
- Ana's console session ends;
- a second run finds every revocation applied already, and tells Zed nothing again while his notice is open;
- ``--all-tokens`` then revokes the two tokens nobody revoked, the bot's among them, and moves the watermark of every
  connector client, Ana's and Gus's, and exits 0.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import json
import re
import subprocess
import sys
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest

from baton_protocol.ids import encode
from baton_server.identity.domain.tokens import RevocationReason, TokenKind, generate_token
from packages.server.tests.integration.test_erasure_reapply_after_restore import add_person, back_up, drop
from packages.server.tests.integration.test_identity_erasure import add_text
from packages.server.tests.integration.test_jobs_command import JOB_SECONDS, server_environment
from packages.server.tests.integration.test_shutdown import STARTUP_SECONDS
from packages.server.tests.mcp.support import free_port

ROOT = Path(__file__).resolve().parents[4]
RUNBOOK = ROOT / "docs/operations/runbooks/restore.md"
REVOCATIONS_SQL = ROOT / "deploy/postgres/revocations.sql"
CLIENT = "dyn-claude-1"
GUS_CLIENT = "dyn-claude-2"


@dataclass(frozen=True)
class Ids:
    compromised: uuid.UUID
    rotated: uuid.UUID
    untouched: uuid.UUID
    delegated: uuid.UUID
    bot: uuid.UUID
    laptop: uuid.UUID
    connector: uuid.UUID
    delegation: uuid.UUID
    console: uuid.UUID
    bob: uuid.UUID
    cy: uuid.UUID
    dee: uuid.UUID
    gus: uuid.UUID
    gus_connector: uuid.UUID
    providers: dict[str, uuid.UUID]
    link: uuid.UUID
    domain: uuid.UUID
    cleaner: uuid.UUID
    cleaner_token: uuid.UUID
    porter: uuid.UUID
    porter_token: uuid.UUID
    porter_secret: str
    zed_org: Any
    kim_org: Any
    lee_org: Any
    later: dict[str, uuid.UUID]


@dataclass(frozen=True)
class Restored:
    backup: Any
    org: Any
    ids: Ids
    watermark: dt.datetime
    first: subprocess.CompletedProcess[str]
    watermark_after_first: dt.datetime
    second: subprocess.CompletedProcess[str]
    everything: subprocess.CompletedProcess[str]
    before_everything: dt.datetime
    before_first: dt.datetime
    gus_watermark: dt.datetime | None
    live: Any
    listing: str
    since: dt.datetime
    porter_answer: tuple[int, str | None]


async def journal(connection: Any, org: Any, kind: str, subject_type: str, subject_id: Any, payload: Any) -> None:
    """One entry on the organization's chain, as the live database recorded it."""
    chain = await connection.fetchval(
        "SELECT id FROM baton.journal_chains WHERE org_id = $1 AND kind = 'organization'", org.id
    )
    head = await connection.fetchrow("SELECT seq, hash FROM baton.baton_journal_lock_head($1)", chain)
    await connection.execute(
        "INSERT INTO baton.journal_entries (org_id, chain_id, seq, recorded_at, id, type, subject_type, subject_id, "
        "trust, payload, prev_hash, hash) VALUES ($1, $2, $3, now(), $4, $5, $6, $7, 'console', $8::jsonb, $9, $10)",
        org.id,
        chain,
        int(head["seq"]) + 1,
        uuid.uuid4(),
        kind,
        subject_type,
        str(subject_id),
        json.dumps(payload),
        head["hash"],
        hashlib.sha256(f"{kind}:{subject_id}:{uuid.uuid4()}".encode()).digest(),
    )


async def add_token(connection: Any, org: Any, device_id: uuid.UUID) -> uuid.UUID:
    token_id = uuid.uuid4()
    await connection.execute(
        "INSERT INTO baton.tokens (org_id, id, kind, token_hash, subject_member_id, actor_agent_id, device_id, scopes, "
        "family_id, expires_at) VALUES ($1, $2, 'device', sha256(uuid_send($2::uuid)), $3, $4, $5, ARRAY['read'], $2, "
        "now() + interval '30 days')",
        org.id,
        token_id,
        org.member_id,
        org.agent_id,
        device_id,
    )
    await journal(connection, org, "token.issued", "token", token_id, {"kind": "device", "scopes": ["read"]})
    return token_id


async def add_device(
    connection: Any, org: Any, name: str, *, client: str | None = None, member: uuid.UUID | None = None
) -> uuid.UUID:
    device_id = uuid.uuid4()
    await connection.execute(
        "INSERT INTO baton.devices (org_id, id, member_id, kind, name, platform, connector_auth, mcp_client_id) "
        "VALUES ($1, $2, $3, $4, $5, 'macos', $6, $7)",
        org.id,
        device_id,
        member or org.member_id,
        "connector" if client else "local",
        name,
        "oauth" if client else None,
        client,
    )
    return device_id


async def add_provider(connection: Any, org: Any, name: str) -> uuid.UUID:
    """A sign-in provider of the organization, turned on."""
    provider = uuid.uuid4()
    await connection.execute(
        "INSERT INTO baton.identity_providers (org_id, id, kind, name, status, issuer, client_id, secret_ciphertext, "
        "secret_nonce, secret_key_id, secret_last4, secret_ends_on, secret_set_at, groups_from, created_by_member_id, "
        "turned_on_at) VALUES ($1, $2, 'oidc', $3, 'on', $4, 'baton-console', '\\x00'::bytea, $5, 'k1', 'wxyz', "
        "current_date + 365, now(), 'none', $6, now())",
        org.id,
        provider,
        name,
        f"https://login.{org.slug}.test/{name.lower().replace(' ', '-')}",
        b"n" * 12,
        org.member_id,
    )
    return provider


async def before_the_backup(source: Any, org: Any, zed_org: Any, kim_org: Any, lee_org: Any) -> Ids:
    async with source.transaction("baton_app", org.id) as connection:
        laptop = await add_device(connection, org, "ana-old")
        connector = await add_device(connection, org, "claude", client=CLIENT)
        compromised, rotated, untouched = [await add_token(connection, org, org.device_id) for _ in range(3)]
        account = uuid.uuid4()
        await connection.execute(
            "INSERT INTO baton.service_accounts (org_id, id, name, created_by) VALUES ($1, $2, 'survey-bot', $3)",
            org.id,
            account,
            org.member_id,
        )
        delegation = uuid.uuid4()
        await connection.execute(
            "INSERT INTO baton.delegations (org_id, id, member_id, service_account_id, scopes, project_ids, "
            "expires_at) VALUES ($1, $2, $3, $4, ARRAY['read'], ARRAY[$5::uuid], now() + interval '30 days')",
            org.id,
            delegation,
            org.member_id,
            account,
            org.project_id,
        )
        delegated, bot = uuid.uuid4(), uuid.uuid4()
        await connection.execute(
            "INSERT INTO baton.tokens (org_id, id, kind, token_hash, subject_member_id, actor_service_account_id, "
            "delegation_id, scopes, family_id, expires_at) VALUES ($1, $2, 'delegated', sha256(uuid_send($2::uuid)), "
            "$3, $4, $5, ARRAY['read'], $2, now() + interval '30 days')",
            org.id,
            delegated,
            org.member_id,
            account,
            delegation,
        )
        await connection.execute(
            "INSERT INTO baton.tokens (org_id, id, kind, token_hash, subject_service_account_id, scopes, family_id, "
            "expires_at) VALUES ($1, $2, 'service', sha256(uuid_send($2::uuid)), $3, ARRAY['read'], $2, "
            "now() + interval '30 days')",
            org.id,
            bot,
            account,
        )
        baton_session, console = uuid.uuid4(), uuid.uuid4()
        await connection.execute(
            "INSERT INTO baton.sessions (org_id, id, member_id, agent_id, host_kind, liveness, trust, lease_end) "
            "VALUES ($1, $2, $3, $4, 'direct', 'calls', 'console', now() + interval '10 minutes')",
            org.id,
            baton_session,
            org.member_id,
            org.agent_id,
        )
        await connection.execute(
            "INSERT INTO baton.console_sessions (org_id, id, session_hash, csrf_hash, member_id, baton_session_id, "
            "expires_at, idle_expires_at, auth_time) VALUES ($1, $2, sha256(uuid_send($2::uuid)), "
            "sha256(uuid_send($5::uuid)), $3, $4, now() + interval '12 hours', now() + interval '8 hours', now())",
            org.id,
            console,
            org.member_id,
            baton_session,
            uuid.uuid4(),
        )
        bob = await add_person(connection, org, "Bob", "active")
        cy = await add_person(connection, org, "Cy", "active")
        dee = await add_person(connection, org, "Dee", "active")
        gus = await add_person(connection, org, "Gus", "active")
        gus_connector = await add_device(connection, org, "gus-claude", client=GUS_CLIENT, member=gus)
        providers = {"company": await add_provider(connection, org, "company")}
        link = uuid.uuid4()
        await connection.execute(
            "INSERT INTO baton.identity_links (org_id, id, member_id, provider_id, state, created_by_member_id, "
            "reason_text_id, expires_at) VALUES ($1, $2, $3, $4, 'open', $5, $6, now() + interval '7 days')",
            org.id,
            link,
            bob,
            providers["company"],
            org.member_id,
            await add_text(connection, org, org.member_id, "Bob signs in through the company provider"),
        )
        domain = uuid.uuid4()
        await connection.execute(
            "INSERT INTO baton.verified_domains (org_id, id, domain, status, join_on_verified_email, challenge, "
            "verified_at) VALUES ($1, $2, $3, 'verified', true, repeat('c', 43), now())",
            org.id,
            domain,
            f"{org.slug}.test",
        )
        cleaner = uuid.uuid4()
        await connection.execute(
            "INSERT INTO baton.service_accounts (org_id, id, name, created_by) VALUES ($1, $2, 'cleaner', $3)",
            org.id,
            cleaner,
            org.member_id,
        )
        porter = uuid.uuid4()
        await connection.execute(
            "INSERT INTO baton.service_accounts (org_id, id, name, created_by) VALUES ($1, $2, 'porter', $3)",
            org.id,
            porter,
            org.member_id,
        )
        cleaner_token = uuid.uuid4()
        await connection.execute(
            "INSERT INTO baton.tokens (org_id, id, kind, token_hash, subject_service_account_id, scopes, family_id, "
            "expires_at) VALUES ($1, $2, 'service', sha256(uuid_send($2::uuid)), $3, ARRAY['read'], $2, "
            "now() + interval '30 days')",
            org.id,
            cleaner_token,
            cleaner,
        )
        porter_secret = generate_token(TokenKind.SERVICE)
        porter_token = uuid.uuid4()
        await connection.execute(
            "INSERT INTO baton.tokens (org_id, id, kind, token_hash, subject_service_account_id, scopes, family_id, "
            "expires_at) VALUES ($1, $2, 'service', $3, $4, ARRAY['read'], $2, now() + interval '30 days')",
            org.id,
            porter_token,
            porter_secret.token_hash,
            porter,
        )
        await connection.execute(
            "UPDATE baton.members SET org_role = 'admin' WHERE org_id = $1 AND id = ANY($2::uuid[])", org.id, [bob, cy]
        )
        await connection.execute(
            "INSERT INTO baton.connector_revocations (org_id, member_id, mcp_client_id, not_before) "
            "VALUES ($1, $2, $3, now() - interval '30 days')",
            org.id,
            org.member_id,
            CLIENT,
        )
    for name, other in (("old", kim_org), ("again", lee_org)):
        async with source.transaction("baton_app", other.id) as connection:
            providers[name] = await add_provider(connection, other, name)
    async with source.transaction("baton_app", zed_org.id) as connection:
        providers["zed"] = await add_provider(connection, zed_org, "zed")
        await connection.execute(
            "UPDATE baton.organizations SET legal_hold = true, sign_in_required = true, sign_in_required_since = now() "
            "WHERE id = $1",
            zed_org.id,
        )
    later = {
        name: uuid.uuid4()
        for name in ("token", "device", "delegation", "member", "role", "provider", "link", "domain", "account")
    }
    return Ids(
        compromised,
        rotated,
        untouched,
        delegated,
        bot,
        laptop,
        connector,
        delegation,
        console,
        bob,
        cy,
        dee,
        gus,
        gus_connector,
        providers,
        link,
        domain,
        cleaner,
        cleaner_token,
        porter,
        porter_token,
        porter_secret.plaintext,
        zed_org,
        kim_org,
        lee_org,
        later,
    )


async def after_the_backup(source: Any, org: Any, ids: Ids) -> tuple[dt.datetime, uuid.UUID]:
    """The live database's revocations; answers the later watermark of Ana's connector client and Fay's id."""
    async with source.transaction("baton_app", org.id) as connection:
        await journal(connection, org, "token.revoked", "token", ids.compromised, {"reason": "compromised"})
        await journal(connection, org, "token.rotated", "token", ids.rotated, {"successor": str(uuid.uuid4())})
        await journal(connection, org, "device.revoked", "device", ids.laptop, {"reason": "lost", "tokens_revoked": 0})
        await journal(connection, org, "delegation.revoked", "delegation", ids.delegation, {"scopes": ["read"]})
        await journal(connection, org, "member.deactivated", "member", ids.bob, {"successor": str(org.member_id)})
        await journal(connection, org, "member.role_changed", "member", ids.cy, {"org_role": "member"})
        await journal(connection, org, "member.role_changed", "member", ids.bob, {"org_role": "member"})
        await journal(connection, org, "member.role_changed", "member", ids.dee, {"org_role": "admin"})
        await journal(connection, org, "member.role_changed", "member", ids.dee, {"org_role": "auditor"})
        later = ids.later
        await journal(connection, org, "token.revoked", "token", later["token"], {"reason": "logout"})
        await journal(connection, org, "device.revoked", "device", later["device"], {"reason": "revoked"})
        await journal(connection, org, "delegation.revoked", "delegation", later["delegation"], {})
        await journal(connection, org, "member.deactivated", "member", later["member"], {"successor": None})
        await journal(connection, org, "member.role_changed", "member", later["role"], {"org_role": "member"})
        fay = await add_person(connection, org, "Fay", "active")
        await journal(connection, org, "member.deactivated", "member", ids.gus, {"successor": str(fay)})
        providers = ids.providers
        await journal(connection, org, "identity_provider.disabled", "identity_provider", providers["company"], {})
        await journal(connection, org, "identity_link.revoked", "identity_link", ids.link, {"member": str(ids.bob)})
        await journal(connection, org, "domain.removed", "domain", ids.domain, {"domain": f"{org.slug}.test"})
        await journal(connection, org, "service_account.disabled", "service_account", ids.cleaner, {})
        await journal(connection, org, "service_account.disabled", "service_account", ids.porter, {})
        # As updateServiceAccount journals a disable: the account, then each token it revoked, in the same unit.
        revoked = {"reason": RevocationReason.ADMIN.value}
        await journal(connection, org, "token.revoked", "token", ids.porter_token, revoked)
        await journal(connection, org, "org.legal_hold_set", "org", org.id, {})
        await journal(connection, org, "identity_provider.disabled", "identity_provider", later["provider"], {})
        await journal(connection, org, "identity_link.revoked", "identity_link", later["link"], {})
        await journal(connection, org, "domain.removed", "domain", later["domain"], {"domain": "later.test"})
        await journal(connection, org, "service_account.disabled", "service_account", later["account"], {})
        watermark = await connection.fetchval("SELECT date_trunc('milliseconds', now())")
        for member_id in (org.member_id, fay):
            await connection.execute(
                "INSERT INTO baton.connector_revocations (org_id, member_id, mcp_client_id, not_before) "
                "VALUES ($1, $2, $3, $4) ON CONFLICT (org_id, member_id, mcp_client_id) "
                "DO UPDATE SET not_before = excluded.not_before",
                org.id,
                member_id,
                CLIENT,
                watermark,
            )
    async with source.transaction("baton_app", org.id) as connection:
        await journal(connection, org, "service_account.enabled", "service_account", ids.porter, {})
    for kind in ("identity_provider.disabled", "identity_provider.removed"):
        async with source.transaction("baton_app", ids.kim_org.id) as connection:
            await journal(connection, ids.kim_org, kind, "identity_provider", ids.providers["old"], {})
    for kind in ("identity_provider.disabled", "identity_provider.enabled"):
        async with source.transaction("baton_app", ids.lee_org.id) as connection:
            await journal(connection, ids.lee_org, kind, "identity_provider", ids.providers["again"], {})
    zed_org = ids.zed_org
    async with source.transaction("baton_app", zed_org.id) as connection:
        await journal(connection, zed_org, "member.deactivated", "member", zed_org.member_id, {"successor": None})
        await journal(connection, zed_org, "member.role_changed", "member", zed_org.member_id, {"org_role": "member"})
        await journal(connection, zed_org, "org.legal_hold_released", "org", zed_org.id, {})
        await journal(connection, zed_org, "identity_provider.disabled", "identity_provider", ids.providers["zed"], {})
    return watermark, fay


async def revocation_list(live: Any, restored: Any) -> str:
    """``psql -At -v since=… -f deploy/postgres/revocations.sql`` on the live database, ``since`` the newest journal
    entry of the restored one, as the runbook has the operator run it."""
    async with restored.connect() as connection:
        since = await connection.fetchval("SELECT max(recorded_at) FROM baton.journal_entries")
    query = REVOCATIONS_SQL.read_text(encoding="utf-8").replace(":'since'", "$1::text")
    async with live.connect() as connection:
        rows = await connection.fetch(query, since.isoformat())
    return "".join(f"{row[0]}\n" for row in rows)


def revocations(database: Any, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "baton_server.main", "revocations", "reapply", *arguments],
        env=server_environment(database),
        capture_output=True,
        text=True,
        timeout=JOB_SECONDS,
        check=False,
    )


def outcomes(completed: subprocess.CompletedProcess[str]) -> dict[str, str]:
    """The command's own lines (pyfly's log shares standard output in the test profile), by what they name."""
    found = re.findall(
        r"^([a-z ]+): (token|device|delegation|member|role of member|watermark of connector client \"[^\"]+\" of "
        r"member|sign-in provider|identity link|domain|service account|legal hold of organization) (\w+)",
        completed.stdout,
        re.M,
    )
    return {f"{noun.split(' ')[0]} {subject}": outcome for outcome, noun, subject in found}


def ready(url: str) -> bool:
    try:
        return httpx.get(f"{url}/v1/meta", timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


def answer_to_bearer(database: Any, secret: str, folder: Path) -> tuple[int, str | None]:
    """The status and problem slug of ``GET /v1/me`` with ``secret`` as its bearer, from ``baton-server`` started as
    an operator starts it on ``database``, its scheduler off so no job writes there while the other tests read it."""
    port = free_port()
    url = f"http://127.0.0.1:{port}"
    environment = {
        **server_environment(database),
        "PYFLY_SCHEDULING_ENABLED": "false",
        "PYFLY_SERVER_HOST": "127.0.0.1",
        "PYFLY_SERVER_PORT": str(port),
        "PYFLY_MANAGEMENT_SERVER_PORT": str(port),
        "PYFLY_BATON_PUBLIC_URL": url,
    }
    path = folder / "baton-server.log"
    with path.open("wb") as log:
        process = subprocess.Popen(
            [sys.executable, "-m", "baton_server.main"], env=environment, stdout=log, stderr=subprocess.STDOUT
        )
        try:
            deadline = time.monotonic() + STARTUP_SECONDS
            while not ready(url):
                if process.poll() is not None or time.monotonic() > deadline:
                    log.flush()
                    pytest.fail(f"baton-server did not start: {path.read_text(errors='replace')[-3000:]}")
                time.sleep(0.2)
            answered = httpx.get(f"{url}/v1/me", headers={"Authorization": f"Bearer {secret}"}, timeout=10)
        finally:
            process.kill()
            process.wait()
    return answered.status_code, answered.json().get("slug")


@pytest.fixture(scope="module")
def restored(
    database_factory: Callable[..., Any], make_organization: Callable[[Any], Any], tmp_path_factory: Any
) -> Iterator[Restored]:
    source = database_factory("baton_revocations_src")
    org = source.run(make_organization(source))
    zed_org = source.run(make_organization(source))
    kim_org = source.run(make_organization(source))
    lee_org = source.run(make_organization(source))
    ids = source.run(before_the_backup(source, org, zed_org, kim_org, lee_org))
    backup_name = source.run(back_up(source))
    backup = type(source)(source.cluster, backup_name)
    try:
        watermark, fay = source.run(after_the_backup(source, org, ids))
        ids.later["fay"] = fay
        listing = tmp_path_factory.mktemp("restore") / "revocations.jsonl"
        listing.write_text(source.run(revocation_list(source, backup)), encoding="utf-8")

        async def newest() -> dt.datetime:
            async with backup.connect() as connection:
                return await connection.fetchval("SELECT max(recorded_at) FROM baton.journal_entries")

        since = backup.run(newest())

        async def now() -> dt.datetime:
            async with backup.connect() as connection:
                return await connection.fetchval("SELECT now()")

        before_first = backup.run(now())
        first = revocations(backup, str(listing))

        async def watermark_of_ana() -> dt.datetime:
            async with backup.connect() as connection:
                return await connection.fetchval(
                    "SELECT not_before FROM baton.connector_revocations WHERE org_id = $1 AND member_id = $2 "
                    "AND mcp_client_id = $3",
                    org.id,
                    org.member_id,
                    CLIENT,
                )

        async def watermark_of_gus() -> dt.datetime | None:
            async with backup.connect() as connection:
                return await connection.fetchval(
                    "SELECT not_before FROM baton.connector_revocations WHERE org_id = $1 AND member_id = $2 "
                    "AND mcp_client_id = $3",
                    org.id,
                    ids.gus,
                    GUS_CLIENT,
                )

        watermark_after_first = backup.run(watermark_of_ana())
        gus_watermark = backup.run(watermark_of_gus())
        second = revocations(backup, str(listing))
        # Before --all-tokens, which revokes every token anyway.
        porter_answer = answer_to_bearer(backup, ids.porter_secret, tmp_path_factory.mktemp("server"))
        before_everything = backup.run(now())
        everything = revocations(backup, "--all-tokens")
        yield Restored(
            backup,
            org,
            ids,
            watermark,
            first,
            watermark_after_first,
            second,
            everything,
            before_everything,
            before_first,
            gus_watermark,
            source,
            listing.read_text(encoding="utf-8"),
            since,
            porter_answer,
        )
    finally:
        asyncio.run(drop(source.cluster, backup_name))


def named(ids: Ids, org: Any) -> dict[str, str]:
    """How the command names each line of the list, by what it revokes."""
    later = ids.later
    return {
        "compromised": f"token {encode('tok', ids.compromised)}",
        "rotated": f"token {encode('tok', ids.rotated)}",
        "laptop": f"device {encode('dev', ids.laptop)}",
        "delegation": f"delegation {encode('dlg', ids.delegation)}",
        "bob": f"member {encode('mbr', ids.bob)}",
        "bob's role": f"role {encode('mbr', ids.bob)}",
        "gus": f"member {encode('mbr', ids.gus)}",
        "cy": f"role {encode('mbr', ids.cy)}",
        "dee": f"role {encode('mbr', ids.dee)}",
        "watermark": f"watermark {encode('mbr', org.member_id)}",
        "later token": f"token {encode('tok', later['token'])}",
        "later device": f"device {encode('dev', later['device'])}",
        "later delegation": f"delegation {encode('dlg', later['delegation'])}",
        "later member": f"member {encode('mbr', later['member'])}",
        "later role": f"role {encode('mbr', later['role'])}",
        "fay": f"watermark {encode('mbr', later['fay'])}",
        "zed": f"member {encode('mbr', ids.zed_org.member_id)}",
        "zed's role": f"role {encode('mbr', ids.zed_org.member_id)}",
        "company": f"sign-in {encode('idp', ids.providers['company'])}",
        "kim's provider": f"sign-in {encode('idp', ids.providers['old'])}",
        "zed's provider": f"sign-in {encode('idp', ids.providers['zed'])}",
        "link": f"identity {encode('lnk', ids.link)}",
        "domain": f"domain {encode('dom', ids.domain)}",
        "cleaner": f"service {encode('sva', ids.cleaner)}",
        "porter's token": f"token {encode('tok', ids.porter_token)}",
        "hold": f"legal {encode('org', org.id)}",
        "zed's hold": f"legal {encode('org', ids.zed_org.id)}",
        "later provider": f"sign-in {encode('idp', later['provider'])}",
        "later link": f"identity {encode('lnk', later['link'])}",
        "later domain": f"domain {encode('dom', later['domain'])}",
        "later account": f"service {encode('sva', later['account'])}",
    }


def test_each_kind_the_backup_holds_is_revoked_again_and_each_it_never_held_is_absent(restored: Restored) -> None:
    lines = named(restored.ids, restored.org)

    assert restored.first.returncode == 1, restored.first.stderr[-3000:]
    assert outcomes(restored.first) == {
        lines["compromised"]: "revoked again",
        lines["rotated"]: "revoked again",
        lines["laptop"]: "revoked again",
        lines["delegation"]: "revoked again",
        lines["bob"]: "revoked again",
        lines["bob's role"]: "revoked again",
        lines["gus"]: "revoked again with no successor",
        lines["cy"]: "revoked again",
        lines["dee"]: "already revoked",
        lines["watermark"]: "revoked again",
        lines["later token"]: "absent",
        lines["later device"]: "absent",
        lines["later delegation"]: "absent",
        lines["later member"]: "absent",
        lines["later role"]: "absent",
        lines["fay"]: "absent",
        lines["zed"]: "last admin",
        lines["zed's role"]: "last admin",
        lines["company"]: "revoked again",
        lines["kim's provider"]: "revoked again",
        lines["zed's provider"]: "still required",
        lines["link"]: "revoked again",
        lines["domain"]: "revoked again",
        lines["cleaner"]: "revoked again",
        lines["porter's token"]: "revoked again",
        lines["hold"]: "applied again",
        lines["zed's hold"]: "applied again",
        lines["later provider"]: "absent",
        lines["later link"]: "absent",
        lines["later domain"]: "absent",
        lines["later account"]: "absent",
    }
    assert encode("idp", restored.ids.providers["again"]) not in restored.first.stdout, "turned on again: no line"
    assert str(restored.ids.porter) not in restored.listing, "enabled again after its disable: not listed"
    assert re.search(
        r"^31 revocations: 14 revoked again, 1 revoked again with no successor, 2 applied again, 1 already revoked, "
        r"10 absent, 1 still required, 2 last admin; 1 console session ended$",
        restored.first.stdout,
        re.M,
    ), restored.first.stdout


def test_the_restored_database_holds_each_revocation_journaled_as_system(restored: Restored) -> None:
    backup, org, ids = restored.backup, restored.org, restored.ids

    async def state() -> dict[str, Any]:
        async with backup.connect() as connection:
            tokens = dict(
                await connection.fetch(
                    "SELECT id, revoked_reason FROM baton.tokens WHERE org_id = $1 AND id = ANY($2::uuid[])",
                    org.id,
                    [ids.compromised, ids.rotated, ids.delegated],
                )
            )
            return {
                "tokens": tokens,
                "grace": await connection.fetchval(
                    "SELECT grace_until FROM baton.tokens WHERE org_id = $1 AND id = $2", org.id, ids.rotated
                ),
                "laptop": await connection.fetchval(
                    "SELECT status FROM baton.devices WHERE org_id = $1 AND id = $2", org.id, ids.laptop
                ),
                "delegation": await connection.fetchval(
                    "SELECT revoked_at IS NOT NULL FROM baton.delegations WHERE org_id = $1 AND id = $2",
                    org.id,
                    ids.delegation,
                ),
                "roles": dict(
                    await connection.fetch(
                        "SELECT id, org_role || ' ' || status FROM baton.members WHERE org_id = $1 "
                        "AND id = ANY($2::uuid[])",
                        org.id,
                        [ids.bob, ids.cy, ids.dee, ids.gus],
                    )
                ),
                "told": [
                    tuple(row)
                    for row in await connection.fetch(
                        "SELECT member_id, ref_id, summary FROM baton.inbox_items WHERE org_id = $1 "
                        "AND ref_type = 'member'",
                        org.id,
                    )
                ],
                "zed": await connection.fetchval(
                    "SELECT org_role || ' ' || status FROM baton.members WHERE org_id = $1 AND id = $2",
                    ids.zed_org.id,
                    ids.zed_org.member_id,
                ),
                "console": await connection.fetchval(
                    "SELECT ended_at IS NOT NULL FROM baton.console_sessions WHERE org_id = $1 AND id = $2",
                    org.id,
                    ids.console,
                ),
                "attributions": [
                    tuple(row)
                    for row in await connection.fetch(
                        "SELECT type, trust FROM baton.journal_entries WHERE org_id = $1 AND type IN "
                        "('token.revoked', 'device.revoked', 'delegation.revoked', 'member.deactivated', "
                        "'member.role_changed') ORDER BY seq",
                        org.id,
                    )
                ],
            }

    found = backup.run(state())

    assert found["tokens"] == {ids.compromised: "compromised", ids.rotated: "rotated", ids.delegated: "admin"}
    assert found["grace"] is None, "a rotation applied again leaves no grace"
    assert found["laptop"] == "lost"
    assert found["delegation"] is True
    assert found["roles"] == {
        ids.bob: "member deactivated",
        ids.cy: "member active",
        ids.dee: "member active",
        ids.gus: "member deactivated",
    }
    ((told, about, summary),) = found["told"]
    assert (told, about) == (org.member_id, encode("mbr", ids.gus))
    assert summary.startswith("a member was deactivated again after a restore, with no successor")
    assert restored.gus_watermark is not None, "Gus's chat connector keeps its sign-ins"
    assert restored.gus_watermark >= restored.before_first
    assert found["zed"] == "admin active"
    assert restored.watermark_after_first == restored.watermark
    assert found["console"] is True
    assert {trust for _, trust in found["attributions"]} == {"system"}
    assert {kind for kind, _ in found["attributions"]} == {
        "token.revoked",
        "device.revoked",
        "delegation.revoked",
        "member.deactivated",
        "member.role_changed",
    }


def test_a_second_run_finds_every_revocation_applied_already(restored: Restored) -> None:
    lines = named(restored.ids, restored.org)
    first = outcomes(restored.first)

    second = outcomes(restored.second)

    assert restored.second.returncode == 1
    again = {"revoked again": "already revoked", "applied again": "already applied"}
    assert second == {
        line: again.get(outcome.removesuffix(" with no successor"), outcome) for line, outcome in first.items()
    }
    assert second[lines["zed"]] == "last admin"
    assert re.search(r"; 0 console sessions ended$", restored.second.stdout, re.M), restored.second.stdout


def test_all_tokens_revokes_the_token_nobody_revoked_and_every_connector_sign_in(restored: Restored) -> None:
    backup, org, ids = restored.backup, restored.org, restored.ids

    async def state() -> tuple[dict[uuid.UUID, str], dt.datetime, str]:
        async with backup.connect() as connection:
            reasons = dict(
                await connection.fetch(
                    "SELECT id, revoked_reason FROM baton.tokens WHERE org_id = $1 AND id = ANY($2::uuid[])",
                    org.id,
                    [ids.untouched, ids.bot],
                )
            )
            watermark = await connection.fetchval(
                "SELECT not_before FROM baton.connector_revocations WHERE org_id = $1 AND member_id = $2 "
                "AND mcp_client_id = $3",
                org.id,
                org.member_id,
                CLIENT,
            )
            trust = await connection.fetchval(
                "SELECT trust FROM baton.journal_entries WHERE org_id = $1 AND type = 'token.revoked' "
                "AND subject_id = $2",
                org.id,
                str(ids.untouched),
            )
        return reasons, watermark, trust

    reasons, watermark, trust = backup.run(state())

    assert restored.everything.returncode == 0, restored.everything.stderr[-3000:]
    assert re.search(
        r"^every token revoked: 2 tokens and the watermarks of 2 connector clients in 4 organizations; "
        r"0 console sessions ended$",
        restored.everything.stdout,
        re.M,
    ), restored.everything.stdout
    assert (reasons, trust) == ({ids.untouched: "admin", ids.bot: "admin"}, "system")
    assert watermark >= restored.before_everything


def test_the_sign_in_changes_are_applied_again_as_system_and_never_turn_anything_on(restored: Restored) -> None:
    backup, org, ids = restored.backup, restored.org, restored.ids
    zed_org = ids.zed_org

    async def state() -> dict[str, Any]:
        async with backup.connect() as connection:
            providers = dict(
                await connection.fetch(
                    "SELECT id, status || CASE WHEN secret_ciphertext IS NULL THEN ' wiped' ELSE '' END "
                    "FROM baton.identity_providers WHERE id = ANY($1::uuid[])",
                    list(ids.providers.values()),
                )
            )
            return {
                "providers": providers,
                "link": await connection.fetchval(
                    "SELECT state FROM baton.identity_links WHERE org_id = $1 AND id = $2", org.id, ids.link
                ),
                "domain": tuple(
                    await connection.fetchrow(
                        "SELECT removed_at IS NOT NULL, join_on_verified_email FROM baton.verified_domains "
                        "WHERE org_id = $1 AND id = $2",
                        org.id,
                        ids.domain,
                    )
                ),
                "cleaner": tuple(
                    await connection.fetchrow(
                        "SELECT a.status, t.revoked_reason FROM baton.service_accounts a JOIN baton.tokens t "
                        "ON t.org_id = a.org_id AND t.subject_service_account_id = a.id WHERE a.org_id = $1 "
                        "AND a.id = $2",
                        org.id,
                        ids.cleaner,
                    )
                ),
                "porter": await connection.fetchval(
                    "SELECT status FROM baton.service_accounts WHERE org_id = $1 AND id = $2", org.id, ids.porter
                ),
                "holds": dict(
                    await connection.fetch(
                        "SELECT id, legal_hold FROM baton.organizations WHERE id = ANY($1::uuid[])",
                        [org.id, zed_org.id],
                    )
                ),
                "zed told": [
                    tuple(row)
                    for row in await connection.fetch(
                        "SELECT member_id, ref_type, ref_id FROM baton.inbox_items WHERE org_id = $1 "
                        "AND ref_type = 'identity_provider'",
                        zed_org.id,
                    )
                ],
                "attributions": sorted(
                    {
                        (row["type"], row["trust"])
                        for row in await connection.fetch(
                            "SELECT type, trust FROM baton.journal_entries WHERE org_id = ANY($1::uuid[]) AND type IN "
                            "('identity_provider.disabled', 'identity_provider.removed', 'identity_link.revoked', "
                            "'domain.removed', 'service_account.disabled', 'org.legal_hold_set', "
                            "'org.legal_hold_released')",
                            [org.id, zed_org.id, ids.kim_org.id, ids.lee_org.id],
                        )
                    }
                ),
            }

    found = backup.run(state())

    assert found["providers"] == {
        ids.providers["company"]: "off",
        ids.providers["old"]: "removed wiped",
        ids.providers["again"]: "on",
        ids.providers["zed"]: "on",
    }
    assert found["link"] == "revoked"
    assert found["domain"] == (True, False)
    assert found["cleaner"] == ("disabled", "admin")
    assert found["porter"] == "active", "an account enabled again after its last disable stays as the backup holds it"
    assert found["holds"] == {org.id: True, zed_org.id: False}
    told = (zed_org.member_id, "identity_provider", encode("idp", ids.providers["zed"]))
    assert found["zed told"] == [told], "a second run tells no admin again while their first notice is open"
    assert found["attributions"] == [
        ("domain.removed", "system"),
        ("identity_link.revoked", "system"),
        ("identity_provider.disabled", "system"),
        ("identity_provider.removed", "system"),
        ("org.legal_hold_released", "system"),
        ("org.legal_hold_set", "system"),
        ("service_account.disabled", "system"),
    ]


def test_an_account_enabled_again_stays_active_and_the_token_its_disable_revoked_answers_401(
    restored: Restored,
) -> None:
    """The composition end to end: the restore keeps the porter account active (its last change is the enable), and
    applies again the token.revoked its disable journaled, so the token answers 401 for its revocation, not for a
    disabled account, from a server running on the restored backup."""
    backup, org, ids = restored.backup, restored.org, restored.ids

    async def state() -> tuple[Any, ...]:
        async with backup.connect() as connection:
            row = await connection.fetchrow(
                "SELECT a.status, t.revoked_reason, t.revoked_at < $3, (SELECT array_agg(e.trust ORDER BY e.seq) "
                "FROM baton.journal_entries e WHERE e.org_id = t.org_id AND e.type = 'token.revoked' "
                "AND e.subject_id = t.id::text) FROM baton.service_accounts a JOIN baton.tokens t "
                "ON t.org_id = a.org_id AND t.subject_service_account_id = a.id WHERE a.org_id = $1 AND a.id = $2",
                org.id,
                ids.porter,
                restored.before_everything,
            )
        return tuple(row)

    assert backup.run(state()) == ("active", "admin", True, ["system"]), "revoked again from the list, as system"
    assert restored.porter_answer == (401, "token-revoked")


def test_a_legal_hold_released_again_tells_every_active_admin_once_citing_the_entry(restored: Restored) -> None:
    backup, org, zed_org = restored.backup, restored.org, restored.ids.zed_org

    async def told() -> list[tuple[Any, ...]]:
        async with backup.connect() as connection:
            return [
                tuple(row)
                for row in await connection.fetch(
                    "SELECT org_id, member_id, ref_id, summary FROM baton.inbox_items "
                    "WHERE org_id = ANY($1::uuid[]) AND ref_type = 'org' ORDER BY org_id, created_at",
                    [org.id, zed_org.id],
                )
            ]

    found = backup.run(told())
    released = re.search(
        rf"^applied again: legal hold of organization {encode('org', zed_org.id)} \(journal entry (\d+), "
        r"recorded ([^)]+)\)",
        restored.first.stdout,
        re.M,
    )

    assert released is not None, restored.first.stdout
    ((where, member, about, summary),) = found
    assert (where, member, about) == (zed_org.id, zed_org.member_id, encode("org", zed_org.id))
    assert f"journal entry {released[1]} of the replaced database, recorded {released[2]}" in summary
    assert summary.startswith("A restore released the organization's legal hold again")


def test_the_runbooks_check_finds_each_release_line_as_its_organizations_last_hold_change(restored: Restored) -> None:
    """The runbook's own grep and query, read from restore.md: the release line of the list is the last hold change
    of its organization in the live database, with the line's seq."""
    zed_org = restored.ids.zed_org
    block = next(
        part for part in RUNBOOK.read_text(encoding="utf-8").split("```bash") if "org.legal_hold_released" in part
    )
    pattern = re.search(r"grep -F '([^']+)' revocations.jsonl", block)
    query = re.search(r"<<'SQL'\n(.*?)\n\s*SQL\n", block, re.S)
    assert pattern is not None, block
    assert query is not None, block

    releases = [json.loads(line) for line in restored.listing.splitlines() if pattern[1] in line]

    async def changes() -> list[tuple[Any, ...]]:
        async with restored.live.connect() as connection:
            rows = await connection.fetch(query[1].replace(":'since'", "$1::text"), restored.since.isoformat())
        return [tuple(row) for row in rows]

    rows = restored.live.run(changes())

    assert [(line["org"], line["legal_hold"]) for line in releases] == [(str(zed_org.id), False)]
    last = [row for row in rows if row[0] == zed_org.id][-1]
    assert (last[1], last[2]) == (releases[0]["seq"], "org.legal_hold_released")
    assert {row[2] for row in rows if row[0] == restored.org.id} == {"org.legal_hold_set"}


def test_a_legal_hold_applied_again_cites_the_replaced_databases_entry_in_its_reason(restored: Restored) -> None:
    backup, org, zed_org = restored.backup, restored.org, restored.ids.zed_org

    async def reasons() -> dict[tuple[Any, str], str]:
        async with backup.connect() as connection:
            rows = await connection.fetch(
                "SELECT e.org_id, e.type, t.body FROM baton.journal_entries e JOIN baton.texts t "
                "ON t.org_id = e.org_id AND t.id = (e.text_refs -> 0 ->> 'text_id')::uuid "
                "WHERE e.org_id = ANY($1::uuid[]) AND e.trust = 'system' "
                "AND e.type IN ('org.legal_hold_set', 'org.legal_hold_released')",
                [org.id, zed_org.id],
            )
        return {(row["org_id"], row["type"]): row["body"] for row in rows}

    def cited(organization: Any) -> str:
        found = re.search(
            rf"^applied again: legal hold of organization {encode('org', organization.id)} \(journal entry (\d+), "
            r"recorded ([^)]+)\)",
            restored.first.stdout,
            re.M,
        )
        assert found is not None, restored.first.stdout
        return f"journal entry {found[1]} of the replaced database, recorded {found[2]}"

    assert backup.run(reasons()) == {
        (org.id, "org.legal_hold_set"): "the legal hold was set after the restored moment and is set again after the "
        f"restore: {cited(org)}",
        (zed_org.id, "org.legal_hold_released"): "the legal hold was released after the restored moment and is "
        f"released again after the restore: {cited(zed_org)}",
    }
