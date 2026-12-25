"""What the hook endpoints record outside execution and coordination: the session's active intervals and the
commits the git hooks saw (the ledger), and the member a commit's author email names (identity). The adapters in
``integration.hooks.gateways`` implement them over those contexts' published interfaces."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from typing import Protocol

from baton_server.execution.application.api import Session
from baton_server.shared.kernel.events import PathMention
from baton_server.shared.kernel.principal import Principal


class HookLedger(Protocol):
    async def record_activity(
        self,
        session: Session,
        *,
        at: dt.datetime,
        item_id: uuid.UUID | None = None,
        activity_id: uuid.UUID | None = None,
        step_id: uuid.UUID | None = None,
    ) -> None:
        """Every session event extends the session's active interval or starts the next one (R36.1), in the session's
        project and the work it ran at ``at``, the event's server time: the activity, its item and its run step, none
        when it ran none; a change of any of them starts the next interval."""
        ...

    async def record_commit(
        self,
        principal: Principal,
        *,
        session: Session | None,
        project_id: uuid.UUID,
        source_id: uuid.UUID,
        branch: str,
        sha: str,
        parents: Sequence[str],
        paths_changed: int,
        author_member_id: uuid.UUID | None,
        session_resolution: str,
        session_candidates: Sequence[uuid.UUID] = (),
        committed: Sequence[PathMention] = (),
        activity_id: uuid.UUID | None = None,
        step_id: uuid.UUID | None = None,
    ) -> None:
        """``post-commit``: the commit as a result of the session that made it (``result.recorded``).
        ``session_resolution``: how that session was found (named, only_live, ambiguous, none), and for an
        ambiguous commit ``session_candidates``, the sessions that could have made it; both go in its details.
        ``committed``: the commit's files, as ``committed`` paths of its ``result.recorded`` entry.
        ``activity_id`` and ``step_id``: the session's activity when the commit was made and its run step, the
        work the result belongs to (R33.2), through which the ledger finds its work item."""
        ...

    async def queue_pushed_commits(
        self, principal: Principal, *, project_id: uuid.UUID, source_id: uuid.UUID, branch: str, shas: Sequence[str]
    ) -> None:
        """``pre-push``: the commits ``push.intent`` names that baton has not recorded, queued and recorded shortly
        after the batch answers as unattributed commit results (hooks.md "Pushed commits"); one queued once."""
        ...


class CommitAuthors(Protocol):
    async def member_of(self, org_id: uuid.UUID, author_email_sha256: str) -> uuid.UUID | None:
        """The member whose verified email has this SHA-256; the hash is never stored (G-3, TM-20)."""
        ...


class HolderInbox(Protocol):
    async def tell(
        self,
        org_id: uuid.UUID,
        member_id: uuid.UUID,
        *,
        claim_id: uuid.UUID,
        project_id: uuid.UUID | None,
        summary: str,
    ) -> None:
        """An inbox notice for a claim's holder, about that claim; ``summary`` is baton's words with sanitized slots."""
        ...
