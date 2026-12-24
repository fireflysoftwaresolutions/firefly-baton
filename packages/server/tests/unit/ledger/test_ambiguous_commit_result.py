"""AC-46 (in part: the recorded result): the post-commit hook's gateway records an ambiguous commit through the real
ledger, validated against the built-in ``commit@1`` document: no session, so it stays unattributed, and its details
name the resolution and the candidate sessions, stored as ids and journaled with the result (R13.4, R13.7)."""

import uuid
from typing import Any, cast

from baton_protocol.ids import encode
from baton_server.integration.hooks.gateways import LedgerRecords
from baton_server.ledger.application.results import ResultService
from baton_server.shared.kernel.attribution import TrustLevel
from packages.server.tests.unit.ledger.test_ledger_services import ANA, SHA, Harness, principal

FIRST, SECOND = uuid.UUID(int=0xA1), uuid.UUID(int=0xA2)


class Ledger:
    """The ``Provider[LedgerApi]`` the gateway reads: the harness's result service."""

    def __init__(self, service: ResultService) -> None:
        self._service = service

    def get(self) -> ResultService:
        return self._service


async def test_an_ambiguous_commit_is_recorded_unattributed_with_its_candidates() -> None:
    harness = Harness()
    await harness.setup()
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
        session_candidates=[FIRST, SECOND],
    )

    (result,) = harness.results.rows.values()
    assert result.unattributed
    assert result.details.to_wire()["session_resolution"] == "ambiguous"
    assert result.details.to_wire()["session_candidates"] == [encode("ses", FIRST), encode("ses", SECOND)]
    (recorded,) = harness.entries("result.recorded")
    assert recorded.payload["details"]["session_candidates"] == [str(FIRST), str(SECOND)]
