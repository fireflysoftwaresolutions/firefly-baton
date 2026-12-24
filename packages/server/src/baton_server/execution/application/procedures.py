"""A playbook run's pinned procedure and the stored facts its criteria are decided from (ADR 0034).

``Procedures`` reads the version a run pins from the registry and the template version of the item the run serves
(a reference never changes, so each replica keeps the versions it read, ADR 0038), joins the template's requirements
into the steps where they can hold (decision 4, D760), and reads a step's facts from the ledger (its results, the
checks on them, its approvals and uncited findings) and coordination (the kinds of the claims its session holds). The
domain's ``execution.domain.procedures`` decides what the step still needs from them.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from typing import Final

from pyfly.container import service

from baton_server.execution.application.ports import (
    CoordinationGateway,
    ItemDirectory,
    LedgerGateway,
    PlaybookRegistry,
    ProjectResolver,
)
from baton_server.execution.domain.procedures import (
    NO_OPEN_CLAIMS,
    REQUESTER,
    RESULTS_PRESENT,
    CheckFact,
    Procedure,
    ResultFact,
    StepDefinition,
    StepFacts,
    TemplateRequirements,
    approvals_counted,
)
from baton_server.execution.domain.work import ProgressRun, Step
from baton_server.ledger.application.api import EvidenceApproval
from baton_server.shared.kernel.principal import Principal, ProjectRole

CACHED_VERSIONS: Final = 256
APPROVED: Final = "approved"
REJECTED: Final = "rejected"


def approvals_given(approvals: Sequence[EvidenceApproval], since: dt.datetime | None) -> frozenset[uuid.UUID]:
    """The members whose approvals count now: given since the step last started, after its newest rejection
    (approvals come newest first). An approval no member gave holds no role, so it counts toward none (D848)."""
    members: set[uuid.UUID] = set()
    for approval in approvals:
        if since is not None and approval.at < since:
            break
        if approval.verdict == REJECTED:
            break
        if approval.verdict == APPROVED and approval.member_id is not None:
            members.add(approval.member_id)
    return frozenset(members)


@service
class Procedures:
    def __init__(
        self,
        registry: PlaybookRegistry,
        ledger: LedgerGateway,
        coordination: CoordinationGateway,
        items: ItemDirectory,
        projects: ProjectResolver,
    ) -> None:
        self._registry = registry
        self._ledger = ledger
        self._coordination = coordination
        self._items = items
        self._projects = projects
        self._versions: dict[tuple[uuid.UUID, str], Procedure] = {}
        self._templates: dict[tuple[uuid.UUID, str], TemplateRequirements] = {}
        self._joined: dict[tuple[uuid.UUID, str, str], Procedure] = {}

    def _keep[K, V](self, cache: dict[K, V], key: K, value: V) -> V:
        if len(cache) >= CACHED_VERSIONS:
            cache.clear()
        cache[key] = value
        return value

    async def pinned(self, run: ProgressRun) -> Procedure | None:
        """The version the run is pinned to, withdrawn or not (D114), as the playbook states it; None for a run
        without a playbook. Its transitions are the run's; what its steps need is ``of``'s."""
        if run.playbook_ref is None:
            return None
        key = (run.org_id, run.playbook_ref)
        found = self._versions.get(key)
        return found or self._keep(self._versions, key, await self._registry.pinned(run.org_id, run.playbook_ref))

    async def of(self, run: ProgressRun) -> Procedure | None:
        """The pinned version with the requirements of the template the run's item follows now joined into its steps
        (D760); the version as it is for a run that serves no item or an item without a template."""
        procedure = await self.pinned(run)
        if procedure is None or run.item_id is None:
            return procedure
        template_ref = (await self._items.template_refs(run.org_id, [run.item_id])).get(run.item_id)
        if template_ref is None:
            return procedure
        key = (run.org_id, procedure.ref, template_ref)
        found = self._joined.get(key)
        if found is None:
            template = self._templates.get((run.org_id, template_ref))
            if template is None:
                template = self._keep(
                    self._templates,
                    (run.org_id, template_ref),
                    await self._registry.item_template(run.org_id, template_ref),
                )
            found = self._keep(self._joined, key, procedure.joined(template))
        return found

    async def definition(self, run: ProgressRun, step: Step) -> StepDefinition | None:
        """The playbook step a run step instantiates, with what the item's template adds to it; None for a step
        without one."""
        if step.definition_key is None:
            return None
        procedure = await self.of(run)
        return procedure.step(step.definition_key) if procedure is not None else None

    async def facts(
        self, run: ProgressRun, step: Step, definition: StepDefinition, *, principal: Principal | None = None
    ) -> StepFacts:
        """The step's facts: its evidence in the ledger, the results of the steps its ``results_present`` criteria
        name, and, when a principal reads them and a criterion asks, the kinds of the claims its session holds."""
        evidence = await self._ledger.step_evidence(run.org_id, step.id, run.project_id)
        criteria = (*definition.entry, *definition.exit)
        earlier: list[tuple[str, tuple[ResultFact, ...]]] = []
        for key in dict.fromkeys(
            str(c.get("from_step")) for c in criteria if c.type == RESULTS_PRESENT and c.get("from_step")
        ):
            found: list[ResultFact] = []
            for other in run.steps:
                if other.definition_key == key:
                    other_evidence = await self._ledger.step_evidence(run.org_id, other.id, run.project_id)
                    found += [ResultFact(r.id, r.kind, r.state) for r in other_evidence.results]
            earlier.append((key, tuple(found)))
        kinds: frozenset[str] = frozenset()
        if principal is not None and step.session_id is not None and any(c.type == NO_OPEN_CLAIMS for c in criteria):
            kinds = await self._coordination.claim_kinds_of_session(principal, step.session_id)
        approvers = approvals_given(evidence.approvals, step.started_at)
        return StepFacts(
            results=tuple(ResultFact(r.id, r.kind, r.state) for r in evidence.results),
            checks=tuple(CheckFact(c.id, c.kind, c.result_id, c.passed, c.independent) for c in evidence.checks),
            approvals=await self._approvals_by_role(run, definition, approvers),
            approvers=approvers,
            open_claim_kinds=kinds,
            uncited_findings=evidence.uncited_findings,
            earlier=tuple(earlier),
        )

    async def _approvals_by_role(
        self, run: ProgressRun, definition: StepDefinition, approvers: frozenset[uuid.UUID]
    ) -> tuple[tuple[str, int], ...]:
        """For each role the step's approvals name, how many of ``approvers`` count toward it, each toward one role
        it holds now (D859): the run's starter holds ``requester``, the members with at least a project role on the
        run's project hold that role, as the inbox asks them (D848)."""
        held: dict[uuid.UUID, set[str]] = {member: set() for member in approvers}
        for approval in definition.approvals:
            if not approvers:
                holders: frozenset[uuid.UUID] = frozenset()
            elif approval.role == REQUESTER:
                holders = approvers & {run.owner_member_id}
            elif run.project_id is None:
                holders = frozenset()
            else:
                holders = await self._projects.members_with_role(
                    run.org_id, run.project_id, ProjectRole(approval.role), among=approvers
                )
            for member in holders:
                held[member].add(approval.role)
        return approvals_counted(definition.approvals, held)
