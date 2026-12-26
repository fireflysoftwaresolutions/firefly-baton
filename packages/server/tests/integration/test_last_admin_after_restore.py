"""After a restore whose organization's only active admin is a member erased after the restored moment, ``baton-server
erasures reapply`` leaves her as she is and says to make another person admin, ``baton-server admins add`` does it as
the operator, journaled as ``system`` with a fixed reason and the operator's ticket, and tells every active admin, and
the rerun erases her; on PostgreSQL 17, as an operator runs it (docs/operations/runbooks/restore.md).

A backup is taken while Ana, the admin, is the organization's only admin, with Ben and Dan its members. After it, Cat
joins and becomes an admin, Ana leaves (her work going to Cat) and her erasure is approved, and the data request job
erases her in the live database. In the restored backup:

- the first run answers ``last admin`` for Ana and exits 1: the last-admin rule refuses her deactivation, and nothing
  of hers changes;
- the operator makes Ben an admin under a ticket, and Ben and Ana, the active admins, are told; a second ``admins add``,
  for Dan, is refused, since Ben can do it in the console;
- the rerun deactivates Ana with no successor (Cat is not in the backup), erases her and tells Ben, and exits 0.
"""

from __future__ import annotations

import asyncio
import re
import subprocess
import sys
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

import pytest

from baton_protocol.ids import encode
from packages.server.tests.integration.test_erasure_reapply_after_restore import (
    add_person,
    back_up,
    deactivate,
    drop,
    erasure_list,
    outcomes,
    personal_data,
    reapply,
)
from packages.server.tests.integration.test_jobs_command import JOB_SECONDS, server_environment

TICKET = "INC-4711"


@dataclass(frozen=True)
class Restored:
    backup: Any
    org: Any
    ben: uuid.UUID
    dan: uuid.UUID
    before: dict[str, Any]
    first: subprocess.CompletedProcess[str]
    after_first: dict[str, Any]
    added: subprocess.CompletedProcess[str]
    refused: subprocess.CompletedProcess[str]
    second: subprocess.CompletedProcess[str]


def admins_add(database: Any, org: Any, member_id: uuid.UUID) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "baton_server.main",
            "admins",
            "add",
            encode("org", org.id),
            str(member_id),
            "--ticket",
            TICKET,
        ],
        env=server_environment(database),
        capture_output=True,
        text=True,
        timeout=JOB_SECONDS,
        check=False,
    )


@pytest.fixture(scope="module")
def restored(
    database_factory: Callable[..., Any], make_organization: Callable[[Any], Any], tmp_path_factory: Any
) -> Iterator[Restored]:
    source = database_factory("baton_last_admin_src")
    org = source.run(make_organization(source))
    ana = org.member_id

    async def before_the_backup() -> tuple[uuid.UUID, uuid.UUID]:
        async with source.transaction("baton_app", org.id) as connection:
            ben = await add_person(connection, org, "Ben", "active")
            dan = await add_person(connection, org, "Dan", "active")
        return ben, dan

    ben, dan = source.run(before_the_backup())
    backup_name = source.run(back_up(source))
    backup = type(source)(source.cluster, backup_name)
    try:

        async def after_the_backup() -> None:
            async with source.transaction("baton_app", org.id) as connection:
                cat = await add_person(connection, org, "Cat", "active")
                await connection.execute(
                    "UPDATE baton.members SET org_role = 'admin' WHERE org_id = $1 AND id = $2", org.id, cat
                )
                await deactivate(connection, org, ana, cat)
                await connection.execute(
                    "INSERT INTO baton.data_requests (org_id, id, kind, member_id, requested_by_member_id, state, "
                    "approved_by_member_id, due_at) VALUES ($1, $2, 'erasure', $3, $3, 'approved', $4, "
                    "now() + interval '30 days')",
                    org.id,
                    uuid.uuid4(),
                    ana,
                    cat,
                )

        source.run(after_the_backup())
        job = subprocess.run(
            [sys.executable, "-m", "baton_server.main", "job", "run", "DataRequestJobs.run"],
            env=server_environment(source),
            capture_output=True,
            text=True,
            timeout=JOB_SECONDS,
            check=False,
        )
        assert job.returncode == 0, job.stderr[-3000:]
        assert source.run(personal_data(source, org, ana))["status"] == "erased", "the live database erased her"
        listing = tmp_path_factory.mktemp("restore") / "erasures.jsonl"
        listing.write_text(source.run(erasure_list(source, backup)), encoding="utf-8")
        before = backup.run(personal_data(backup, org, ana))
        first = reapply(backup, listing)
        after_first = backup.run(personal_data(backup, org, ana))
        added = admins_add(backup, org, ben)
        refused = admins_add(backup, org, dan)
        second = reapply(backup, listing)
        yield Restored(backup, org, ben, dan, before, first, after_first, added, refused, second)
    finally:
        asyncio.run(drop(source.cluster, backup_name))


def test_the_only_admin_is_left_as_restored_and_the_command_names_the_way_out(restored: Restored) -> None:
    org = restored.org
    ana = encode("mbr", org.member_id)

    assert restored.first.returncode == 1, restored.first.stderr[-3000:]
    assert outcomes(restored.first) == {ana: "last admin"}
    assert re.search(
        rf"^last admin: member {ana} of organization {encode('org', org.id)} .*"
        rf"baton-server admins add {encode('org', org.id)} <member> --ticket <ticket>, then run this command again$",
        restored.first.stdout,
        re.M,
    ), restored.first.stdout
    assert restored.after_first == restored.before
    assert restored.before["status"] == "active"


def test_the_operator_makes_ben_admin_journaled_as_system_with_the_fixed_reason_and_ticket(restored: Restored) -> None:
    backup, org = restored.backup, restored.org

    async def facts() -> tuple[str, list[Any]]:
        async with backup.connect() as connection:
            role = await connection.fetchval(
                "SELECT org_role FROM baton.members WHERE org_id = $1 AND id = $2", org.id, restored.ben
            )
            entries = await connection.fetch(
                "SELECT e.subject_id, e.trust, e.member_id, e.payload ->> 'org_role' AS org_role, t.field, t.body, "
                "t.author_member_id FROM baton.journal_entries e "
                "JOIN baton.texts t ON t.org_id = e.org_id AND t.id = (e.text_refs -> 0 ->> 'text_id')::uuid "
                "WHERE e.org_id = $1 AND e.type = 'member.role_changed' ORDER BY e.seq",
                org.id,
            )
        return role, [tuple(row) for row in entries]

    role, entries = backup.run(facts())

    assert restored.added.returncode == 0, restored.added.stderr[-3000:]
    assert (
        f"admin added: member {encode('mbr', restored.ben)} of organization {encode('org', org.id)}\n"
        in restored.added.stdout
    )
    assert role == "admin"
    reason = "the only active admin was erased after the restored moment; ticket INC-4711"
    assert entries == [(str(restored.ben), "system", None, "admin", "reason", reason, None)]


def test_every_active_admin_is_told_that_the_operator_made_ben_an_admin(restored: Restored) -> None:
    backup, org = restored.backup, restored.org

    async def told() -> list[tuple[str, str, str]]:
        async with backup.connect() as connection:
            rows = await connection.fetch(
                "SELECT member_id, kind, summary FROM baton.inbox_items WHERE org_id = $1 AND ref_type = 'member' "
                "AND ref_id = $2 ORDER BY member_id",
                org.id,
                encode("mbr", restored.ben),
            )
        return [(str(row["member_id"]), row["kind"], row["summary"]) for row in rows]

    summary = (
        "The operator made a member an admin after a restore (ticket INC-4711): the organization's only active admin "
        "was erased after the restored moment. Check the organization's admins."
    )
    assert backup.run(told()) == sorted(
        [(str(restored.ben), "notice", summary), (str(org.member_id), "notice", summary)]
    )


def test_a_second_admin_while_ben_is_one_is_refused(restored: Restored) -> None:
    assert restored.refused.returncode == 1
    assert "refused: The organization has another active admin" in restored.refused.stderr


def test_the_rerun_deactivates_and_erases_ana_and_tells_ben(restored: Restored) -> None:
    backup, org = restored.backup, restored.org

    async def notices() -> list[tuple[str, str]]:
        async with backup.connect() as connection:
            rows = await connection.fetch(
                "SELECT ref_id, summary FROM baton.inbox_items WHERE org_id = $1 AND member_id = $2 "
                "AND ref_type = 'member' AND ref_id = $3",
                org.id,
                restored.ben,
                encode("mbr", org.member_id),
            )
        return [(row["ref_id"], row["summary"]) for row in rows]

    assert restored.second.returncode == 0, restored.second.stderr[-3000:]
    assert outcomes(restored.second) == {
        encode("mbr", org.member_id): "deactivated again with no successor and re-applied"
    }
    ana = backup.run(personal_data(backup, org, org.member_id))
    assert (ana["email"], ana["status"]) == (None, "erased")
    ((about, summary),) = backup.run(notices())
    assert about == encode("mbr", org.member_id)
    assert summary.startswith("former member "), summary
