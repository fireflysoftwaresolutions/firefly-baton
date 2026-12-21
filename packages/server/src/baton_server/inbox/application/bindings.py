"""The inbox's ports bound to the contexts that answer them: identity answers ``Directory`` as it is, and the ledger
records a run step's approval (``StepLedger``), looked up when first used because the ledger reads the inbox's
neighbours. ``StepApprovalFacts`` is answered by the execution context's playbook runs, which bind it."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from pyfly.container import Provider, bean, component, configuration

from baton_server.identity.application.api import IdentityApi
from baton_server.inbox.application.ports import Directory, StepLedger
from baton_server.ledger.application.api import EvidenceKind, LedgerApi, Verdict
from baton_server.shared.kernel.principal import Principal


@configuration
class InboxBindings:
    @bean
    def inbox_directory(self, identity: IdentityApi) -> Directory:
        return identity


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
        )

    async def step_producers(
        self, org_id: uuid.UUID, step_id: uuid.UUID, project_id: uuid.UUID | None
    ) -> tuple[frozenset[uuid.UUID], frozenset[uuid.UUID]]:
        return await self._ledger.get().step_producers(org_id, step_id, project_id)
