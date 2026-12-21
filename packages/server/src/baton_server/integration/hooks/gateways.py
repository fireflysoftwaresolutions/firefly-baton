"""The hook endpoints' ports over the ledger and identity (``integration.hooks.ports``)."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence

from pyfly.container import Provider, component

from baton_server.execution.application.api import Session
from baton_server.identity.application.api import IdentityApi
from baton_server.integration.hooks.ports import CommitAuthors, HookLedger
from baton_server.ledger.application.api import LedgerApi, ResultDetails, WorkContext
from baton_server.ledger.application.commands import RecordResult
from baton_server.shared.kernel.principal import Principal


@component
class LedgerRecords(HookLedger):
    """Lazy: the ledger reads execution through its bindings, so resolving it at construction is a cycle."""

    def __init__(self, ledger: Provider[LedgerApi]) -> None:
        self._ledger = ledger

    async def record_activity(self, session: Session, *, item_id: uuid.UUID | None, at: dt.datetime) -> None:
        await self._ledger.get().record_activity(
            session.org_id,
            session_id=session.id,
            agent_id=session.agent_id,
            member_id=session.member_id,
            context=WorkContext(project_id=session.project_id, item_id=item_id),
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
    ) -> None:
        details = ResultDetails(
            repository=source_id,
            sha=sha,
            branch=branch or None,
            parents=tuple(parents),
            paths_changed=paths_changed,
            author=author_member_id,
        )
        await self._ledger.get().record_result(
            RecordResult(
                principal,
                kind="commit",
                details=details,
                project_id=project_id,
                session_id=session.id if session is not None else None,
            )
        )


@component
class IdentityCommitAuthors(CommitAuthors):
    def __init__(self, identity: Provider[IdentityApi]) -> None:
        self._identity = identity

    async def member_of(self, org_id: uuid.UUID, author_email_sha256: str) -> uuid.UUID | None:
        return await self._identity.get().member_of_email_sha256(org_id, author_email_sha256)
