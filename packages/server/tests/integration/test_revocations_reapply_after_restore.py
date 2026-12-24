"""After a restore, ``baton-server revocations reapply`` applies again the revocations the restore lost, on PostgreSQL
17, as an operator runs it (ADR 0037, the backups threat; docs/operations/runbooks/restore.md).

A backup of the database is taken while everything below is live: Ana's tokens (one later revoked as compromised, one
later rotated, one never touched), her old laptop and her Claude connector, her delegation to a survey bot with its
delegated token, the bot's own token, her console session, Bob and Cy, admins, Dee and Gus, members, and a second
organization whose only admin is Zed. After it, the live database journals the revocations: the compromised token, the
rotation, the lost laptop, the delegation, Bob's deactivation and then his demotion to member, Cy lowered to member,
Dee raised to admin then lowered to auditor, Gus's deactivation naming Fay, who joined after the backup, Zed's
deactivation and demotion, a later watermark of Ana's connector client, and one of each kind for what the backup never
held (a token, a device, a delegation and two members created after it, and Fay with a watermark).
``deploy/postgres/revocations.sql`` lists them from the restored moment on, and the command applies them to the
restored backup:

- each kind the backup holds is revoked again, as ``system``; each it never held is ``absent``;
- Bob, deactivated again first, is still lowered to member, though Ana is the only active admin left by then;
- Gus's successor is not in the backup: nothing is handed over, Ana is told, and his chat connector loses its sign-ins
  as at any deactivation, though the live database's list holds no watermark of his;
- Dee is a member in the backup, below the auditor role the list names: a role is never raised (``already revoked``);
- Zed is his organization's only active admin there: both his lines are ``last admin``, nothing of his changes, and the
  command exits 1;
- Ana's console session ends;
- a second run finds every revocation applied already;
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
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from baton_protocol.ids import encode
from packages.server.tests.integration.test_erasure_reapply_after_restore import add_person, back_up, drop
from packages.server.tests.integration.test_jobs_command import JOB_SECONDS, server_environment

ROOT = Path(__file__).resolve().parents[4]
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
    zed_org: Any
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


async def before_the_backup(source: Any, org: Any, zed_org: Any) -> Ids:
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
    later = {name: uuid.uuid4() for name in ("token", "device", "delegation", "member", "role")}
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
        zed_org,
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
    zed_org = ids.zed_org
    async with source.transaction("baton_app", zed_org.id) as connection:
        await journal(connection, zed_org, "member.deactivated", "member", zed_org.member_id, {"successor": None})
        await journal(connection, zed_org, "member.role_changed", "member", zed_org.member_id, {"org_role": "member"})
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
        r"member) (\w+) of organization",
        completed.stdout,
        re.M,
    )
    return {f"{noun.split(' ')[0]} {subject}": outcome for outcome, noun, subject in found}


@pytest.fixture(scope="module")
def restored(
    database_factory: Callable[..., Any], make_organization: Callable[[Any], Any], tmp_path_factory: Any
) -> Iterator[Restored]:
    source = database_factory("baton_revocations_src")
    org = source.run(make_organization(source))
    zed_org = source.run(make_organization(source))
    ids = source.run(before_the_backup(source, org, zed_org))
    backup_name = source.run(back_up(source))
    backup = type(source)(source.cluster, backup_name)
    try:
        watermark, fay = source.run(after_the_backup(source, org, ids))
        ids.later["fay"] = fay
        listing = tmp_path_factory.mktemp("restore") / "revocations.jsonl"
        listing.write_text(source.run(revocation_list(source, backup)), encoding="utf-8")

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
    }
    assert re.search(
        r"^18 revocations: 8 revoked again, 1 revoked again with no successor, 1 already revoked, 6 absent, "
        r"2 last admin; 1 console session ended$",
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
    assert second == {
        line: ("already revoked" if outcome.startswith("revoked again") else outcome) for line, outcome in first.items()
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
        r"^every token revoked: 2 tokens and the watermarks of 2 connector clients in 2 organizations; "
        r"0 console sessions ended$",
        restored.everything.stdout,
        re.M,
    ), restored.everything.stdout
    assert (reasons, trust) == ({ids.untouched: "admin", ids.bot: "admin"}, "system")
    assert watermark >= restored.before_everything
