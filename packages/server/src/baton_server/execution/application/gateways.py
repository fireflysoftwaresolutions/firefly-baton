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
from baton_server.coordination.application.api import CoordinationApi, LockCause
from baton_server.execution.application.ports import (
    CoordinationGateway,
    IdentityGateway,
    InboxGateway,
    ItemDirectory,
    KnowledgeGateway,
    LedgerGateway,
    PlaybookRegistry,
    ProjectResolver,
    SessionProject,
    SourceRef,
)
from baton_server.execution.domain.procedures import Procedure
from baton_server.execution.domain.work import Decision, ProgressRun
from baton_server.identity.application.api import (
    Agent,
    Device,
    HistoryOperation,
    IdentityApi,
    MemberSummary,
    Organization,
    TokenSecret,
)
from baton_server.inbox.application.api import InboxApi, InboxKind, StepApprovalOpening
from baton_server.knowledge.application.api import KnowledgeApi
from baton_server.ledger.application.api import LedgerApi, StepEvidence
from baton_server.portfolio.application.api import PortfolioApi
from baton_server.registry.application.api import PinnedPlaybook, RegistryApi
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.principal import Principal, ProjectRole
from baton_server.work.application.api import ItemDirectory as WorkItemDirectory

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

    async def visible(self, principal: Principal) -> frozenset[uuid.UUID]:
        return await self._portfolio.get().visible_projects(principal)

    async def require_contributor(self, principal: Principal, project_id: uuid.UUID) -> None:
        await self._portfolio.get().require_project(principal, project_id, ProjectRole.CONTRIBUTOR, writable=True)

    async def source_refs(self, org_id: uuid.UUID, source_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, SourceRef]:
        if not source_ids:
            return {}
        found = await self._portfolio.get().source_refs(org_id, source_ids)
        return {key: SourceRef(ref.id, ref.kind, ref.name, frozenset(ref.project_ids)) for key, ref in found.items()}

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


@component
class IdentityDirectory(IdentityGateway):
    def __init__(self, identity: Provider[IdentityApi]) -> None:
        self._identity = identity

    async def organization(self, org_id: uuid.UUID) -> Organization:
        return await self._identity.get().organization(org_id)

    async def resolve_agent(self, principal: Principal, *, host_kind: str, label: str = "") -> tuple[Agent, bool]:
        return await self._identity.get().resolve_agent(principal, host_kind=host_kind, label=label)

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
        return frozenset(await self._identity.get().teams_of(org_id, member_id))

    async def agents_of(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Sequence[uuid.UUID]:
        return await self._identity.get().agents_of(org_id, member_id)

    async def agents_of_members(
        self, org_id: uuid.UUID, member_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, Sequence[uuid.UUID]]:
        return await self._identity.get().agents_of_members(org_id, member_ids)

    async def team_names(self, org_id: uuid.UUID, team_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, str]:
        return await self._identity.get().team_names(org_id, team_ids) if team_ids else {}

    async def team_members(self, org_id: uuid.UUID, team_id: uuid.UUID) -> Sequence[uuid.UUID]:
        return await self._identity.get().team_members(org_id, team_id)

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
    def __init__(self, coordination: Provider[CoordinationApi]) -> None:
        self._coordination = coordination

    async def end_session(
        self,
        org_id: uuid.UUID,
        session_id: uuid.UUID,
        *,
        reason: str,
        attribution: Attribution,
        first_batch: Callable[[dt.datetime], Awaitable[None]] | None = None,
    ) -> tuple[int, int]:
        return await self._coordination.get().end_session(
            org_id, session_id, reason=reason, attribution=attribution, first_batch=first_batch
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

    async def member_locks(
        self, principal: Principal, member_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, Sequence[Mapping[str, Any]]]:
        if not member_ids:
            return {}
        return await self._coordination.get().member_locks(principal, list(member_ids))

    async def claim_kinds_of_session(self, principal: Principal, session_id: uuid.UUID) -> frozenset[str]:
        held = await self._coordination.get().claims_of_sessions(principal, [session_id])
        return frozenset(str(claim["resource"]["kind"]) for claim in held.get(session_id, []))

    async def claim_ids_of_session(self, principal: Principal, session_id: uuid.UUID) -> list[uuid.UUID]:
        held = await self._coordination.get().claims_of_sessions(principal, [session_id])
        return sorted(decode(str(claim["id"]), "clm") for claim in held.get(session_id, []))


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
        reason: str | None,
        covers_version: int | None,
        acting_session_id: uuid.UUID | None,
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
            reason=reason,
            covers_version=covers_version,
            session_id=acting_session_id,
        )

    async def commits_of_session(self, org_id: uuid.UUID, session_id: uuid.UUID, limit: int = 100) -> list[str]:
        return await self._ledger.get().commits_of_session(org_id, session_id, limit=limit)

    async def step_evidence(self, org_id: uuid.UUID, step_id: uuid.UUID, project_id: uuid.UUID | None) -> StepEvidence:
        return await self._ledger.get().step_evidence(org_id, step_id, project_id)

    async def step_marks(
        self, org_id: uuid.UUID, step_id: uuid.UUID, project_id: uuid.UUID | None
    ) -> list[Mapping[str, Any]]:
        return list(await self._ledger.get().step_marks(org_id, step_id, project_id))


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
        )

    async def open_step_approval_requests(self, org_id: uuid.UUID, step_id: uuid.UUID) -> StepApprovalOpening:
        return await self._inbox.get().open_step_approval_requests(org_id, step_id)

    async def withdraw_step_approval_requests(self, org_id: uuid.UUID, step_id: uuid.UUID, reason: str) -> int:
        return await self._inbox.get().withdraw_step_approval_requests(org_id, step_id, reason)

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
            )


@component
class KnowledgeBriefings(KnowledgeGateway):
    """Lazy, as the ledger's: the briefing reads the session through execution."""

    def __init__(self, knowledge: Provider[KnowledgeApi]) -> None:
        self._knowledge = knowledge

    async def briefing_body(self, principal: Principal, session_id: uuid.UUID) -> Mapping[str, Any]:
        return await self._knowledge.get().briefing_body(principal, session_id)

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
class WorkItems(ItemDirectory):
    """Items by their human ids from work's item directory. Lazy, as the ledger's: work reads execution back."""

    def __init__(self, items: Provider[WorkItemDirectory]) -> None:
        self._items = items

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
