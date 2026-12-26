"""The generated part of a project's note (R21.4), computed from records of the contexts that own them."""

from __future__ import annotations

import uuid

from pyfly.container import service

from baton_server.journal.application.api import AsOf
from baton_server.knowledge.application.ports import TeamViewSources
from baton_server.portfolio.application.api import NoteFacts, unique_places
from baton_server.work.application.api import WorkApi

LATEST_COMMITS = 5
BRANCHES = 20


@service
class ProjectNoteFacts:
    """Satisfies the portfolio's ``NoteFactsSource``: item counts and branches from work, live sessions, claims and
    commits from execution and coordination."""

    def __init__(self, work: WorkApi, sources: TeamViewSources) -> None:
        self._work = work
        self._sources = sources

    async def note_facts(self, org_id: uuid.UUID, project_id: uuid.UUID, *, moment: AsOf | None = None) -> NoteFacts:
        """The note's generated part; as of ``moment`` (ADR 0036), from the records as they stood then."""
        counts = await self._work.item_counts(org_id, project_id, moment=moment)
        live_sessions, active_claims = await self._sources.live_counts(org_id, project_id, moment=moment)
        branches = tuple(sorted(await self._work.open_branches(org_id, project_id, moment=moment))[:BRANCHES])
        commits = tuple(await self._sources.latest_commits(org_id, project_id, LATEST_COMMITS, moment=moment))
        places = unique_places(await self._sources.live_places(org_id, project_id, moment=moment))
        return NoteFacts(counts.open, counts.now, live_sessions, active_claims, branches, commits, places)
