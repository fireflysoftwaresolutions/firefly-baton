"""The hook endpoints' ports over the ledger, identity and the inbox (``integration.hooks.ports``)."""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from collections.abc import Sequence

from pyfly.container import Provider, component

from baton_protocol.ids import encode
from baton_server.execution.application.api import Session
from baton_server.identity.application.api import IdentityApi
from baton_server.inbox.application.api import InboxApi, InboxKind
from baton_server.integration.hooks.ports import CommitAuthors, HolderInbox, HookLedger
from baton_server.ledger.application.api import LedgerApi, ResultDetails, WorkContext
from baton_server.ledger.application.commands import RecordResult
from baton_server.shared.kernel.events import PathMention
from baton_server.shared.kernel.principal import Principal


@component
class LedgerRecords(HookLedger):
    """Lazy: the ledger reads execution through its bindings, so resolving it at construction is a cycle."""

    def __init__(self, ledger: Provider[LedgerApi]) -> None:
        self._ledger = ledger

    async def record_activity(
        self,
        session: Session,
        *,
        at: dt.datetime,
        item_id: uuid.UUID | None = None,
        activity_id: uuid.UUID | None = None,
        step_id: uuid.UUID | None = None,
    ) -> None:
        await self._ledger.get().record_activity(
            session.org_id,
            session_id=session.id,
            agent_id=session.agent_id,
            member_id=session.member_id,
            context=WorkContext(session.project_id, item_id, activity_id, step_id),
            at=at,
        )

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
        details = ResultDetails(
            repository=source_id,
            sha=sha,
            branch=branch or None,
            parents=tuple(parents),
            paths_changed=paths_changed,
            author=author_member_id,
            session_resolution=session_resolution,
            session_candidates=tuple(session_candidates),
        )
        # A commit of no session is no session's work, whatever token sent it: ``record_result`` reads no session
        # as the caller's own, so a session token's session would stand in for the one the hook did not find.
        recorder = principal if session is not None else dataclasses.replace(principal, session_id=None, lane_id=None)
        await self._ledger.get().record_result(
            RecordResult(
                recorder,
                kind="commit",
                details=details,
                project_id=project_id,
                activity_id=activity_id,
                step_id=step_id,
                session_id=session.id if session is not None else None,
                paths=tuple(committed),
            )
        )

    async def queue_pushed_commits(
        self, principal: Principal, *, project_id: uuid.UUID, source_id: uuid.UUID, branch: str, shas: Sequence[str]
    ) -> None:
        await self._ledger.get().queue_pushed_commits(
            principal, project_id=project_id, source_id=source_id, branch=branch, shas=shas
        )


@component
class IdentityCommitAuthors(CommitAuthors):
    def __init__(self, identity: Provider[IdentityApi]) -> None:
        self._identity = identity

    async def member_of(self, org_id: uuid.UUID, author_email_sha256: str) -> uuid.UUID | None:
        return await self._identity.get().member_of_email_sha256(org_id, author_email_sha256)


@component
class InboxHolderNotices(HolderInbox):
    """Lazy, like the ledger: the inbox is resolved at the first notice, never at construction."""

    def __init__(self, inbox: Provider[InboxApi]) -> None:
        self._inbox = inbox

    async def tell(
        self,
        org_id: uuid.UUID,
        member_id: uuid.UUID,
        *,
        claim_id: uuid.UUID,
        project_id: uuid.UUID | None,
        summary: str,
    ) -> None:
        await self._inbox.get().notify(
            org_id,
            member_ids=[member_id],
            kind=InboxKind.NOTICE.value,
            ref_type="claim",
            ref_id=encode("clm", claim_id),
            summary=summary,
            project_id=project_id,
        )
