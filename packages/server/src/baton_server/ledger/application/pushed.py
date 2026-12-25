"""The commits a push names that baton has not recorded (contracts/hooks.md "Pushed commits").

A ``push.intent`` batch queues them and answers without waiting: ``queue`` checks once that the pusher may record a
commit result in the project, then one statement skips each commit with a live commit result or already queued and
queues the others. ``record_queued`` records an organization's queued commits in a unit of their own, as unattributed
commit results (no session, ``session_resolution: none``, no author), each once by the commit kind's natural key
(``commit:{repository}:{sha}``), and deletes their rows in the same unit: a unit that stops leaves its rows queued,
and a commit recorded meanwhile is skipped. ``PushedCommitRecorder`` (``ledger.application.jobs``) runs it.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from collections.abc import Sequence

from pyfly.container import service

from baton_server.ledger.application.access import LedgerAccess, require_scope
from baton_server.ledger.application.ports import PushedCommit, PushedCommitQueue, QueuedCommit, QueuedPush
from baton_server.ledger.application.results import ResultService
from baton_server.ledger.domain.results import Result, ResultDetails, ResultKind, ResultLinks
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.events import EntryDraft
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.principal import Principal, Scope

UNATTRIBUTED = "none"
"""The session resolution of a pushed commit: no session made it as far as baton knows."""


def pushed_details(source_id: uuid.UUID, sha: str, branch: str) -> ResultDetails:
    """What the push knows of a commit: its sha and branch; no parents, no paths, no author."""
    return ResultDetails(
        repository=source_id,
        sha=sha,
        branch=branch or None,
        parents=(),
        paths_changed=0,
        author=None,
        session_resolution=UNATTRIBUTED,
    )


@service
class PushedCommits:
    def __init__(
        self, results: ResultService, queue: PushedCommitQueue, access: LedgerAccess, clock: DatabaseClock
    ) -> None:
        self._results = results
        self._queue = queue
        self._access = access
        self._clock = clock

    async def queue(
        self,
        principal: Principal,
        *,
        project_id: uuid.UUID,
        source_id: uuid.UUID,
        branch: str,
        shas: Sequence[str],
    ) -> int:
        """Queue the commits of ``shas`` with no live commit result, recorded later as the caller's: the caller may
        record ledger facts in the project (``ledger`` scope, contributor), and the commit kind's version takes the
        details, as ``record_result`` checks them. Answers how many were queued."""
        commits = list(dict.fromkeys(shas))
        if not commits:
            return 0
        require_scope(principal, Scope.LEDGER)
        links, _ = await self._results.links_of(
            principal, project_id=project_id, item=None, activity_id=None, step_id=None
        )
        await self._access.require_contributor(principal, links.project_id, "project")
        org_id = principal.org_id
        definition = await self._results.definition(
            org_id, ResultKind.COMMIT.value, None, pushed_details(source_id, commits[0], branch)
        )
        named = [
            PushedCommit(
                sha,
                pushed_details(source_id, sha, branch).natural_key(ResultKind.COMMIT, definition, uuid7()),
            )
            for sha in commits
        ]
        # The pusher's member, agent and device, never its session or lane: a cloud session's git hooks send its
        # session token, and a commit the push brings is no session's work.
        pusher = dataclasses.replace(principal.attribution(), session_id=None, lane_id=None)
        return await self._queue.queue(QueuedPush(org_id, source_id, project_id, branch, pusher, named))

    async def organizations(self) -> list[uuid.UUID]:
        return await self._queue.organizations()

    async def record_queued(self, org_id: uuid.UUID, limit: int) -> int:
        """One unit of the organization's queued commits, at most ``limit``: each recorded as a commit result unless
        its natural key has a live one, then its row deleted. Answers how many queued commits the unit took."""
        taken = await self._queue.take(org_id, limit)
        if not taken:
            return 0
        now = await self._clock.now()
        groups: dict[tuple[uuid.UUID, uuid.UUID, str, Attribution], list[QueuedCommit]] = {}
        for commit in taken:
            groups.setdefault((commit.project_id, commit.source_id, commit.branch, commit.pushed_by), []).append(commit)
        for commits in groups.values():
            await self._record(org_id, commits, now)
        await self._queue.remove(org_id, taken)
        return len(taken)

    async def _record(self, org_id: uuid.UUID, commits: Sequence[QueuedCommit], now: dt.datetime) -> None:
        first = commits[0]
        definition = await self._results.definition(
            org_id, ResultKind.COMMIT.value, None, pushed_details(first.source_id, first.sha, first.branch)
        )
        made: list[tuple[Result, list[EntryDraft]]] = [
            Result.record(
                id=uuid7(),
                org_id=org_id,
                kind=ResultKind.COMMIT,
                definition=definition,
                details=pushed_details(commit.source_id, commit.sha, commit.branch),
                producer=commit.pushed_by,
                links=ResultLinks(project_id=commit.project_id),
                now=now,
            )
            for commit in commits
        ]
        await self._results.record_many(org_id, first.project_id, first.pushed_by, made)
