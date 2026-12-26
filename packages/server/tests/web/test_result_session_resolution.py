"""``recordResult`` refuses a commit's session resolution, candidates and author: only the post-commit hook sets them
(contracts/hooks.md "Git hooks", R13.4), so a reporter cannot frame other sessions as a commit's candidates, call its
commit named or name another member as its author. AB-97: the refused call records and journals nothing."""

import uuid

import pytest

from baton_protocol.ids import encode
from packages.server.tests.unit.ledger.test_ledger_services import SHA
from packages.server.tests.web.support import answer
from packages.server.tests.web.test_ledger import Web, record, web  # noqa: F401 - the ledger slice's fixture

CANDIDATES = [encode("ses", uuid.UUID(int=1)), encode("ses", uuid.UUID(int=2))]


def journal_of(slice_: Web) -> list[tuple[str, uuid.UUID]]:
    """Every journal entry the ledger slice holds, by type and id, in each chain's order."""
    return [(entry.type, entry.id) for chain in slice_.harness.memory.entries_by_chain.values() for entry in chain]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("session_resolution", "ambiguous"),
        ("session_candidates", CANDIDATES),
        ("author", encode("mbr", uuid.UUID(int=3))),
    ],
)
def test_a_reported_commit_naming_its_session_resolution_answers_422(
    web: Web,  # noqa: F811 - the ledger slice's fixture
    field: str,
    value: object,
) -> None:
    sent = {"repository": encode("src", web.harness.repository), "sha": SHA, field: value}
    journaled = journal_of(web)

    refused = record(web, caller="ana", details=sent)

    assert web.harness.results.rows == {}
    assert journal_of(web) == journaled
    problem = answer(refused, "recordResult", 422)
    assert problem["slug"] == "validation"
    assert [error["pointer"] for error in problem["errors"]] == [f"/details/{field}"]
