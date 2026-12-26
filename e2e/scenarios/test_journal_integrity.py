"""An entry altered behind the server's back breaks the chain at that entry (R9.3, R9.4).

Two verifiers must agree: the server's own (``verifyJournal``) and the suite's independent one, which recomputes every
hash of the export from contracts/events.md alone (``e2e/harness/journal.py``).
"""

from __future__ import annotations

from typing import Any

import pytest

from e2e.harness import journal as offline
from e2e.harness.postgres import BatonDatabase
from e2e.harness.world import Acme, Seat
from e2e.scenarios.steps import claim, release, start_session

ENTRIES = 1000
TAMPERED_SEQ = 500


def fill_chain(acme: Acme, seat: Seat, entries: int) -> str:
    """Grow the project's chain to at least ``entries`` with real claims and releases; returns the chain id."""
    session = start_session(seat)
    chain = project_chain(acme)
    number = 0
    while chain_length(acme, chain) < entries:
        held = claim(seat.api, acme.project(), [f"src/generated/{number}.py"], session=session)["claim"]
        release(seat.api, held["id"], held["fencing_token"])
        number += 1
    return chain


def project_chain(acme: Acme) -> str:
    auditor = acme.members["ida"].api
    chains = auditor.call("listChains", query={"project": acme.project().id}).expect(200).json()["items"]
    return str(next(chain["id"] for chain in chains if chain["kind"] == "project"))


def chain_length(acme: Acme, chain: str) -> int:
    answer = acme.members["ida"].api.call("verifyJournal", body={"chain": chain}).expect(200).json()
    return int(answer["last_seq"])


def export(acme: Acme, chain: str) -> list[dict[str, Any]]:
    answer = acme.members["ida"].api.call("exportJournal", query={"chain": chain}).expect(200)
    lines: list[dict[str, Any]] = answer.body
    return lines


@pytest.mark.criteria("AC-43")
def test_an_altered_entry_breaks_the_chain_at_that_entry(acme: Acme, ana: Seat, baton_database: BatonDatabase) -> None:
    chain = fill_chain(acme, ana, ENTRIES)
    auditor = acme.members["ida"].api
    before = export(acme, chain)
    assert auditor.call("verifyJournal", body={"chain": chain}).expect(200).json()["verified"] is True
    assert offline.verify(before).verified is True  # the two verifiers agree on the untouched chain

    # The first entry from TAMPERED_SEQ that has a payload to alter (a claim.withdrawn has none).
    target = next(
        line["entry"]
        for line in before[1:]
        if "entry" in line and line["entry"]["seq"] >= TAMPERED_SEQ and line["entry"]["payload"]
    )
    seq = int(target["seq"])
    key = "outcome" if "outcome" in target["payload"] else next(iter(target["payload"]))
    original = target["payload"][key]
    baton_database.alter_journal_payload(chain_id=target["chain"], seq=seq, key=key, value="tampered")
    try:
        server = auditor.call("verifyJournal", body={"chain": chain}).expect(200).json()
        independent = offline.verify(export(acme, chain))
        assert (server["verified"], server["failure"], server["at_seq"]) == (False, "altered", seq)
        assert (independent.verified, independent.failure, independent.at_seq) == (False, "altered", seq)
    finally:
        # The scenarios after this one share the organization: the entry gets its value back, so its chain verifies
        # and the state still agrees with the journal (the key is often the entry's ``after``, which jsonb puts
        # first, and ``baton verify state`` reads it).
        baton_database.alter_journal_payload(chain_id=target["chain"], seq=seq, key=key, value=original)
    assert auditor.call("verifyJournal", body={"chain": chain}).expect(200).json()["verified"] is True
