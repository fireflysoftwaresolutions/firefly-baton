"""The journal is the record the state must agree with, and every replica reads it alike.

Two replicas list one project's journal at one position and answer the same entries in the same order; and
``baton verify state`` agrees with the journal until a claim's holder is changed behind baton's back, when it names
that claim and the position of its last entry.
"""

from __future__ import annotations

import datetime as dt
import itertools
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from baton_protocol.ids import decode
from e2e.harness import processes
from e2e.harness.api import Answer, Api
from e2e.harness.errors import FeatureMissingError
from e2e.harness.postgres import BatonDatabase
from e2e.harness.server import BatonServer, ServerSettings
from e2e.harness.world import Acme, Seat, revoke, seat
from e2e.scenarios.steps import claim, start_session

PAGE = 50


@pytest.fixture
def second_replica(baton_settings: ServerSettings, artifacts: Path) -> Iterator[BatonServer]:
    """Another server process on the same database: a replica of the same deployment."""
    settings = replace(baton_settings, port=processes.free_port())
    with BatonServer(settings, log=artifacts / "replica-journal-reads.log") as replica:
        yield replica


def position_of(answer: Answer) -> str:
    """The journal position a read reflects (``Baton-Journal-Position``); a journal read that answers none, or
    refuses ``as_of``, means past-moment reads of the journal are not built yet."""
    if answer.status == 422 and "as_of" in str(answer.json()):
        raise FeatureMissingError(f"the journal refuses as_of: {answer.json()}")
    answer.expect(200)
    position = answer.headers.get("baton-journal-position")
    if position is None:
        raise FeatureMissingError("a journal read answers no Baton-Journal-Position")
    return str(position)


def pages(api: Api, project: str, position: str) -> list[dict[str, Any]]:
    """Every entry of the project as of one journal position, page by page."""
    entries: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        query = {"project": project, "as_of": position, "limit": PAGE, "cursor": cursor}
        answer = api.call("listJournalEntries", query=query)
        assert position_of(answer) == position, "a page answered another position"
        page = answer.json()
        entries.extend(page["items"])
        cursor = page["next_cursor"]
        if cursor is None:
            return entries


def second_of(entry: dict[str, Any]) -> dt.datetime:
    return dt.datetime.fromisoformat(str(entry["recorded_at"])).replace(microsecond=0)


def spanning_pages(api: Api, project: str) -> None:
    """Enough entries in the project for its journal to span pages, written back to back so several share a second,
    whatever the scenarios before this one wrote."""
    listed = api.call("listJournalEntries", query={"project": project, "limit": PAGE + 1}).expect(200)
    held = len(listed.json()["items"])
    for number in range(PAGE + 1 - held):
        body = {"project": project, "type": "task", "title": f"Check retail churn source {number + 1}"}
        api.call("createItem", body=body).expect(201)


@pytest.mark.criteria("AC-228")
def test_two_replicas_answer_one_journal_list_alike(acme: Acme, lea: Seat, second_replica: BatonServer) -> None:
    project = acme.project().id
    first = Api(acme.server_url, token=lea.device.login.token)
    other = Api(second_replica.url, token=lea.device.login.token)
    spanning_pages(first, project)
    at = position_of(first.call("listJournalEntries", query={"project": project, "limit": 1}))

    from_first, from_other = pages(first, project, at), pages(other, project, at)

    assert len(from_first) > PAGE, "the list must span pages for the comparison to mean anything"
    assert [entry["id"] for entry in from_first] == [entry["id"] for entry in from_other]
    seconds = [second_of(entry) for entry in from_first]
    assert len(seconds) > len(set(seconds)), "the world must hold entries recorded in the same second"
    newest_first = second_of(from_first[0]) >= second_of(from_first[-1])
    ties = [
        (earlier["id"], later["id"])
        for earlier, later in itertools.pairwise(from_first)
        if earlier["recorded_at"] == later["recorded_at"]
    ]
    assert all((a > b) if newest_first else (a < b) for a, b in ties), f"ties not ordered by id: {ties}"


def verify_state(auditor: Seat, *arguments: str) -> processes.Completed:
    return auditor.device.machine.baton("verify", "state", *arguments, cwd=auditor.checkout.root)


@pytest.mark.criteria("AC-231")
def test_the_state_agrees_with_the_journal_and_a_changed_holder_is_found(
    acme: Acme, ana: Seat, baton_database: BatonDatabase, tmp_path: Path
) -> None:
    held = claim(ana.api, acme.project(), ["docs/eu-pricing/sources.md"], session=start_session(ana))["claim"]
    claim_uuid = decode(held["id"], "clm")
    auditor = seat(acme, tmp_path, "ida", "ida-mbp", "macos")
    try:
        agreed = verify_state(auditor)
        assert agreed.returncode == 0, agreed.stdout_text + agreed.stderr_text

        original = baton_database.fetchval("SELECT holder_member_id FROM baton.claims WHERE id = $1", claim_uuid)
        someone_else = decode(acme.members["ben"].id, "mbr")
        baton_database.change_by_hand(
            "UPDATE baton.claims SET holder_member_id = $1 WHERE id = $2", someone_else, claim_uuid
        )
        try:
            # The same verification runs at most once a minute (429 otherwise); the claims alone are another one.
            drifted = verify_state(auditor, "--families", "claims")
        finally:
            baton_database.change_by_hand(
                "UPDATE baton.claims SET holder_member_id = $1 WHERE id = $2", original, claim_uuid
            )
        last_position = baton_database.fetchval(
            "SELECT max(t.position) FROM baton.journal_entries e"
            " JOIN baton.journal_transactions t ON t.org_id = e.org_id AND t.txn_id = e.txn_id"
            " WHERE e.subject_id IN ($1, $2)",
            held["id"],
            str(claim_uuid),
        )
    finally:
        revoke(auditor)

    said = drifted.stdout_text + drifted.stderr_text
    assert drifted.returncode != 0, said
    assert held["id"] in said or str(claim_uuid) in said, said
    assert last_position is not None
    assert f"journal position {last_position})" in said, said
