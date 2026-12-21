"""The work context's ports bound to the contexts that answer them.

Identity answers ``Directory``, coordination ``ItemLocks``, the inbox ``Inbox`` and the ledger ``MergeEvidence`` and
``SpentTime`` as they are; execution's session facts give a session's branch. The ledger and execution read work
through their own bindings, so they are looked up when first used (``Provider``).
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping, Sequence

from pyfly.container import Provider, bean, component, configuration

from baton_server.coordination.application.api import CoordinationApi
from baton_server.execution.application.api import ExecutionApi
from baton_server.identity.application.api import IdentityApi
from baton_server.inbox.application.api import InboxApi
from baton_server.ledger.application.api import LedgerApi
from baton_server.shared.kernel.assignment import Assignment, Holder
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.principal import Principal
from baton_server.work.application.ports import (
    Directory,
    Inbox,
    ItemLocks,
    MergeEvidence,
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
class ExecutionPlanRuns(PlanRuns):
    """A plan's runs and steps through ``ExecutionApi`` (execution reads work, so it is looked up when used)."""

    def __init__(self, execution: Provider[ExecutionApi]) -> None:
        self._execution = execution

    async def plan_steps(self, principal: Principal, plan_id: uuid.UUID) -> RunWork:
        return await self._execution.get().plan_steps(principal, plan_id)

    async def move_runs_to_plan(
        self, principal: Principal, run_ids: Sequence[uuid.UUID], plan_id: uuid.UUID | None, *, reason: TextField
    ) -> Sequence[uuid.UUID]:
        return await self._execution.get().move_runs_to_plan(principal, run_ids, plan_id, reason=reason)

    async def assign_step_for_distribution(
        self,
        principal: Principal,
        run_id: uuid.UUID,
        step_id: uuid.UUID,
        responsible: Holder | None,
        *,
        reason: TextField | None,
        distribution_id: uuid.UUID,
    ) -> Assignment:
        return await self._execution.get().assign_step_for_distribution(
            principal, run_id, step_id, responsible, reason=reason, distribution_id=distribution_id
        )
