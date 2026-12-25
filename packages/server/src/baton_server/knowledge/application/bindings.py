"""The knowledge context's ports bound to the contexts that answer them: identity answers ``Directory`` and
``Directory`` as it is (the lessons ask reads its people's roles by name, ``OrganizationPeople`` in persistence),
execution the caller's session (``Sessions``), the inbox the lessons ask
(``AskInbox``), and the briefing's lists (``BriefingSources``) and the team views' sessions, claims, results and
handoffs (``TeamViewSources``) come from the contexts that own them; the others are looked up when first used,
because they recall lessons and read notes."""

from __future__ import annotations

import datetime as dt
import json
import uuid
from collections.abc import Callable, Collection, Mapping, Sequence
from typing import Any, Final

from pyfly.container import Provider, bean, component, configuration

from baton_protocol.ids import decode
from baton_server.coordination.application.api import CoordinationApi
from baton_server.execution.application.api import ExecutionApi
from baton_server.handoffs.application.api import HandoffsApi
from baton_server.identity.application.api import IdentityApi
from baton_server.inbox.application.api import InboxApi
from baton_server.journal.application.api import AsOf
from baton_server.knowledge.application.ports import (
    AskInbox,
    BriefingSources,
    ClaimsHere,
    Contribution,
    Directory,
    JournalCoverage,
    Listing,
    OpenStep,
    PersonNow,
    SessionFacts,
    Sessions,
    StepsToResume,
    StepToResume,
    TeamViewSources,
    WaitingRequest,
    WorkChange,
    WorkChanges,
    WorkNowSources,
)
from baton_server.ledger.application.api import LedgerApi
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.shared.kernel.principal import Principal
from baton_server.work.application.api import WorkApi

COUNTED: Final = 50
"""Handoffs are read up to this many to count them; a briefing shows only the first few."""


@configuration
class KnowledgeBindings:
    @bean
    def knowledge_directory(self, identity: IdentityApi) -> Directory:
        return identity


@component
class InboxLessonAsks(AskInbox):
    """The Inbox's standing asks, looked up when a unit first refreshes one."""

    def __init__(self, inbox: Provider[InboxApi]) -> None:
        self._inbox = inbox

    async def keep_ask(
        self,
        org_id: uuid.UUID,
        *,
        ref_type: str,
        ref_id: str,
        project_id: uuid.UUID | None,
        member_ids: Collection[uuid.UUID],
        summary: str,
        since: dt.datetime,
    ) -> None:
        await self._inbox.get().keep_ask(
            org_id,
            ref_type=ref_type,
            ref_id=ref_id,
            project_id=project_id,
            member_ids=member_ids,
            summary=summary,
            since=since,
        )

    async def end_ask(self, org_id: uuid.UUID, *, ref_type: str, ref_id: str) -> None:
        await self._inbox.get().end_ask(org_id, ref_type=ref_type, ref_id=ref_id)


@component
class ExecutionSessionFacts(Sessions):
    def __init__(self, execution: Provider[ExecutionApi]) -> None:
        self._execution = execution

    async def session_facts(self, principal: Principal, session_id: uuid.UUID, *, acting: bool = False) -> SessionFacts:
        facts = await self._execution.get().session_facts(principal, session_id, acting=acting)
        return SessionFacts(facts.id, facts.member_id, facts.project_id, facts.branch, facts.live)


@component
class ContextBriefingSources(BriefingSources):
    """The briefing's lists from the contexts that own them (R29.4, R29.5, R35.8, R35.14, R52.8)."""

    def __init__(
        self,
        handoffs: Provider[HandoffsApi],
        execution: Provider[ExecutionApi],
        coordination: Provider[CoordinationApi],
        portfolio: Provider[PortfolioApi],
        work: Provider[WorkApi],
    ) -> None:
        self._handoffs = handoffs
        self._execution = execution
        self._coordination = coordination
        self._portfolio = portfolio
        self._work = work

    async def pending_handoffs(self, principal: Principal, project_id: uuid.UUID | None, limit: int) -> Listing:
        found, more = await self._handoffs.get().pending(principal, project_id, limit=max(limit, COUNTED))
        return Listing(found[:limit], len(found) + (1 if more else 0))

    async def acknowledge_handoffs(self, principal: Principal, handles: Sequence[str]) -> None:
        await self._handoffs.get().acknowledge_shown(principal, [decode(handle, "hof") for handle in handles])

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

    async def claims_here(
        self, principal: Principal, session_id: uuid.UUID, project_id: uuid.UUID, branch: str | None, limit: int
    ) -> ClaimsHere:
        source_id = await self._portfolio.get().single_source(principal.org_id, project_id)
        found = await self._coordination.get().briefing_claims(
            principal,
            project_id=project_id,
            source_id=source_id,
            branch=branch,
            besides_session=session_id,
            limit=limit,
        )
        return ClaimsHere(Listing(found.others, found.others_total), Listing(found.own, found.own_total))

    async def recent_decisions(
        self, principal: Principal, project_id: uuid.UUID, since: dt.datetime, limit: int
    ) -> Listing:
        found, total = await self._execution.get().recent_decisions(principal, project_id, since, limit)
        return Listing(found, total)

    async def adopted_claims(self, principal: Principal, claim_ids: Sequence[uuid.UUID], limit: int) -> Listing:
        shown = list(claim_ids[:limit])
        bodies = await self._coordination.get().claim_bodies(principal, shown)
        return Listing([bodies[claim] for claim in shown if claim in bodies], len(claim_ids))

    async def unverified_steps(self, principal: Principal, project_id: uuid.UUID, limit: int) -> StepsToResume:
        found, total = await self._execution.get().unverified_steps(principal, project_id, limit=limit)
        steps = [StepToResume(step.step_id, step.number, step.name, step.checkpoint_at) for step in found]
        return StepsToResume(steps, total)

    async def agent_changes(self, principal: Principal, session_id: uuid.UUID, limit: int) -> WorkChanges:
        window = await self._execution.get().notice_window(principal, session_id)
        if window is None:
            return WorkChanges((), 0)
        found, total = await self._work.get().agent_notices(
            principal, window.agent_id, window.since, window.until, limit=limit
        )
        changes = [WorkChange(n.kind, n.ref, n.state, n.responsible, n.actor_member_id, n.at) for n in found]
        return WorkChanges(changes, total)


WHO_BATCH = 8
"""Sessions whose claims ``who`` reads at a time when the answer has a ceiling."""


def listed_size(
    session: Mapping[str, Any], claims: Sequence[Mapping[str, Any]], measure: Callable[[Any], int] | None = None
) -> int:
    """The bytes of a session's entry in ``baton_who``'s answer, as its ceiling counts them: by ``measure`` (the MCP
    answer counts it as it is sent, each authored text in its frame), else as compact JSON, UTF-8."""
    entry = {"session": dict(session), "claims": list(claims)}
    if measure is not None:
        return measure(entry)
    return len(json.dumps(entry, separators=(",", ":"), ensure_ascii=False, default=str).encode())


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
        self,
        principal: Principal,
        project_ids: Collection[uuid.UUID],
        member_ids: Collection[uuid.UUID] | None,
        *,
        claims_per_session: int | None = None,
        listed_bytes: int | None = None,
        measure: Callable[[Any], int] | None = None,
        moment: AsOf | None = None,
    ) -> Sequence[Mapping[str, Any]]:
        """With ``listed_bytes`` (the MCP answer's ceiling), the claims are read ``WHO_BATCH`` sessions at a time and
        no further once the listed sessions alone pass it, each counted by ``measure`` as the answer counts it: the
        answer cuts sessions from the end, so the claims of the later sessions never reach it, and those sessions come
        with none. As of ``moment``, the sessions live
        then and the claims they held then."""
        rows = await self._execution.get().live_session_rows(principal, project_ids, member_ids, moment=moment)
        sessions = [session for _, _, _, session in rows]
        coordination = self._coordination.get()
        if claims_per_session is None:
            claims = await coordination.claims_of_sessions(principal, sessions, moment=moment)
        elif listed_bytes is None:
            claims = await coordination.claims_of_sessions(principal, sessions, limit=claims_per_session, moment=moment)
        else:
            claims = {}
            listed = 2  # the list's brackets
            for start in range(0, len(rows), WHO_BATCH):
                batch = rows[start : start + WHO_BATCH]
                read = await coordination.claims_of_sessions(
                    principal, [session for *_, session in batch], limit=claims_per_session, moment=moment
                )
                claims.update(read)
                listed += sum(listed_size(body, read.get(session, []), measure) + 1 for body, _, _, session in batch)
                if listed > listed_bytes:
                    break
        return [
            {"session": body, "step": step, "run_step": run_step, "claims": claims.get(session, [])}
            for body, step, run_step, session in rows
        ]

    async def session_lines(
        self,
        principal: Principal,
        since: dt.datetime,
        project_ids: Collection[uuid.UUID],
        member_id: uuid.UUID | None,
        *,
        moment: AsOf | None = None,
    ) -> Sequence[Mapping[str, Any]]:
        return await self._execution.get().session_lines(principal, since, project_ids, member_id, moment=moment)

    async def results_since(
        self,
        principal: Principal,
        since: dt.datetime,
        project_ids: Collection[uuid.UUID],
        member_id: uuid.UUID | None,
        *,
        member_ids: Collection[uuid.UUID] | None = None,
        moment: AsOf | None = None,
    ) -> Sequence[Contribution]:
        found = await self._ledger.get().results_since(
            principal, since, project_ids, member_id, member_ids=member_ids, moment=moment
        )
        return [
            Contribution(result.id, result.member_id, result.project_id, kind=result.kind, title=result.title)
            for result in found
        ]

    async def journal_coverage(
        self,
        principal: Principal,
        since: dt.datetime,
        project_ids: Collection[uuid.UUID],
        *,
        moment: AsOf | None = None,
    ) -> JournalCoverage:
        commits, with_session = await self._ledger.get().commit_coverage(principal, since, project_ids, moment=moment)
        return JournalCoverage(commits, with_session)

    async def handoffs_since(
        self,
        principal: Principal,
        since: dt.datetime,
        project_ids: Collection[uuid.UUID],
        member_id: uuid.UUID | None,
        *,
        moment: AsOf | None = None,
    ) -> Sequence[Contribution]:
        """Each handoff counts for the member the standup is about, else for its sender (R31.2), with the facts its
        title shows: its state, its sender and its receiving member or team, and its items."""
        found = await self._handoffs.get().since(principal, since, project_ids, member_id, moment=moment)
        return [
            Contribution(
                handoff.id,
                member_id or handoff.sender.member_id,
                handoff.project_id,
                state=handoff.state.value,
                sender_id=handoff.sender.member_id,
                receiver_id=handoff.receiver.member_id,
                receiver_team_id=handoff.receiver.team_id,
                item_ids=tuple(handoff.item_ids),
            )
            for handoff in found
        ]

    async def latest_status(
        self, principal: Principal, project_ids: Collection[uuid.UUID], *, moment: AsOf | None = None
    ) -> Mapping[uuid.UUID, Mapping[str, Any]]:
        return await self._execution.get().latest_status(principal, project_ids, moment=moment)

    async def last_session_line(
        self, principal: Principal, project_ids: Collection[uuid.UUID], *, moment: AsOf | None = None
    ) -> Mapping[uuid.UUID, Mapping[str, Any]]:
        return await self._execution.get().last_session_line(principal, project_ids, moment=moment)

    async def live_places(
        self, org_id: uuid.UUID, project_id: uuid.UUID, *, moment: AsOf | None = None
    ) -> Sequence[Mapping[str, Any]]:
        return await self._execution.get().live_places(org_id, project_id, moment=moment)

    async def live_counts(
        self, org_id: uuid.UUID, project_id: uuid.UUID, *, moment: AsOf | None = None
    ) -> tuple[int, int]:
        sessions = await self._execution.get().live_session_count(org_id, project_id, moment=moment)
        claims = await self._coordination.get().active_claim_count(org_id, project_id, moment=moment)
        return sessions, claims

    async def latest_commits(
        self, org_id: uuid.UUID, project_id: uuid.UUID, limit: int, *, moment: AsOf | None = None
    ) -> Sequence[str]:
        return await self._ledger.get().latest_commits(org_id, project_id, limit, moment=moment)


@component
class ContextWorkNow(WorkNowSources):
    """What people and projects do now, from the contexts that hold it (each reads knowledge or the portfolio, so
    each is looked up when used)."""

    def __init__(
        self,
        execution: Provider[ExecutionApi],
        coordination: Provider[CoordinationApi],
        inbox: Provider[InboxApi],
    ) -> None:
        self._execution = execution
        self._coordination = coordination
        self._inbox = inbox

    async def team_now(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, PersonNow]:
        found = await self._execution.get().team_now(org_id, member_ids)
        return {member: PersonNow(now.steps_running, dict(now.sessions_by_agent)) for member, now in found.items()}

    async def agents_at_work(
        self, org_id: uuid.UUID, agent_ids: Collection[uuid.UUID], project_ids: Collection[uuid.UUID]
    ) -> frozenset[uuid.UUID]:
        return await self._execution.get().agents_at_work(org_id, agent_ids, project_ids)

    async def claims_held(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, int]:
        return await self._coordination.get().claims_held(org_id, member_ids)

    async def open_steps(self, principal: Principal, project_id: uuid.UUID) -> Sequence[OpenStep]:
        execution = self._execution.get()
        found: list[OpenStep] = []
        for run_id in await execution.runs_in_flight(principal.org_id, project_id):
            run = await execution.runs.run(principal, run_id)
            for step in sorted(run.steps, key=lambda step: step.number):
                if step.state.closed:
                    continue
                found.append(
                    OpenStep(
                        step.id,
                        run.id,
                        step.number,
                        step.name,
                        step.state.value,
                        step.responsible,
                        step.accountable_member_id,
                        frozenset(step.consulted),
                        frozenset(step.informed),
                        run.project_id,
                        run.plan_id,
                        step.kind_of_work,
                        step.estimate_minutes,
                        step.version,
                        item_id=run.item_id,
                        goal=run.goal,
                        waits_for=run.waits_for(step),
                    )
                )
        return found

    async def runs_active(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Sequence[uuid.UUID]:
        return await self._execution.get().runs_in_flight(org_id, project_id)

    async def live_sessions(self, org_id: uuid.UUID, project_id: uuid.UUID) -> int:
        return await self._execution.get().live_session_count(org_id, project_id)

    async def take_requests_waiting(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Sequence[WaitingRequest]:
        found = await self._inbox.get().open_takes_in_project(org_id, project_id)
        return [WaitingRequest(request.id, request.created_at) for request in found]

    async def step_approvals_waiting(self, org_id: uuid.UUID, project_id: uuid.UUID) -> Sequence[WaitingRequest]:
        found = await self._inbox.get().open_step_approvals_in_project(org_id, project_id)
        return [WaitingRequest(request.id, request.created_at) for request in found]
