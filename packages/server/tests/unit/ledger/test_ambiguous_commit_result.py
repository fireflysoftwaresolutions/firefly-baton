"""AC-46 (in part: the recorded result): the post-commit hook's gateway records an ambiguous commit through the real
ledger, validated against the built-in ``commit@1`` document: no session, so it stays unattributed, and its details
name the resolution and the candidate sessions, stored as ids and journaled with the result (R13.4, R13.7)."""

import uuid
from typing import Any, cast

from baton_protocol.ids import encode
from baton_server.integration.hooks.gateways import LedgerRecords
from baton_server.ledger.application.commands import RecordResult
from baton_server.ledger.application.results import ResultService
from baton_server.ledger.domain.results import ResultDetails
from baton_server.shared.kernel.attribution import TrustLevel
from packages.server.tests.unit.ledger.test_ledger_services import ANA, ANAS_SESSION, SHA, Harness, principal

FIRST, SECOND = uuid.UUID(int=0xA1), uuid.UUID(int=0xA2)


class Ledger:
    """The ``Provider[LedgerApi]`` the gateway reads: the harness's result service."""

    def __init__(self, service: ResultService) -> None:
        self._service = service

    def get(self) -> ResultService:
        return self._service


async def ambiguous_commit(harness: Harness, *candidates: uuid.UUID) -> None:
    """The post-commit hook's gateway records the commit ``SHA`` with no session and ``candidates``."""
    records = LedgerRecords(cast("Any", Ledger(harness.service)))
    await records.record_commit(
        principal(ANA, trust=TrustLevel.GIT_HOOK),
        session=None,
        project_id=harness.project,
        source_id=harness.repository,
        branch="main",
        sha=SHA,
        parents=[],
        paths_changed=1,
        author_member_id=None,
        session_resolution="ambiguous",
        session_candidates=list(candidates),
    )


async def test_an_ambiguous_commit_is_recorded_unattributed_with_its_candidates() -> None:
    harness = Harness()
    await harness.setup()

    await ambiguous_commit(harness, FIRST, SECOND)

    (result,) = harness.results.rows.values()
    assert result.unattributed
    assert result.details.to_wire()["session_resolution"] == "ambiguous"
    assert result.details.to_wire()["session_candidates"] == [encode("ses", FIRST), encode("ses", SECOND)]
    (recorded,) = harness.entries("result.recorded")
    assert recorded.payload["details"]["session_candidates"] == [str(FIRST), str(SECOND)]


async def test_a_candidate_recording_the_same_commit_later_gets_the_ambiguous_result_unchanged() -> None:
    """AB-98: one of the candidate sessions reports the commit through ``recordResult`` afterwards; it answers the
    first result, still unattributed with no session and both candidates, and nothing more is stored or journaled, so
    a candidate cannot claim the commit by reporting it."""
    harness = Harness()
    await harness.setup()
    await ambiguous_commit(harness, ANAS_SESSION, SECOND)
    (first,) = harness.results.rows.values()

    again = await harness.service.record_result(
        RecordResult(
            principal(ANA, session=ANAS_SESSION),
            "commit",
            ResultDetails(repository=harness.repository, sha=SHA),
            project_id=harness.project,
        )
    )

    assert again.result.id == first.id
    assert again.result.unattributed
    assert again.result.session_id is None
    assert again.result.details.to_wire()["session_resolution"] == "ambiguous"
    assert again.result.details.to_wire()["session_candidates"] == [encode("ses", ANAS_SESSION), encode("ses", SECOND)]
    assert list(harness.results.rows) == [first.id]
    assert len(harness.entries("result.recorded")) == 1
