"""The inbox's ports bound to the contexts that answer them: identity answers ``Directory`` as it is, the ledger
records a run step's approval (``StepLedger``) and answers the marks of steps (``StepMarks``), looked up when first
used because the ledger reads the inbox's neighbours, the execution context answers each step's run (``StepRuns``),
looked up when first used because it builds on the inbox, and the work context counts a requester's load with identity's
capacity (``RequesterLoads``), looked up when first used because the work context builds on the inbox.
``StepApprovalFacts`` is answered by the execution context's playbook runs, which bind it."""

from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from pyfly.container import Provider, bean, component, configuration

from baton_server.execution.application.api import ExecutionApi
from baton_server.identity.application.api import IdentityApi
from baton_server.inbox.application.ports import (
    Directory,
    PersonLoad,
    RequesterLoads,
    StepLedger,
    StepMarks,
    StepRuns,
)
from baton_server.ledger.application.api import EvidenceKind, LedgerApi, Verdict
from baton_server.shared.kernel.principal import Principal
from baton_server.work.application.api import WorkApi


@configuration
class InboxBindings:
    @bean
    def inbox_directory(self, identity: IdentityApi) -> Directory:
        return identity


@component
class WorkRequesterLoads(RequesterLoads):
    def __init__(self, work: Provider[WorkApi], identity: IdentityApi) -> None:
        self._work = work
        self._identity = identity

    async def loads(self, reader: Principal, member_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, PersonLoad]:
        """Each active person's open items and steps over the projects the reader may see, and their capacity; a
        person with nothing open has a load of 0."""
        if not member_ids:
            return {}
        facts = await self._identity.work_facts(reader.org_id, member_ids)
        counts = await self._work.get().load(reader, list(facts)) if facts else {}
        return {
            member: PersonLoad(counts[member].open if member in counts else 0, fact.capacity)
            for member, fact in facts.items()
        }


@component
class LedgerStepMarks(StepMarks):
    """``Step.marks`` from the ledger, looked up when first used because the ledger reads the inbox's neighbours."""

    def __init__(self, ledger: Provider[LedgerApi]) -> None:
        self._ledger = ledger

    async def steps_marks(
        self, org_id: uuid.UUID, steps: Mapping[uuid.UUID, uuid.UUID | None]
    ) -> Mapping[uuid.UUID, list[dict[str, Any]]]:
        return await self._ledger.get().steps_marks(org_id, steps)


@component
class ExecutionStepRuns(StepRuns):
    """Each step's run from the execution context, looked up when first used because the execution context builds on
    the inbox."""

    def __init__(self, execution: Provider[ExecutionApi]) -> None:
        self._execution = execution

    async def step_runs(self, org_id: uuid.UUID, step_ids: Collection[uuid.UUID]) -> Mapping[uuid.UUID, uuid.UUID]:
        return await self._execution.get().step_runs(org_id, step_ids)


@component
class LedgerStepApprovals(StepLedger):
    def __init__(self, ledger: Provider[LedgerApi]) -> None:
        self._ledger = ledger

    async def approve_step(
        self,
        principal: Principal,
        *,
        step_id: uuid.UUID,
        run_id: uuid.UUID,
        project_id: uuid.UUID | None,
        kind_of_work: str | None,
        producer_member_id: uuid.UUID | None,
        producer_session_id: uuid.UUID | None,
        verdict: Verdict,
        evidence: Sequence[uuid.UUID],
        reason: str | None,
        covers_version: int | None,
        session_id: uuid.UUID | None,
        evidence_kind: EvidenceKind,
        requires_checks: bool | None,
        as_person: bool,
        required_checks: Sequence[str] = (),
    ) -> Mapping[str, Any]:
        return await self._ledger.get().approve_step(
            principal,
            step_id=step_id,
            run_id=run_id,
            project_id=project_id,
            kind_of_work=kind_of_work,
            producer_member_id=producer_member_id,
            producer_session_id=producer_session_id,
            verdict=verdict,
            evidence=evidence,
            reason=reason,
            covers_version=covers_version,
            session_id=session_id,
            evidence_kind=evidence_kind,
            requires_checks=requires_checks,
            as_person=as_person,
            required_checks=required_checks,
        )

    async def step_producers(
        self, org_id: uuid.UUID, step_id: uuid.UUID, project_id: uuid.UUID | None
    ) -> tuple[frozenset[uuid.UUID], frozenset[uuid.UUID]]:
        return await self._ledger.get().step_producers(org_id, step_id, project_id)

    async def approver_inputs(
        self, reader: Principal, step_id: uuid.UUID, project_id: uuid.UUID | None, member_id: uuid.UUID
    ) -> Mapping[str, Any] | None:
        return await self._ledger.get().approver_inputs(reader, step_id, project_id, member_id)
