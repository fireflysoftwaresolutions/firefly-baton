"""The work context's ports bound to the contexts that answer them.

Identity answers ``Directory``, coordination ``ItemLocks``, the inbox ``Inbox`` and the ledger ``MergeEvidence``,
``SpentTime`` and ``PlanApprovals`` as they are; execution's session facts give a session's branch. The ledger and
execution read work through their own bindings, so they are looked up when first used (``Provider``).
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from pyfly.container import Provider, bean, component, configuration

from baton_server.coordination.application.api import CoordinationApi
from baton_server.execution.application.api import ExecutionApi
from baton_server.identity.application.api import IdentityApi
from baton_server.inbox.application.api import InboxApi
from baton_server.journal.application.api import AsOf
from baton_server.ledger.application.api import LedgerApi
from baton_server.shared.kernel.assignment import Assignment, Holder
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.principal import Principal
from baton_server.work.application.plans import PlanApprovals
from baton_server.work.application.ports import (
    Directory,
    DoneRequirements,
    Inbox,
    ItemLocks,
    ItemProgress,
    MergeEvidence,
    Organizations,
    PlanRuns,
    RunWork,
    Sessions,
    SpentTime,
)


@configuration
class WorkBindings:
    @bean
    def work_directory(self, identity: IdentityApi) -> Directory:
        return identity

    @bean
    def work_organizations(self, identity: IdentityApi) -> Organizations:
        return identity

    @bean
    def work_item_locks(self, coordination: CoordinationApi) -> ItemLocks:
        return coordination

    @bean
    def work_inbox(self, inbox: InboxApi) -> Inbox:
        return inbox


@component
class LedgerMergeEvidence(MergeEvidence):
    def __init__(self, ledger: Provider[LedgerApi]) -> None:
        self._ledger = ledger

    async def record_merge(
        self,
        principal: Principal,
        *,
        project_id: uuid.UUID,
        branch: str,
        merge_commit: str,
        pull_request: str | None,
        item_ids: Sequence[uuid.UUID],
    ) -> Sequence[uuid.UUID]:
        return await self._ledger.get().record_merge(
            principal,
            project_id=project_id,
            branch=branch,
            merge_commit=merge_commit,
            pull_request=pull_request,
            item_ids=item_ids,
        )


@component
class LedgerPlanApprovals(PlanApprovals):
    """A plan's approval recorded in the ledger (R33), which ``plan.approved`` names; an imported approval too."""

    def __init__(self, ledger: Provider[LedgerApi]) -> None:
        self._ledger = ledger

    async def record_plan_approval(
        self, principal: Principal, *, plan_id: uuid.UUID, human_id: str, version: int, project_id: uuid.UUID | None
    ) -> uuid.UUID:
        return await self._ledger.get().record_plan_approval(
            principal, plan_id=plan_id, human_id=human_id, version=version, project_id=project_id
        )


@component
class LedgerSpentTime(SpentTime):
    def __init__(self, ledger: Provider[LedgerApi]) -> None:
        self._ledger = ledger

    async def spent_minutes(
        self, principal: Principal, item_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, int | None]:
        return await self._ledger.get().spent_minutes(principal, item_ids)


@component
class ExecutionSessions(Sessions):
    def __init__(self, execution: Provider[ExecutionApi]) -> None:
        self._execution = execution

    async def session_branch(self, principal: Principal, session_id: uuid.UUID) -> str | None:
        return (await self._execution.get().session_facts(principal, session_id)).branch


@component
class ExecutionDoneRequirements(DoneRequirements):
    """The item template's checks and approvals as execution's single-step procedure decides them (R49.5)."""

    def __init__(self, execution: Provider[ExecutionApi]) -> None:
        self._execution = execution

    async def missing_for_done(
        self,
        org_id: uuid.UUID,
        item_id: uuid.UUID,
        *,
        project_id: uuid.UUID | None,
        template_ref: str,
        requester: uuid.UUID | None,
    ) -> Sequence[str]:
        return await self._execution.get().item_done_needs(
            org_id, item_id, project_id=project_id, template_ref=template_ref, requester=requester
        )


@component
class ExecutionPlanRuns(PlanRuns):
    """A plan's runs and steps through ``ExecutionApi`` (execution reads work, so it is looked up when used)."""

    def __init__(self, execution: Provider[ExecutionApi]) -> None:
        self._execution = execution

    async def plan_steps(self, principal: Principal, plan_id: uuid.UUID, *, moment: AsOf | None = None) -> RunWork:
        return await self._execution.get().plan_steps(principal, plan_id, moment=moment)

    async def move_runs_to_plan(
        self,
        principal: Principal,
        run_ids: Sequence[uuid.UUID],
        plan_id: uuid.UUID | None,
        *,
        reason: TextField,
        within: Collection[uuid.UUID] | None,
        leaving: uuid.UUID | None,
    ) -> Sequence[uuid.UUID]:
        return await self._execution.get().move_runs_to_plan(
            principal, run_ids, plan_id, reason=reason, within=within, leaving=leaving
        )

    async def assign_step_for_distribution(
        self,
        principal: Principal,
        run_id: uuid.UUID,
        step_id: uuid.UUID,
        responsible: Holder | None,
        *,
        reason: TextField | None,
        distribution_id: uuid.UUID,
        confirmed_tool: bool = False,
        session_is_own_chat: bool = False,
        tell: bool = True,
    ) -> Assignment:
        return await self._execution.get().assign_step_for_distribution(
            principal,
            run_id,
            step_id,
            responsible,
            reason=reason,
            distribution_id=distribution_id,
            confirmed_tool=confirmed_tool,
            session_is_own_chat=session_is_own_chat,
            tell=tell,
        )


@component
class ExecutionLedgerProgress(ItemProgress):
    """A card's steps from execution and its marks from the ledger (both read work, so they are looked up when
    used)."""

    def __init__(self, execution: Provider[ExecutionApi], ledger: Provider[LedgerApi]) -> None:
        self._execution = execution
        self._ledger = ledger

    async def item_steps(
        self, org_id: uuid.UUID, item_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, tuple[int, int]]:
        return await self._execution.get().item_steps(org_id, item_ids)

    async def item_marks(
        self, org_id: uuid.UUID, item_ids: Collection[uuid.UUID], visible_projects: frozenset[uuid.UUID]
    ) -> Mapping[uuid.UUID, Sequence[Mapping[str, Any]]]:
        return await self._ledger.get().item_marks(org_id, item_ids, visible_projects)
