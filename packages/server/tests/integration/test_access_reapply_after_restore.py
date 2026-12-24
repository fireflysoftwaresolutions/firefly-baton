"""After a restore, ``baton-server revocations reapply`` applies again the project grants removed or lowered and the
team members removed or lowered that the restore lost, on PostgreSQL 17, as an operator runs it (ADR 0037, the
backups threat; docs/operations/runbooks/restore.md).

A backup is taken of an organization where Ana (its only admin) and Cy lead the team Core, Bob, Dee and Kim are its
members, Eve is the only lead of Docs, Gil leads Data and Dee is its viewer, and Data's project Survey, seen by its team
only, grants Bob contributor rights, Cy maintainer rights and Dee contributor rights. After it, the live database
journals: Bob's grant removed (his work there to Gil) and Bob removed from Core (his work to Ana), Cy's grant lowered to
viewer (her work to Ana, who may not work in Survey), Dee's grant raised to maintainer and Dee raised to member of Data,
Dee made a viewer of Core (her work to Cy), Kim removed from Core (her work to Gil, who may not work in Core's
project), Cy lowered from lead to member of Core, Ivy made a lead of Docs and Eve removed from it, and a grant and a
team member removed for a project and a team created after the backup. ``deploy/postgres/revocations.sql`` lists them
from the restored moment on, and the command applies them to the restored backup:

- Bob's grant and membership go, each with a handoff to the receiver the live journal named, as ``system``;
- Cy's grant is lowered to viewer and Kim leaves Core, and nothing of theirs moves, since their receivers may not work
  there: Ana is told of each;
- Dee's raised grant and Data role stay as the backup holds them (nothing is raised), and she becomes a viewer of Core,
  her work handed to Cy; Cy becomes a member of Core;
- Eve is the only lead of Docs in the backup: she stays, ``last lead``, Ana is told, and the line does not block;
- Fay's Survey grant is removed after the backup, her work to Hal, whom the backup holds deactivated though his
  contributor grant there stays: her grant goes, nothing of hers moves to a person who cannot sign in, and Ana is told;
- the project and the team created after the backup are ``absent``;
- a second run finds every change applied already, and tells Ana nothing again while her notices are open.
"""

from __future__ import annotations

import asyncio
import re
import subprocess
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

import pytest

from baton_protocol.ids import encode
from packages.server.tests.integration.test_erasure_reapply_after_restore import add_person, back_up, drop
from packages.server.tests.integration.test_revocations_reapply_after_restore import (
    journal,
    revocation_list,
    revocations,
)


@dataclass(frozen=True)
class People:
    bob: uuid.UUID
    cy: uuid.UUID
    dee: uuid.UUID
    eve: uuid.UUID
    gil: uuid.UUID
    kim: uuid.UUID
    fay: uuid.UUID
    hal: uuid.UUID
    docs: uuid.UUID
    data: uuid.UUID
    survey: uuid.UUID
    later: dict[str, uuid.UUID]


@dataclass(frozen=True)
class Restored:
    backup: Any
    org: Any
    people: People
    first: subprocess.CompletedProcess[str]
    second: subprocess.CompletedProcess[str]


async def add_team(connection: Any, org: Any, name: str, members: dict[uuid.UUID, str]) -> uuid.UUID:
    team_id = uuid.uuid4()
    await connection.execute("INSERT INTO baton.teams (org_id, id, name) VALUES ($1, $2, $3)", org.id, team_id, name)
    for member_id, role in members.items():
        await connection.execute(
            "INSERT INTO baton.team_members (org_id, team_id, member_id, role) VALUES ($1, $2, $3, $4)",
            org.id,
            team_id,
            member_id,
            role,
        )
    return team_id


async def before_the_backup(source: Any, org: Any) -> People:
    async with source.transaction("baton_app", org.id) as connection:
        bob, cy, dee, eve, gil, kim, fay = [
            await add_person(connection, org, name, "active")
            for name in ("Bob", "Cy", "Dee", "Eve", "Gil", "Kim", "Fay")
        ]
        hal = await add_person(connection, org, "Hal", "deactivated")
        core = ((org.member_id, "lead"), (cy, "lead"), (bob, "member"), (dee, "member"), (kim, "member"))
        for member_id, role in core:
            await connection.execute(
                "INSERT INTO baton.team_members (org_id, team_id, member_id, role) VALUES ($1, $2, $3, $4) "
                "ON CONFLICT (org_id, team_id, member_id) DO UPDATE SET role = excluded.role",
                org.id,
                org.team_id,
                member_id,
                role,
            )
        docs = await add_team(connection, org, "Docs", {eve: "lead"})
        data = await add_team(connection, org, "Data", {gil: "lead", dee: "viewer"})
        survey = uuid.uuid4()
        await connection.execute(
            "INSERT INTO baton.projects (org_id, id, key, name, team_id, visibility) "
            "VALUES ($1, $2, $3, 'Survey', $4, 'team')",
            org.id,
            survey,
            f"{org.slug}/survey",
            data,
        )
        granted = ((bob, "contributor"), (cy, "maintainer"), (dee, "contributor"), (fay, "contributor"))
        for member_id, role in (*granted, (hal, "contributor")):
            await connection.execute(
                "INSERT INTO baton.project_grants (org_id, project_id, member_id, role, granted_by) "
                "VALUES ($1, $2, $3, $4, $5)",
                org.id,
                survey,
                member_id,
                role,
                gil,
            )
    later = {name: uuid.uuid4() for name in ("project", "team", "member", "ivy")}
    return People(bob, cy, dee, eve, gil, kim, fay, hal, docs, data, survey, later)


async def handed(connection: Any, org: Any, member: uuid.UUID, receiver: uuid.UUID) -> str:
    """The handoff a live change journaled for the member's work, received by ``receiver``; answers its id."""
    handoff = str(uuid.uuid4())
    await journal(
        connection, org, "handoff.proposed", "handoff", handoff, {"receiver_kind": "member", "receiver": str(receiver)}
    )
    return handoff


async def after_the_backup(source: Any, org: Any, people: People) -> None:
    bob, cy, dee, eve, later = people.bob, people.cy, people.dee, people.eve, people.later
    async with source.transaction("baton_app", org.id) as connection:
        work = await handed(connection, org, bob, people.gil)
        removed = {"member": str(bob), "role": None, "previous_role": "contributor", "handoff": work}
        await journal(connection, org, "project.grant_removed", "project", people.survey, removed)
        work = await handed(connection, org, bob, org.member_id)
        await journal(
            connection, org, "team.member_removed", "team", org.team_id, {"member": str(bob), "handoff": work}
        )
        work = await handed(connection, org, cy, org.member_id)
        lowered = {"member": str(cy), "role": "viewer", "previous_role": "maintainer", "handoff": work}
        await journal(connection, org, "project.grant_set", "project", people.survey, lowered)
        work = await handed(connection, org, people.fay, people.hal)
        removed = {"member": str(people.fay), "role": None, "previous_role": "contributor", "handoff": work}
        await journal(connection, org, "project.grant_removed", "project", people.survey, removed)
        raised = {"member": str(dee), "role": "maintainer", "previous_role": "contributor"}
        await journal(connection, org, "project.grant_set", "project", people.survey, raised)
        await journal(connection, org, "team.role_changed", "team", people.data, {"member": str(dee), "role": "member"})
        work = await handed(connection, org, people.kim, people.gil)
        gone = {"member": str(people.kim), "handoff": work}
        await journal(connection, org, "team.member_removed", "team", org.team_id, gone)
        work = await handed(connection, org, dee, cy)
        viewer = {"member": str(dee), "role": "viewer", "handoff": work}
        await journal(connection, org, "team.role_changed", "team", org.team_id, viewer)
        await journal(connection, org, "team.role_changed", "team", org.team_id, {"member": str(cy), "role": "member"})
        await journal(
            connection, org, "team.member_added", "team", people.docs, {"member": str(later["ivy"]), "role": "lead"}
        )
        work = await handed(connection, org, eve, later["ivy"])
        await journal(
            connection, org, "team.member_removed", "team", people.docs, {"member": str(eve), "handoff": work}
        )
        gone = {"member": str(bob), "role": None, "previous_role": "viewer"}
        await journal(connection, org, "project.grant_removed", "project", later["project"], gone)
        await journal(connection, org, "team.member_removed", "team", later["team"], {"member": str(later["member"])})


@pytest.fixture(scope="module")
def restored(
    database_factory: Callable[..., Any], make_organization: Callable[[Any], Any], tmp_path_factory: Any
) -> Iterator[Restored]:
    source = database_factory("baton_access_src")
    org = source.run(make_organization(source))
    people = source.run(before_the_backup(source, org))
    backup_name = source.run(back_up(source))
    backup = type(source)(source.cluster, backup_name)
    try:
        source.run(after_the_backup(source, org, people))
        listing = tmp_path_factory.mktemp("restore") / "revocations.jsonl"
        listing.write_text(source.run(revocation_list(source, backup)), encoding="utf-8")
        first = revocations(backup, str(listing))
        second = revocations(backup, str(listing))
        yield Restored(backup, org, people, first, second)
    finally:
        asyncio.run(drop(source.cluster, backup_name))


def outcomes(completed: subprocess.CompletedProcess[str]) -> dict[str, str]:
    """The command's grant and team lines, by their project or team and member."""
    found = re.findall(
        r"^([a-z ]+): (grant on project|membership in team) (\w+) of member (\w+) ",
        completed.stdout,
        re.M,
    )
    return {f"{noun.split(' ')[0]} {subject} {member}": outcome for outcome, noun, subject, member in found}


def line(noun: str, subject: uuid.UUID, member: uuid.UUID) -> str:
    return f"{noun} {encode('prj' if noun == 'grant' else 'team', subject)} {encode('mbr', member)}"


def test_each_grant_and_team_change_the_backup_holds_is_applied_again_and_never_raises(restored: Restored) -> None:
    org, people = restored.org, restored.people
    later = people.later

    assert restored.first.returncode == 0, restored.first.stdout[-3000:] + restored.first.stderr[-3000:]
    assert outcomes(restored.first) == {
        line("grant", people.survey, people.bob): "revoked again",
        line("grant", people.survey, people.cy): "revoked again with no successor",
        line("grant", people.survey, people.dee): "already revoked",
        line("grant", people.survey, people.fay): "revoked again with no successor",
        line("grant", later["project"], people.bob): "absent",
        line("membership", org.team_id, people.bob): "revoked again",
        line("membership", org.team_id, people.dee): "revoked again",
        line("membership", org.team_id, people.cy): "revoked again",
        line("membership", org.team_id, people.kim): "revoked again with no successor",
        line("membership", people.data, people.dee): "already revoked",
        line("membership", people.docs, later["ivy"]): "absent",
        line("membership", people.docs, people.eve): "last lead",
        line("membership", later["team"], later["member"]): "absent",
    }


def test_the_restored_database_holds_the_lowered_rights_the_handoffs_and_the_notices(restored: Restored) -> None:
    backup, org, people = restored.backup, restored.org, restored.people

    async def state() -> dict[str, Any]:
        async with backup.connect() as connection:
            return {
                "grants": dict(
                    await connection.fetch(
                        "SELECT member_id, role FROM baton.project_grants WHERE org_id = $1 AND project_id = $2",
                        org.id,
                        people.survey,
                    )
                ),
                "core": dict(
                    await connection.fetch(
                        "SELECT member_id, role FROM baton.team_members WHERE org_id = $1 AND team_id = $2",
                        org.id,
                        org.team_id,
                    )
                ),
                "docs": dict(
                    await connection.fetch(
                        "SELECT member_id, role FROM baton.team_members WHERE org_id = $1 AND team_id = $2",
                        org.id,
                        people.docs,
                    )
                ),
                "data": dict(
                    await connection.fetch(
                        "SELECT member_id, role FROM baton.team_members WHERE org_id = $1 AND team_id = $2",
                        org.id,
                        people.data,
                    )
                ),
                "handoffs": sorted(
                    (str(row[0]), str(row[1]))
                    for row in await connection.fetch(
                        "SELECT sender_member_id, receiver_member_id FROM baton.handoffs WHERE org_id = $1", org.id
                    )
                ),
                "told": sorted(
                    tuple(row)
                    for row in await connection.fetch(
                        "SELECT member_id, ref_type, ref_id FROM baton.inbox_items WHERE org_id = $1 "
                        "AND ref_type IN ('member', 'team') AND kind = 'notice'",
                        org.id,
                    )
                ),
                "attributions": sorted(
                    {
                        (row["type"], row["trust"])
                        for row in await connection.fetch(
                            "SELECT type, trust FROM baton.journal_entries WHERE org_id = $1 AND type IN "
                            "('project.grant_set', 'project.grant_removed', 'team.member_removed', "
                            "'team.role_changed')",
                            org.id,
                        )
                    }
                ),
            }

    found = backup.run(state())

    assert found["grants"] == {people.cy: "viewer", people.dee: "contributor", people.hal: "contributor"}
    assert found["core"] == {org.member_id: "lead", people.cy: "member", people.dee: "viewer"}
    assert found["docs"] == {people.eve: "lead"}
    assert found["data"] == {people.gil: "lead", people.dee: "viewer"}
    assert found["handoffs"] == sorted(
        [(str(people.bob), str(people.gil)), (str(people.bob), str(org.member_id)), (str(people.dee), str(people.cy))]
    )
    only_lead = (org.member_id, "team", encode("team", people.docs))
    nobody = [(org.member_id, "member", encode("mbr", member)) for member in (people.cy, people.kim, people.fay)]
    assert found["told"] == sorted([*nobody, only_lead]), (
        "each notice once: a second run tells no admin again of the only lead while their first notice is open"
    )
    assert found["attributions"] == [
        ("project.grant_removed", "system"),
        ("project.grant_set", "system"),
        ("team.member_removed", "system"),
        ("team.role_changed", "system"),
    ]


def test_a_second_run_finds_every_grant_and_team_change_applied_already(restored: Restored) -> None:
    first, second = outcomes(restored.first), outcomes(restored.second)

    assert restored.second.returncode == 0
    assert second == {
        line: {"revoked again": "already revoked", "revoked again with no successor": "already revoked"}.get(
            outcome, outcome
        )
        for line, outcome in first.items()
    }
