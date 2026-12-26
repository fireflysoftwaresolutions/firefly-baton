"""After a restore and its erasures, ``baton-server data-requests reapply`` creates again the data requests the
restore lost that were still open, on PostgreSQL 17, as an operator runs it (ADR 0037 decision 11, D814;
docs/operations/runbooks/restore.md).

A backup is taken of an organization where Ana is the only admin, Eve has asked for her data (still open in the live
database too), Hal has an open export, Gus is erased and Pat is a placeholder. After it, the live database journals:
Bob asks for his erasure, Cy asks for hers and an admin approves it, Dee asks for her data and for an erasure that is
then completed, Hal's export completes and he asks again, a request for Gus, one for Pat and one for Ivy, who joined
after the backup. ``deploy/postgres/data-requests.sql`` lists the open ones from the restored moment on, after the
live database's newest entry, and the command, given the restored database's newest entry as ``--since`` as the
runbook reads it before any write, creates them again in the restored backup:

- Bob's, Cy's and Dee's open requests are ``re-created`` as ``system``, each with its first asked time, so its
  deadline stays, and Ana is told of each; Cy's comes back requested, never approved;
- Eve's is ``present``, Hal's ``open already``, Gus's ``erased``, Pat's and Ivy's ``absent``; Dee's completed erasure is
  not listed;
- a second run answers ``present`` for every request the first created again;
- a line asked after the list's head is ``out of window``: nothing changes, and the command exits 1.
"""

from __future__ import annotations

import asyncio
import datetime as dt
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

from baton_protocol.ids import decode, encode
from packages.server.tests.integration.test_erasure_reapply_after_restore import add_person, back_up, drop
from packages.server.tests.integration.test_jobs_command import JOB_SECONDS, server_environment
from packages.server.tests.integration.test_revocations_reapply_after_restore import journal

ROOT = Path(__file__).resolve().parents[4]
DATA_REQUESTS_SQL = ROOT / "deploy/postgres/data-requests.sql"


@dataclass(frozen=True)
class Restored:
    backup: Any
    org: Any
    people: dict[str, uuid.UUID]
    requests: dict[str, uuid.UUID]
    listing: list[dict[str, Any]]
    first: subprocess.CompletedProcess[str]
    second: subprocess.CompletedProcess[str]
    tampered: subprocess.CompletedProcess[str]


async def asked(connection: Any, org: Any, kind: str, member: uuid.UUID) -> uuid.UUID:
    request = uuid.uuid4()
    payload = {"kind": kind, "member": str(member)}
    await journal(connection, org, "data_request.created", "data_request", request, payload)
    return request


async def open_request(connection: Any, org: Any, kind: str, member: uuid.UUID) -> uuid.UUID:
    """A request the backup holds open: its row and its creation entry."""
    request = await asked(connection, org, kind, member)
    await connection.execute(
        "INSERT INTO baton.data_requests (org_id, id, kind, member_id, requested_by_member_id, due_at) "
        "VALUES ($1, $2, $3, $4, $4, now() + interval '1 hour')",
        org.id,
        request,
        kind,
        member,
    )
    return request


async def before_the_backup(source: Any, org: Any) -> tuple[dict[str, uuid.UUID], dict[str, uuid.UUID]]:
    async with source.transaction("baton_app", org.id) as connection:
        people = {name: await add_person(connection, org, name.title(), "active") for name in ("bob", "cy", "dee")}
        people["eve"] = await add_person(connection, org, "Eve", "active")
        people["hal"] = await add_person(connection, org, "Hal", "active")
        people["gus"], people["pat"], people["ivy"] = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        await connection.execute(
            "INSERT INTO baton.members (org_id, id, kind, status, display_name, pseudonym_no, erased_at) "
            "VALUES ($1, $2, 'person', 'erased', 'former member 1', 1, now())",
            org.id,
            people["gus"],
        )
        await connection.execute(
            "INSERT INTO baton.members (org_id, id, kind, status, display_name, placeholder_identity) "
            "VALUES ($1, $2, 'placeholder', 'active', 'pat@laptop', 'pat@laptop')",
            org.id,
            people["pat"],
        )
        requests = {
            "eve": await open_request(connection, org, "export", people["eve"]),
            "hal": await open_request(connection, org, "export", people["hal"]),
        }
    return people, requests


async def after_the_backup(source: Any, org: Any, people: dict[str, uuid.UUID], requests: dict[str, uuid.UUID]) -> None:
    async with source.transaction("baton_app", org.id) as connection:
        requests["bob"] = await asked(connection, org, "erasure", people["bob"])
        requests["cy"] = await asked(connection, org, "erasure", people["cy"])
        approved = {"kind": "erasure", "member": str(people["cy"])}
        await journal(connection, org, "data_request.approved", "data_request", requests["cy"], approved)
        requests["dee"] = await asked(connection, org, "export", people["dee"])
        requests["dee erased"] = await asked(connection, org, "erasure", people["dee"])
        done = {"kind": "erasure", "member": str(people["dee"])}
        await journal(connection, org, "data_request.completed", "data_request", requests["dee erased"], done)
        done = {"kind": "export", "member": str(people["hal"])}
        await journal(connection, org, "data_request.completed", "data_request", requests["hal"], done)
        requests["hal again"] = await asked(connection, org, "export", people["hal"])
        for name in ("gus", "pat", "ivy"):
            requests[name] = await asked(connection, org, "export", people[name])


async def request_list(live: Any, restored: Any) -> tuple[str, str]:
    """``since``, the newest journal entry of the restored database as ``psql -At`` prints it, then the list
    ``psql -At -v since=… -f deploy/postgres/data-requests.sql`` writes from the live one, as the runbook has the
    operator run them."""
    async with restored.connect() as connection:
        since = await connection.fetchval("SELECT max(recorded_at)::text FROM baton.journal_entries")
    query = DATA_REQUESTS_SQL.read_text(encoding="utf-8").replace(":'since'", "$1::text")
    async with live.connect() as connection:
        rows = await connection.fetch(query, since)
    return since, "".join(f"{row[0]}\n" for row in rows)


def data_requests(database: Any, listing: Path, since: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "baton_server.main", "data-requests", "reapply", "--since", since, str(listing)],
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
    source = database_factory("baton_data_requests_src")
    org = source.run(make_organization(source))
    people, requests = source.run(before_the_backup(source, org))
    backup_name = source.run(back_up(source))
    backup = type(source)(source.cluster, backup_name)
    try:
        source.run(after_the_backup(source, org, people, requests))
        folder = tmp_path_factory.mktemp("restore")
        since, text = source.run(request_list(source, backup))
        listing = folder / "data-requests.jsonl"
        listing.write_text(text, encoding="utf-8")
        lines = [json.loads(line) for line in text.splitlines()]
        first = data_requests(backup, listing, since)
        second = data_requests(backup, listing, since)
        (head,) = [line for line in lines if line["kind"] == "head"]
        later = dt.datetime.fromisoformat(head["recorded_at"]) + dt.timedelta(minutes=1)
        forged = {**lines[1], "id": str(uuid.uuid4()), "recorded_at": later.isoformat()}
        tampered = folder / "tampered.jsonl"
        tampered.write_text(f"{text}{json.dumps(forged)}\n", encoding="utf-8")
        yield Restored(backup, org, people, requests, lines, first, second, data_requests(backup, tampered, since))
    finally:
        asyncio.run(drop(source.cluster, backup_name))


def outcomes(completed: subprocess.CompletedProcess[str]) -> dict[str, str]:
    """The command's own lines (pyfly's log shares standard output in the test profile), by request."""
    found = re.findall(r"^([a-z -]+): (?:export|erasure) request (dsr_\w+) ", completed.stdout, re.M)
    return {request: outcome for outcome, request in found}


def test_the_list_starts_with_the_live_databases_newest_entry_and_holds_the_open_requests_only(
    restored: Restored,
) -> None:
    head, *lines = restored.listing
    requests = restored.requests

    assert set(head) == {"kind", "seq", "recorded_at"}
    assert (head["kind"], head["seq"] >= 1) == ("head", True)
    assert {line["kind"] for line in lines} == {"data_request"}
    assert {uuid.UUID(line["id"]) for line in lines} == {
        requests[name] for name in ("eve", "bob", "cy", "dee", "hal again", "gus", "pat", "ivy")
    }
    assert [line["approved"] for line in lines if uuid.UUID(line["id"]) == requests["cy"]] == [True]
    assert all(line["recorded_at"] <= head["recorded_at"] for line in lines)


def test_each_open_request_the_restore_lost_is_created_again_and_the_rest_need_nothing(restored: Restored) -> None:
    requests = {name: encode("dsr", request) for name, request in restored.requests.items()}

    assert restored.first.returncode == 0, restored.first.stdout[-3000:] + restored.first.stderr[-3000:]
    assert outcomes(restored.first) == {
        requests["eve"]: "present",
        requests["bob"]: "re-created",
        requests["cy"]: "re-created",
        requests["dee"]: "re-created",
        requests["hal again"]: "open already",
        requests["gus"]: "erased",
        requests["pat"]: "absent",
        requests["ivy"]: "absent",
    }


def test_the_restored_database_holds_them_with_their_first_deadline_never_approved(restored: Restored) -> None:
    backup, org, requests = restored.backup, restored.org, restored.requests
    asked_at = {
        uuid.UUID(line["id"]): dt.datetime.fromisoformat(line["recorded_at"])
        for line in restored.listing
        if line["kind"] == "data_request"
    }
    again = [requests["bob"], requests["cy"], requests["dee"]]

    async def state() -> dict[str, Any]:
        async with backup.connect() as connection:
            rows = await connection.fetch(
                "SELECT id, kind, member_id, state, approved_by_member_id, created_at, due_at FROM baton.data_requests "
                "WHERE org_id = $1 AND id = ANY($2::uuid[])",
                org.id,
                again,
            )
            entries = await connection.fetch(
                "SELECT e.subject_id, e.type, e.trust, e.payload ->> 'asked_at' AS asked_at, t.body "
                "FROM baton.journal_entries e LEFT JOIN baton.texts t "
                "ON t.org_id = e.org_id AND t.id = (e.text_refs -> 0 ->> 'text_id')::uuid "
                "WHERE e.org_id = $1 AND e.subject_type = 'data_request' AND e.subject_id = ANY($2::text[])",
                org.id,
                [str(request) for request in again],
            )
            told = await connection.fetch(
                "SELECT member_id, ref_id, summary FROM baton.inbox_items WHERE org_id = $1 "
                "AND ref_type = 'data_request'",
                org.id,
            )
        return {"rows": {row["id"]: dict(row) for row in rows}, "entries": entries, "told": told}

    found = backup.run(state())

    due = {"erasure": dt.timedelta(days=30), "export": dt.timedelta(hours=1)}
    for request in again:
        row = found["rows"][request]
        assert (row["state"], row["approved_by_member_id"]) == ("requested", None)
        assert (row["created_at"], row["due_at"]) == (asked_at[request], asked_at[request] + due[row["kind"]])
    assert sorted((uuid.UUID(e["subject_id"]), e["type"], e["trust"]) for e in found["entries"]) == sorted(
        (request, "data_request.created", "system") for request in again
    )
    for entry in found["entries"]:
        line = next(line for line in restored.listing if line.get("id") == entry["subject_id"])
        assert dt.datetime.fromisoformat(entry["asked_at"]) == asked_at[uuid.UUID(entry["subject_id"])]
        assert entry["body"] == (
            f"asked before the restore: journal entry {line['seq']} of the replaced database, recorded "
            f"{line['recorded_at']}"
        )
    told = {row["ref_id"]: (row["member_id"], row["summary"]) for row in found["told"]}
    assert set(told) == {encode("dsr", request) for request in again}
    assert {member for member, _ in told.values()} == {org.member_id}
    assert told[encode("dsr", requests["cy"])][1].endswith(
        "approved before the restore: approve it again for it to run."
    )
    assert not told[encode("dsr", requests["bob"])][1].endswith("approve it again for it to run.")


def test_a_second_run_finds_every_request_the_first_created_present(restored: Restored) -> None:
    first, second = outcomes(restored.first), outcomes(restored.second)

    assert restored.second.returncode == 0
    assert second == {request: "present" if done == "re-created" else done for request, done in first.items()}


def test_a_line_asked_after_the_lists_head_is_out_of_window_changes_nothing_and_exits_1(restored: Restored) -> None:
    forged = [request for request, done in outcomes(restored.tampered).items() if done == "out of window"]

    async def held(request_ids: list[uuid.UUID]) -> int:
        async with restored.backup.connect() as connection:
            return await connection.fetchval(
                "SELECT count(*) FROM baton.data_requests WHERE id = ANY($1::uuid[])", request_ids
            )

    assert restored.tampered.returncode == 1
    assert len(forged) == 1
    assert restored.backup.run(held([decode(forged[0], "dsr")])) == 0
