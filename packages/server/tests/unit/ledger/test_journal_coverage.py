"""The journal coverage metric through the ledger's API (R13.7, R34.5, ADR 0057): commits count only in the projects
their reader may see, so a report never counts another team's work."""

from __future__ import annotations

import datetime as dt

from baton_server.shared.kernel.attribution import TrustLevel
from packages.server.tests.unit.ledger.test_ledger_services import (
    ANA,
    LEA,
    OTHER_SHA,
    OUTSIDER,
    Harness,
    harness,
    principal,
)

__all__ = ["harness"]  # the ledger's services on memory ports

SINCE = dt.datetime(2026, 1, 1, tzinfo=dt.UTC)


async def test_coverage_counts_the_commits_of_projects_the_reader_may_see_and_those_with_a_session(
    harness: Harness,
) -> None:
    """A commit of Ana's session and one her device recorded with no session: a member of the project counts both,
    one with a session; someone of another team, who cannot see the project, counts none."""
    await harness.commit()
    await harness.commit(OTHER_SHA, by=principal(ANA, trust=TrustLevel.GIT_HOOK))
    member = await harness.api.commit_coverage(principal(LEA), SINCE, [harness.project])
    outsider = await harness.api.commit_coverage(principal(OUTSIDER), SINCE, [harness.project])
    assert (member, outsider) == ((2, 1), (0, 0))
