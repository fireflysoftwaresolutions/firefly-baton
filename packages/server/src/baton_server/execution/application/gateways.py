"""The gateways of execution's ports, each a ``@component`` over another context's published interface.

Execution's services depend on the ports (``execution.application.ports``) so their unit tests run on in-memory
ones; in the server these adapters are the only implementations the container finds for each port. Every adapter
resolves its context lazily (``Provider``): the other contexts read execution back through their own bindings, so
resolving them at construction closes a cycle.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from typing import Any

from pyfly.container import Provider, component

from baton_protocol.ids import decode, encode
from baton_server.coordination.application.api import ClaimFilter, ClaimState, CoordinationApi, LockCause
from baton_server.execution.application.ports import (
    ActivityWork,
    CoordinationGateway,
    GitSource,
    IdentityGateway,
    InboxGateway,
    InitiativeReaders,
    ItemDirectory,
    KnowledgeGateway,
    LedgerGateway,
    PersonAvailability,
    PlanTakeFacts,
    PlaybookRegistry,
    ProjectName,
    ProjectResolver,
    RunItems,
    RunWork,
    SessionProject,
    SourceRef,
    TakeGateway,
    TakeRequest,
)
from baton_server.execution.domain.procedures import (
    Procedure,
    RequiredApproval,
    RequiredCheck,
    TemplateRequirements,
)
from baton_server.execution.domain.sessions import Session
from baton_server.execution.domain.work import Decision, ProgressRun
from baton_server.identity.application.api import (
    Agent,
    Device,
    HistoryOperation,
    IdentityApi,
    MemberSummary,
    Organization,
    TeamRole,
    TokenSecret,
)
from baton_server.inbox.application.api import InboxApi, InboxKind, StepApprovalOpening
from baton_server.inbox.application.api import Request as InboxRequest
from baton_server.inbox.domain.events import Decider, TakeFor
from baton_server.journal.application.api import AsOf
from baton_server.knowledge.application.api import KnowledgeApi
from baton_server.ledger.application.api import EvidenceKind, LedgerApi, StepEvidence, WorkContext
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.registry.application.api import PinnedPlaybook, RegistryApi
from baton_server.shared.kernel.assignment import WorkLimits
from baton_server.shared.kernel.attribution import Attribution, TrustLevel
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import Principal, PrincipalKind, ProjectRole, Scope, Surface
from baton_server.shared.kernel.work_units import RunItem
from baton_server.work.application.api import ItemDirectory as WorkItemDirectory
from baton_server.work.application.api import PlanSummary, WorkApi

DEFAULT_LEASE_MINUTES = 10


@component
class PortfolioProjects(ProjectResolver):
    def __init__(self, portfolio: Provider[PortfolioApi]) -> None:
        self._portfolio = portfolio

    async def resolve(self, principal: Principal, remote_url: str, path: str | None) -> SessionProject | None:
        resolution = await self._portfolio.get().resolve(principal, remote=remote_url, path=path)
        if resolution.project is None or resolution.source is None:
            return None
        project = resolution.project.project
        return SessionProject(
            project.id, resolution.source.id, project.key, await self.lease_time(principal.org_id, project.id)
        )

    async def git_source(self, principal: Principal, remote_url: str, paths: Sequence[str]) -> GitSource | None:
        """The source a remote names, found whatever its bindings (R2.3); coordinated when a live binding of it names
        a project the caller may see (R2.4); each path's project read with the source's bindings once, never one read
        per path (a push checks up to 10,000)."""
        portfolio = self._portfolio.get()
        resolution = await portfolio.resolve(principal, remote=remote_url, path=None)
        if resolution.source is None:
            return None
        source_id = resolution.source.id
        visible = await portfolio.visible_projects(principal)
        bound = (await portfolio.source_refs(principal.org_id, [source_id])).get(source_id)
        if bound is None or not bound.project_ids & visible:
            return None
        covering = await portfolio.projects_of_paths(principal.org_id, source_id, paths)
        return GitSource(
            source_id,
            resolution.project.project.id if resolution.project is not None else None,
            {path: binding.project_id for path, binding in covering.items() if binding.project_id in visible},
        )

    async def lease_time(self, org_id: uuid.UUID, project_id: uuid.UUID | None) -> dt.timedelta:
        """The project's lease time (``lease_minutes`` of its effective policy, the organization's without one)."""
        policy = await self._portfolio.get().effective_policy(org_id, project_id)
        minutes = policy.values.get("lease_minutes", DEFAULT_LEASE_MINUTES)
        return dt.timedelta(minutes=int(minutes) if isinstance(minutes, int) else DEFAULT_LEASE_MINUTES)

    async def keys(self, org_id: uuid.UUID, project_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]:
        if not project_ids:
            return {}
        return {
            project_id: info.key
            for project_id, info in (await self._portfolio.get().projects(org_id, project_ids)).items()
        }

    async def project_names(
        self, org_id: uuid.UUID, project_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, ProjectName]:
        if not project_ids:
            return {}
        found = await self._portfolio.get().projects(org_id, project_ids)
        return {project_id: ProjectName(info.key, info.name) for project_id, info in found.items()}

    async def visible(self, principal: Principal) -> frozenset[uuid.UUID]:
        return await self._portfolio.get().visible_projects(principal)

    async def require_contributor(self, principal: Principal, project_id: uuid.UUID) -> None:
        await self._portfolio.get().require_project(principal, project_id, ProjectRole.CONTRIBUTOR, writable=True)

    async def source_refs(self, org_id: uuid.UUID, source_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, SourceRef]:
        if not source_ids:
            return {}
        found = await self._portfolio.get().source_refs(org_id, source_ids)
        return {key: SourceRef(ref.id, ref.kind, ref.name, frozenset(ref.project_ids)) for key, ref in found.items()}

    async def first_source(self, org_id: uuid.UUID, project_id: uuid.UUID) -> uuid.UUID | None:
        return await self._portfolio.get().first_source(org_id, project_id)

    async def role_of(self, principal: Principal, project_id: uuid.UUID) -> ProjectRole | None:
        return (await self._portfolio.get().roles(principal)).get(project_id)

    async def members_with_role(
        self,
        org_id: uuid.UUID,
        project_id: uuid.UUID,
        role: ProjectRole,
        *,
        among: Collection[uuid.UUID] | None = None,
    ) -> frozenset[uuid.UUID]:
        return await self._portfolio.get().members_with_role(org_id, project_id, role, among=among)

    async def leads_of(
        self, org_id: uuid.UUID, project_id: uuid.UUID, *, among: Collection[uuid.UUID] | None = None
    ) -> frozenset[uuid.UUID]:
        return await self._portfolio.get().leads_of(org_id, project_id, among=among)


@component
class PortfolioInitiatives(InitiativeReaders):
    """Lazy, as the other gateways: the portfolio decides who reads an initiative, identity a member's role."""

    def __init__(self, portfolio: Provider[PortfolioApi], identity: Provider[IdentityApi]) -> None:
        self._portfolio = portfolio
        self._identity = identity

    async def readable(self, principal: Principal) -> frozenset[uuid.UUID]:
        return frozenset(await self._portfolio.get().initiatives(principal))

    async def require_member(self, principal: Principal, initiative_id: uuid.UUID) -> None:
        await self._portfolio.get().require_initiative(principal, initiative_id, write=True)

    async def views_only(self, principal: Principal, initiative_id: uuid.UUID) -> bool:
        access = (await self._portfolio.get().initiatives(principal)).get(initiative_id)
        return access is not None and not access.member

    async def read_by(self, org_id: uuid.UUID, member_id: uuid.UUID, initiative_id: uuid.UUID) -> bool:
        """The member as a reader of the organization with their organization role, which no token limits."""
        role = (await self._identity.get().people_roles(org_id)).get(member_id)
        if role is None:
            return False
        reader = Principal(
            org_id=org_id,
            kind=PrincipalKind.MEMBER,
            scopes=frozenset({Scope.READ}),
            trust=TrustLevel.SYSTEM,
            surface=Surface.LOCAL,
            member_id=member_id,
            org_role=role,
        )
        return initiative_id in await self.readable(reader)


@component
class IdentityDirectory(IdentityGateway):
    def __init__(self, identity: Provider[IdentityApi]) -> None:
        self._identity = identity

    async def organization(self, org_id: uuid.UUID) -> Organization:
        return await self._identity.get().organization(org_id)

    async def resolve_agent(self, principal: Principal, *, host_kind: str, label: str = "") -> tuple[Agent, bool]:
        return await self._identity.get().resolve_agent(principal, host_kind=host_kind, label=label)

    async def cloud_principal(self, principal: Principal, *, host_kind: str) -> Principal:
        return await self._identity.get().cloud_principal(principal, host_kind=host_kind)

    async def device_active(self, org_id: uuid.UUID, device_id: uuid.UUID) -> bool:
        return await self._identity.get().device_active(org_id, device_id)

    async def issue_session_token(
        self, principal: Principal, *, session_id: uuid.UUID, device_id: uuid.UUID, agent_id: uuid.UUID | None
    ) -> TokenSecret:
        return await self._identity.get().issue_session_token(
            principal, session_id=session_id, device_id=device_id, agent_id=agent_id
        )

    async def end_session_tokens(self, org_id: uuid.UUID, session_id: uuid.UUID) -> int:
        return await self._identity.get().end_session_tokens(org_id, session_id)

    async def members(self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, MemberSummary]:
        return await self._identity.get().members(org_id, member_ids) if member_ids else {}

    async def agents(self, org_id: uuid.UUID, agent_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Agent]:
        return await self._identity.get().agents(org_id, agent_ids)

    async def teams_of(self, org_id: uuid.UUID, member_id: uuid.UUID) -> frozenset[uuid.UUID]:
        roles = await self._identity.get().teams_of(org_id, member_id)
        return frozenset(team for team, role in roles.items() if role is not TeamRole.VIEWER)

    async def working_members(
        self, org_id: uuid.UUID, team_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, frozenset[uuid.UUID]]:
        if not team_ids:
            return {}
        roles = await self._identity.get().team_roles(org_id, team_ids)
        return {
            team: frozenset(member for member, role in members.items() if role is not TeamRole.VIEWER)
            for team, members in roles.items()
        }

    async def agents_of(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Sequence[uuid.UUID]:
        return await self._identity.get().agents_of(org_id, member_id)

    async def agents_of_members(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, Sequence[uuid.UUID]]:
        return await self._identity.get().agents_of_members(org_id, member_ids)

    async def team_names(self, org_id: uuid.UUID, team_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]:
        return await self._identity.get().team_names(org_id, team_ids) if team_ids else {}

    async def team_members(self, org_id: uuid.UUID, team_id: uuid.UUID) -> Sequence[uuid.UUID]:
        """The team's leads and members: a viewer of the team is never told of the team's work (ADR 0048)."""
        return await self._identity.get().team_members(org_id, team_id, working=True)

    async def service_account_names(
        self, org_id: uuid.UUID, account_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, str]:
        if not account_ids:
            return {}
        found = (await self._identity.get().references(org_id, service_accounts=account_ids)).service_accounts
        return {account_id: account.name for account_id, account in found.items()}

    async def devices(self, org_id: uuid.UUID, device_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, Device]:
        return await self._identity.get().devices(org_id, device_ids)

    async def permit_history_read(
        self,
        principal: Principal,
        *,
        subject_member_id: uuid.UUID,
        operation: str,
        filters: Sequence[str],
        reason_header: str | None,
    ) -> None:
        await self._identity.get().permit_history_read(
            principal,
            subject_member_id=subject_member_id,
            operation=HistoryOperation(operation),
            filters=filters,
            reason_header=reason_header,
        )


@component
class CoordinationClaims(CoordinationGateway):
    def __init__(self, coordination: Provider[CoordinationApi], clock: DatabaseClock) -> None:
        self._coordination = coordination
        self._clock = clock

    async def lock_scopes_of_sessions(self, org_id: uuid.UUID, session_ids: Collection[uuid.UUID]) -> frozenset[str]:
        return await self._coordination.get().lock_scopes_of_sessions(org_id, session_ids)

    async def confirm_scopes_of_sessions(
        self, org_id: uuid.UUID, session_ids: Collection[uuid.UUID], locked: Collection[str]
    ) -> None:
        await self._coordination.get().confirm_scopes_of_sessions(org_id, session_ids, locked)

    async def end_session(
        self,
        org_id: uuid.UUID,
        session_id: uuid.UUID,
        *,
        reason: str,
        attribution: Attribution,
        first_batch: Callable[[dt.datetime], Awaitable[None]] | None = None,
        device_id: uuid.UUID | None = None,
        token_id: uuid.UUID | None = None,
    ) -> tuple[int, int]:
        return await self._coordination.get().end_session(
            org_id,
            session_id,
            reason=reason,
            attribution=attribution,
            first_batch=first_batch,
            device_id=device_id,
            token_id=token_id,
        )

    async def renew_locks_of_session(
        self,
        principal: Principal,
        *,
        project_id: uuid.UUID,
        branch: str | None,
        worked: Mapping[uuid.UUID, LockCause],
        activity_items: Mapping[uuid.UUID, uuid.UUID],
    ) -> int:
        return await self._coordination.get().renew_locks_of_session(
            principal, project_id=project_id, branch=branch, worked=worked, activity_items=activity_items
        )

    async def renew_connector_claims(self, org_id: uuid.UUID, session_id: uuid.UUID, attribution: Attribution) -> int:
        return await self._coordination.get().renew_connector_claims(org_id, session_id, attribution)

    async def member_locks(
        self, principal: Principal, member_ids: Collection[uuid.UUID], *, moment: AsOf | None = None
    ) -> Mapping[uuid.UUID, Sequence[Mapping[str, Any]]]:
        if not member_ids:
            return {}
        return await self._coordination.get().member_locks(principal, list(member_ids), moment=moment)

    async def claim_kinds_of_session(self, principal: Principal, session_id: uuid.UUID) -> frozenset[str]:
        held = await self._coordination.get().claims_of_sessions(principal, [session_id])
        return frozenset(str(claim["resource"]["kind"]) for claim in held.get(session_id, []))

    async def claim_ids_of_session(self, principal: Principal, session_id: uuid.UUID) -> list[uuid.UUID]:
        held = await self._coordination.get().claims_of_sessions(principal, [session_id])
        return sorted(decode(str(claim["id"]), "clm") for claim in held.get(session_id, []))

    async def connector_lease_end(self, org_id: uuid.UUID, session_id: uuid.UUID) -> dt.datetime | None:
        return await self._coordination.get().connector_lease_end(org_id, session_id)

    async def held_claim_ids(self, org_id: uuid.UUID, session_id: uuid.UUID) -> list[uuid.UUID]:
        coordination = self._coordination.get()
        now = await self._clock.now()
        held = ClaimFilter(session_id=session_id, states=(ClaimState.GRANTED,))
        found: list[uuid.UUID] = []
        page = PageRequest(limit=500)
        while True:
            batch = await coordination.claims_of(org_id, held, page)
            found.extend(claim.id for claim in batch.items if claim.live(now))
            if batch.next_cursor is None:
                return sorted(found)
            page = PageRequest.of(500, batch.next_cursor)


@component
class LedgerApprovals(LedgerGateway):
    """Lazy: the ledger reads execution through its own binding, so resolving it at construction is a cycle."""

    def __init__(self, ledger: Provider[LedgerApi]) -> None:
        self._ledger = ledger

    async def approve_step(
        self,
        principal: Principal,
        *,
        run: ProgressRun,
        step_id: uuid.UUID,
        evidence: Sequence[uuid.UUID],
        evidence_kind: EvidenceKind,
        reason: str | None,
        covers_version: int | None,
        acting_session_id: uuid.UUID | None,
        required_checks: Sequence[str] = (),
    ) -> Mapping[str, Any]:
        step = run.step(step_id)
        # The ledger computes who produced the step's results and checks; the step's own assignee may approve an
        # approval step (D127), so no caller-named producer.
        return await self._ledger.get().approve_step(
            principal,
            step_id=step.id,
            run_id=run.id,
            project_id=run.project_id,
            kind_of_work=step.kind_of_work or run.kind_of_work,
            producer_member_id=None,
            producer_session_id=None,
            evidence=evidence,
            evidence_kind=evidence_kind,
            reason=reason,
            covers_version=covers_version,
            session_id=acting_session_id,
            required_checks=required_checks,
        )

    async def commits_of_session(self, org_id: uuid.UUID, session_id: uuid.UUID, limit: int = 100) -> list[str]:
        return await self._ledger.get().commits_of_session(org_id, session_id, limit=limit)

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

    async def step_evidence(self, org_id: uuid.UUID, step_id: uuid.UUID, project_id: uuid.UUID | None) -> StepEvidence:
        return await self._ledger.get().step_evidence(org_id, step_id, project_id)

    async def item_evidence(self, org_id: uuid.UUID, item_id: uuid.UUID, project_id: uuid.UUID | None) -> StepEvidence:
        return await self._ledger.get().item_evidence(org_id, item_id, project_id)

    async def step_marks(
        self, org_id: uuid.UUID, step_id: uuid.UUID, project_id: uuid.UUID | None
    ) -> list[Mapping[str, Any]]:
        return list(await self._ledger.get().step_marks(org_id, step_id, project_id))

    async def step_approvals(
        self, org_id: uuid.UUID, step_ids: Sequence[uuid.UUID]
    ) -> Mapping[uuid.UUID, Sequence[Mapping[str, Any]]]:
        if not step_ids:
            return {}
        return await self._ledger.get().step_approvals(org_id, step_ids)


@component
class InboxDecisions(InboxGateway):
    """Lazy, as the ledger's: the inbox's references read execution."""

    def __init__(self, inbox: Provider[InboxApi]) -> None:
        self._inbox = inbox

    async def decision_waiting(self, decision: Decision, summary: str) -> None:
        if decision.addressee_member_id is None:
            return
        await self._inbox.get().notify(
            decision.org_id,
            member_ids=[decision.addressee_member_id],
            kind=InboxKind.DECISION.value,
            ref_type="decision",
            ref_id=encode("dec", decision.id),
            summary=summary,
            project_id=decision.project_id,
            ends_at=decision.due_at,
            initiative_id=decision.initiative_id,
        )

    async def decision_answered(self, decision: Decision) -> None:
        await self._inbox.get().close(decision.org_id, ref_type="decision", ref_id=encode("dec", decision.id))

    async def open_step_approval_requests(self, org_id: uuid.UUID, step_id: uuid.UUID) -> StepApprovalOpening:
        return await self._inbox.get().open_step_approval_requests(org_id, step_id)

    async def withdraw_step_approval_requests(self, org_id: uuid.UUID, step_id: uuid.UUID, reason: str) -> int:
        return await self._inbox.get().withdraw_step_approval_requests(org_id, step_id, reason)

    async def step_approval_recorded(self, org_id: uuid.UUID, step_id: uuid.UUID) -> StepApprovalOpening:
        return await self._inbox.get().step_approval_recorded(org_id, step_id)

    async def step_approvers(self, org_id: uuid.UUID, step_id: uuid.UUID) -> Mapping[str, frozenset[uuid.UUID]]:
        return await self._inbox.get().step_approvers(org_id, step_id)

    async def notify(
        self,
        org_id: uuid.UUID,
        *,
        member_ids: Collection[uuid.UUID],
        kind: str,
        ref_type: str,
        ref_id: str,
        summary: str,
        project_id: uuid.UUID | None,
        exclude: uuid.UUID | None = None,
        reason: str | None = None,
        reason_author_member_id: uuid.UUID | None = None,
    ) -> None:
        if member_ids:
            await self._inbox.get().notify(
                org_id,
                member_ids=member_ids,
                kind=kind,
                ref_type=ref_type,
                ref_id=ref_id,
                summary=summary,
                project_id=project_id,
                exclude=exclude,
                reason=reason,
                reason_author_member_id=reason_author_member_id,
            )


@component
class KnowledgeBriefings(KnowledgeGateway):
    """Lazy, as the ledger's: the briefing reads the session through execution."""

    def __init__(self, knowledge: Provider[KnowledgeApi]) -> None:
        self._knowledge = knowledge

    async def briefing_body(
        self,
        principal: Principal,
        session_id: uuid.UUID,
        *,
        reserve: int = 0,
        adopted: Sequence[uuid.UUID] = (),
        adopting: int = 0,
        recall: bool = False,
    ) -> Mapping[str, Any]:
        return await self._knowledge.get().briefing_body(
            principal, session_id, reserve=reserve, adopted=adopted, adopting=adopting, recall=recall
        )

    async def recall_bodies(
        self,
        principal: Principal,
        *,
        session_id: uuid.UUID,
        paths: Sequence[str],
        kind_of_work: str | None,
    ) -> list[Mapping[str, Any]]:
        return list(
            await self._knowledge.get().recall_bodies(
                principal,
                session_id=session_id,
                paths=paths,
                commands=(),
                errors=(),
                kind_of_work=kind_of_work,
                surface="hook",
            )
        )


@component
class WorkRunItems(RunItems):
    """The items runs serve, as work names them to the reader (``WorkApi.run_items``). Lazy: work reads execution."""

    def __init__(self, work: Provider[WorkApi]) -> None:
        self._work = work

    async def run_items(self, principal: Principal, item_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, RunItem]:
        return await self._work.get().run_items(principal, item_ids) if item_ids else {}


@component
class WorkActivityWork(ActivityWork):
    """An activity's start starts its item through work (``WorkApi``). Lazy: work reads execution."""

    def __init__(self, work: Provider[WorkApi]) -> None:
        self._work = work

    async def start_for_activity(self, principal: Principal, item_id: uuid.UUID, session_id: uuid.UUID) -> None:
        await self._work.get().start_for_activity(principal, item_id, session_id)


@component
class WorkRunWork(RunWork):
    """The item a playbook start creates and the plan it joins, through work (``WorkApi``). Lazy: work reads
    execution."""

    def __init__(self, work: Provider[WorkApi]) -> None:
        self._work = work

    async def create_item(
        self, principal: Principal, *, project_id: uuid.UUID, item_type: str, title: str, plan: str | None
    ) -> uuid.UUID:
        return await self._work.get().create_run_item(
            principal, project_id=project_id, item_type=item_type, title=title, plan=plan
        )

    async def admit_run(self, principal: Principal, plan: str, project_id: uuid.UUID) -> uuid.UUID:
        return await self._work.get().admit_run(principal, plan, project_id)

    async def item_run_plan(self, principal: Principal, item_id: uuid.UUID, project_id: uuid.UUID) -> uuid.UUID | None:
        return await self._work.get().item_run_plan(principal, item_id, project_id)


def plan_facts(plan: PlanSummary) -> PlanTakeFacts:
    return PlanTakeFacts(
        plan.human_id,
        plan.owner_member_id,
        plan.open_to_take,
        superseded=plan.state == SUPERSEDED_PLAN,
        default_accountable_member_id=plan.default_accountable_member_id,
    )


@component
class WorkItems(ItemDirectory):
    """Items by their human ids from work's item directory. Lazy, as the ledger's: work reads execution back."""

    def __init__(self, items: Provider[WorkItemDirectory]) -> None:
        self._items = items

    async def plan_facts(self, org_id: uuid.UUID, plan_id: uuid.UUID) -> PlanTakeFacts | None:
        plan = await self._items.get().plan_summary(org_id, plan_id)
        return plan_facts(plan) if plan is not None else None

    async def plan_human_ids(self, org_id: uuid.UUID, plan_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]:
        if not plan_ids:
            return {}
        found = await self._items.get().plan_summaries(org_id, plan_ids)
        return {plan_id: summary.human_id for plan_id, summary in found.items()}

    async def item_ids(self, org_id: uuid.UUID, human_ids: Collection[str]) -> Mapping[str, uuid.UUID]:
        if not human_ids:
            return {}
        found = await self._items.get().items_by_human_id(org_id, human_ids)
        return {human_id: summary.id for human_id, summary in found.items()}

    async def human_ids(self, org_id: uuid.UUID, item_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]:
        if not item_ids:
            return {}
        found = await self._items.get().item_summaries(org_id, item_ids)
        return {item_id: summary.human_id for item_id, summary in found.items()}

    async def item_projects(
        self, org_id: uuid.UUID, item_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, uuid.UUID | None]:
        if not item_ids:
            return {}
        found = await self._items.get().item_summaries(org_id, item_ids)
        return {item_id: summary.project_id for item_id, summary in found.items()}

    async def template_refs(self, org_id: uuid.UUID, item_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]:
        return await self._items.get().template_refs(org_id, item_ids) if item_ids else {}


SUPERSEDED_PLAN = "superseded"


@component
class StepTakeGateway(TakeGateway):
    """What a step's take reads and opens: the run's plan from work, the people's availability and the take limits
    from identity, the step's take requests from the inbox. Lazy, as the others: each of them reads execution back."""

    def __init__(
        self, items: Provider[WorkItemDirectory], identity: Provider[IdentityApi], inbox: Provider[InboxApi]
    ) -> None:
        self._items = items
        self._identity = identity
        self._inbox = inbox

    async def plan_facts(self, org_id: uuid.UUID, plan_id: uuid.UUID) -> PlanTakeFacts | None:
        plan = await self._items.get().plan_summary(org_id, plan_id)
        if plan is None:
            return None
        return plan_facts(plan)

    async def availability(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, PersonAvailability]:
        return await self._identity.get().work_facts(org_id, member_ids) if member_ids else {}

    async def work_limits(self, org_id: uuid.UUID) -> WorkLimits:
        return await self._identity.get().work_limits(org_id)

    async def open_takes(self, org_id: uuid.UUID, unit: str) -> Sequence[TakeRequest]:
        return await self._inbox.get().open_takes(org_id, unit)

    async def open_takes_of(
        self, org_id: uuid.UUID, project_id: uuid.UUID | None, member_id: uuid.UUID, agent_id: uuid.UUID | None
    ) -> Sequence[uuid.UUID]:
        return await self._inbox.get().open_takes_of(org_id, project_id, member_id, agent_id)

    async def open_take(
        self,
        principal: Principal,
        *,
        unit: str,
        title: str,
        project_id: uuid.UUID | None,
        decider: Decider,
        take_for: TakeFor,
        note: str | None,
    ) -> TakeRequest:
        return await self._inbox.get().open_take(
            principal, unit=unit, title=title, project_id=project_id, decider=decider, take_for=take_for, note=note
        )

    async def withdraw_takes(self, org_id: uuid.UUID, unit: str, *, reason: str) -> int:
        return await self._inbox.get().withdraw_takes(org_id, unit, reason=reason)

    async def request_bodies(self, org_id: uuid.UUID, requests: Sequence[TakeRequest]) -> list[dict[str, Any]]:
        found = [request for request in requests if isinstance(request, InboxRequest)]
        return await self._inbox.get().request_bodies(org_id, found)


def procedure_of(pinned: PinnedPlaybook) -> Procedure:
    return Procedure.of(pinned.ref, pinned.digest, pinned.document)


@component
class RegistryPlaybooks(PlaybookRegistry):
    """Lazy, as the others: the registry is resolved when a run first needs its playbook."""

    def __init__(self, registry: Provider[RegistryApi]) -> None:
        self._registry = registry

    async def to_start(self, org_id: uuid.UUID, *, namespace: str, name: str, version: int | None) -> Procedure:
        found = await self._registry.get().playbook_to_start(org_id, namespace=namespace, name=name, version=version)
        return procedure_of(found)

    async def pinned(self, org_id: uuid.UUID, ref: str) -> Procedure:
        return procedure_of(await self._registry.get().pinned_playbook(org_id, ref))

    async def withdrawn_by(
        self, org_id: uuid.UUID, refs: Collection[str], *, moment: AsOf | None = None
    ) -> Mapping[str, str]:
        return await self._registry.get().withdrawn_by(org_id, refs, moment=moment) if refs else {}

    async def item_template(self, org_id: uuid.UUID, template_ref: str) -> TemplateRequirements:
        template = await self._registry.get().template_of(org_id, template_ref)
        return TemplateRequirements(
            checks=tuple(RequiredCheck(check.kind, check.on, check.min) for check in template.required_checks),
            approvals=tuple(
                RequiredApproval(approval.count, approval.role) for approval in template.required_approvals
            ),
            done_when=template.done_when,
        )
