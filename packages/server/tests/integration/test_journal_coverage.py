"""The journal coverage metric on PostgreSQL 17 with row-level security (R13.7, R34.5, ADR 0057): of the live commit
results recorded since a time in the projects named, how many there are and how many a session produced. A commit made
without a session is unattributed and counts among the commits only.

The work is a pricing study whose analysis lives in a repository; the rows are written through the results repository.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
from typing import Any

from baton_server.ledger.domain.results import ResultState
from packages.server.tests.integration.test_coordination_reads import as_of, last_position
from packages.server.tests.integration.test_ledger_repositories import (
    T0,
    a_file,
    add_all,
    commit,
    ledger,
    producer_of,
    registered_kinds,
    results,
    run,
    session_in,
    sha_of,
)

__all__ = ["ledger", "registered_kinds"]  # the ledger repositories and the kinds the results follow


async def test_coverage_counts_the_live_commits_of_the_window_and_those_a_session_made(
    baton: Any, ledger: Any, organization: Any
) -> None:
    """AC-124 (in part: a commit recorded with no session counts in the metric; no hook records a commit made in a
    clone without baton hooks, which another member's pre-push only checks): in the window, a commit of the study's
    session and two commits recorded with no session count 3 commits, 1 with a session. A commit before the window, a
    superseded one, one with no project and a file are none of them; as of a moment before the last commit, it is not
    counted yet."""
    session_id = await session_in(baton, organization)
    made = producer_of(organization, session_id)
    since = T0 + dt.timedelta(minutes=2)
    await add_all(
        organization,
        commit(organization, 1, producer=made),
        commit(organization, 3, producer=made),
        commit(organization, 4),
        dataclasses.replace(commit(organization, 5, producer=made), state=ResultState.SUPERSEDED),
        commit(organization, 6, project_id=None),
        a_file(organization, 7, "analysis/prices.sql", sha_of(70)),
    )
    before = await last_position(baton, organization)
    await add_all(organization, commit(organization, 8))

    projects = [organization.project_id]
    now = await run(organization, lambda: results.commit_coverage(organization.id, projects, since))
    then = await as_of(
        organization, before, lambda moment: results.commit_coverage(organization.id, projects, since, moment=moment)
    )
    nowhere = await run(organization, lambda: results.commit_coverage(organization.id, [], since))
    assert (now, then, nowhere) == ((3, 1), (2, 1), (0, 0))
