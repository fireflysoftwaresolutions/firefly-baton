"""The knowledge context's ports bound to the contexts that answer them: identity answers ``Directory`` as it is,
execution the caller's session (``Sessions``), and the briefing's lists (``BriefingSources``) and the team views'
sessions, claims, results and handoffs (``TeamViewSources``) come from the contexts that own them; the others are
looked up when first used, because they recall lessons and read notes."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Mapping, Sequence
from typing import Any, Final

from pyfly.container import Provider, bean, component, configuration

from baton_server.coordination.application.api import CoordinationApi
from baton_server.execution.application.api import ExecutionApi
from baton_server.handoffs.application.api import HandoffsApi
from baton_server.identity.application.api import IdentityApi
from baton_server.knowledge.application.ports import (
    BriefingSources,
    Contribution,
    Directory,
    Listing,
    SessionFacts,
    Sessions,
    TeamViewSources,
)
from baton_server.ledger.application.api import LedgerApi
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.shared.kernel.principal import Principal

COUNTED: Final = 50
"""Handoffs are read up to this many to count them; a briefing shows only the first few."""


@configuration
class KnowledgeBindings:
    @bean
    def knowledge_directory(self, identity: IdentityApi) -> Directory:
        return identity


@component
class ExecutionSessionFacts(Sessions):
    def __init__(self, execution: Provider[ExecutionApi]) -> None:
        self._execution = execution

    async def session_facts(self, principal: Principal, session_id: uuid.UUID) -> SessionFacts:
        facts = await self._execution.get().session_facts(principal, session_id)
        return SessionFacts(facts.id, facts.member_id, facts.project_id, facts.branch, facts.live)


@component
class ContextBriefingSources(BriefingSources):
    """The briefing's lists from the contexts that own them (R29.4, R29.5, R35.8)."""

    def __init__(
        self,
        handoffs: Provider[HandoffsApi],
        execution: Provider[ExecutionApi],
        coordination: Provider[CoordinationApi],
        portfolio: Provider[PortfolioApi],
    ) -> None:
        self._handoffs = handoffs
        self._execution = execution
        self._coordination = coordination
        self._portfolio = portfolio

    async def pending_handoffs(self, principal: Principal, project_id: uuid.UUID | None, limit: int) -> Listing:
        found, more = await self._handoffs.get().pending(principal, project_id, limit=max(limit, COUNTED))
        return Listing(found[:limit], len(found) + (1 if more else 0))

    async def accepted_handoffs(self, principal: Principal, project_id: uuid.UUID | None, limit: int) -> Listing:
        if project_id is None:
            return Listing([], 0)
        found = await self._handoffs.get().accepted(principal, project_id, limit=max(limit, COUNTED))
        return Listing(found[:limit], len(found))

    async def live_sessions(
        self, principal: Principal, project_id: uuid.UUID, exclude_session_id: uuid.UUID, limit: int
    ) -> Listing:
        found, total = await self._execution.get().live_sessions(principal, project_id, exclude_session_id, limit)
        return Listing(found, total)

    async def claims_by_others(self, principal: Principal, session_id: uuid.UUID, limit: int) -> Listing:
        facts = await self._execution.get().session_facts(principal, session_id)
        if facts.project_id is None:
            return Listing([], 0)
        source_id = await self._portfolio.get().single_source(principal.org_id, facts.project_id)
        if source_id is None:
            return Listing([], 0)
        found, total = await self._coordination.get().claims_by_others(
            principal, source_id=source_id, branch=facts.branch, limit=limit
        )
        return Listing(found, total)

    async def recent_decisions(
        self, principal: Principal, project_id: uuid.UUID, since: dt.datetime, limit: int
    ) -> Listing:
        found, total = await self._execution.get().recent_decisions(principal, project_id, since, limit)
        return Listing(found, total)


@component
class ContextTeamViewSources(TeamViewSources):
    """The team views' sources (R31) from the contexts that own them: live sessions and session lines from execution,
    their claims from coordination, results from the ledger and handoffs from the handoffs context."""

    def __init__(
        self,
        execution: Provider[ExecutionApi],
        coordination: Provider[CoordinationApi],
        ledger: Provider[LedgerApi],
        handoffs: Provider[HandoffsApi],
    ) -> None:
        self._execution = execution
        self._coordination = coordination
        self._ledger = ledger
        self._handoffs = handoffs

    async def who(
        self, principal: Principal, project_ids: Collection[uuid.UUID], member_ids: Collection[uuid.UUID] | None
    ) -> Sequence[Mapping[str, Any]]:
        rows = await self._execution.get().live_session_rows(principal, project_ids, member_ids)
        claims = await self._coordination.get().claims_of_sessions(principal, [session for _, _, session in rows])
        return [{"session": body, "step": step, "claims": claims.get(session, [])} for body, step, session in rows]

    async def session_lines(
        self, principal: Principal, since: dt.datetime, project_ids: Collection[uuid.UUID], member_id: uuid.UUID | None
    ) -> Sequence[Mapping[str, Any]]:
        return await self._execution.get().session_lines(principal, since, project_ids, member_id)

    async def results_since(
        self, principal: Principal, since: dt.datetime, project_ids: Collection[uuid.UUID], member_id: uuid.UUID | None
    ) -> Sequence[Contribution]:
        found = await self._ledger.get().results_since(principal, since, project_ids, member_id)
        return [Contribution(result.id, result.member_id, result.project_id) for result in found]

    async def handoffs_since(
        self, principal: Principal, since: dt.datetime, project_ids: Collection[uuid.UUID], member_id: uuid.UUID | None
    ) -> Sequence[Contribution]:
        """Each handoff counts for the member the standup is about, else for its sender (R31.2)."""
        found = await self._handoffs.get().since(principal, since, project_ids, member_id)
        return [
            Contribution(handoff.id, member_id or handoff.sender.member_id, handoff.project_id) for handoff in found
        ]

    async def latest_status(
        self, principal: Principal, project_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, Mapping[str, Any]]:
        return await self._execution.get().latest_status(principal, project_ids)

    async def last_session_line(
        self, principal: Principal, project_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, Mapping[str, Any]]:
        return await self._execution.get().last_session_line(principal, project_ids)

    async def live_places(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Sequence[Mapping[str, Any]]:
        return await self._execution.get().live_places(org_id, project_id)

    async def live_counts(self, org_id: uuid.UUID, project_id: uuid.UUID) -> tuple[int, int]:
        sessions = await self._execution.get().live_session_count(org_id, project_id)
        claims = await self._coordination.get().active_claim_count(org_id, project_id)
        return sessions, claims

    async def latest_commits(self, org_id: uuid.UUID, project_id: uuid.UUID, limit: int) -> Sequence[str]:
        return await self._ledger.get().latest_commits(org_id, project_id, limit)
