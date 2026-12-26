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
from collections.abc import Collection, Iterable, Sequence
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
    LEAD,
    NO_OPEN_CLAIMS,
    REQUESTER,
    RESULTS_PRESENT,
    STEP_CLOSED,
    CheckFact,
    Criterion,
    Procedure,
    ResultFact,
    StepDefinition,
    StepFacts,
    TemplateRequirements,
    approval_needs,
    approvals_counted,
    approvals_missing,
    done_needs,
)
from baton_server.execution.domain.work import ProgressRun, Step
from baton_server.ledger.application.api import EvidenceApproval
from baton_server.shared.kernel.errors import Forbidden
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
            forward=await self._forward(run, criteria),
        )

    async def _forward(self, run: ProgressRun, criteria: Iterable[Criterion]) -> tuple[tuple[str, str], ...]:
        """The forward outcome of each step a ``step_closed`` criterion names without an outcome (D957)."""
        keys = dict.fromkeys(str(c.get("step")) for c in criteria if c.type == STEP_CLOSED and not c.get("outcome"))
        procedure = await self.of(run) if keys else None
        if procedure is None:
            return ()
        named = ((key, procedure.step(key)) for key in keys)
        return tuple((key, found.forward) for key, found in named if found is not None)

    async def _approvals_by_role(
        self, run: ProgressRun, definition: StepDefinition, approvers: frozenset[uuid.UUID]
    ) -> tuple[tuple[str, int], ...]:
        """For each role the step's approvals name, how many of ``approvers`` count toward it, each toward one role
        it holds now (D859, ``holders``)."""
        held: dict[uuid.UUID, set[str]] = {member: set() for member in approvers}
        if approvers:
            for approval in definition.approvals:
                for member in await self.holders(run, approval.role, approvers):
                    held[member].add(approval.role)
        return approvals_counted(definition.approvals, held)

    async def holders(self, run: ProgressRun, role: str, among: Collection[uuid.UUID]) -> frozenset[uuid.UUID]:
        """Who of ``among`` holds ``role`` now, as the inbox asks them (D848): the run's starter holds ``requester``,
        the leads of the project's owning team ``lead`` (D881), and the members with at least a project role on the
        run's project that role."""
        return await self._holders(run.org_id, run.project_id, run.owner_member_id, role, among)

    async def _holders(
        self,
        org_id: uuid.UUID,
        project_id: uuid.UUID | None,
        requester: uuid.UUID | None,
        role: str,
        among: Collection[uuid.UUID],
    ) -> frozenset[uuid.UUID]:
        if role == REQUESTER:
            return frozenset(among) & ({requester} if requester is not None else set[uuid.UUID]())
        if project_id is None:
            return frozenset()
        if role == LEAD:
            return await self._projects.leads_of(org_id, project_id, among=among)
        return await self._projects.members_with_role(org_id, project_id, ProjectRole(role), among=among)

    async def item_needs(
        self,
        org_id: uuid.UUID,
        item_id: uuid.UUID,
        *,
        project_id: uuid.UUID | None,
        template_ref: str,
        requester: uuid.UUID | None,
    ) -> list[str]:
        """What an item still needs before it is done (R41.4, R49.5), as the single-step procedure's gate names it:
        its template's required checks passed by someone independent on its live results, then its required approvals
        by role, each approver counted toward one role it holds now (D859). An item's approval is an approval of one of
        its live results given after that result's newest rejection; ``requester`` is the member who asked for the
        work, the item's creator."""
        template = self._templates.get((org_id, template_ref))
        if template is None:
            template = self._keep(
                self._templates, (org_id, template_ref), await self._registry.item_template(org_id, template_ref)
            )
        if not (template.checks or template.approvals):
            return []
        evidence = await self._ledger.item_evidence(org_id, item_id, project_id)
        by_result: dict[uuid.UUID | None, list[EvidenceApproval]] = {}
        for approval in evidence.approvals:
            by_result.setdefault(approval.result_id, []).append(approval)
        approvers = frozenset(member for given in by_result.values() for member in approvals_given(given, None))
        held: dict[uuid.UUID, set[str]] = {member: set() for member in approvers}
        if approvers:
            for approval in template.approvals:
                for member in await self._holders(org_id, project_id, requester, approval.role, approvers):
                    held[member].add(approval.role)
        facts = StepFacts(
            results=tuple(ResultFact(r.id, r.kind, r.state) for r in evidence.results),
            checks=tuple(CheckFact(c.id, c.kind, c.result_id, c.passed, c.independent) for c in evidence.checks),
            approvals=approvals_counted(template.approvals, held),
            approvers=approvers,
        )
        return [need.detail for need in done_needs(template, facts)]

    async def require_approver(
        self, run: ProgressRun, step: Step, definition: StepDefinition, member: uuid.UUID | None
    ) -> None:
        """403 ``forbidden``, before anything is recorded, naming in ``missing`` the approvals the step still needs
        when ``member``'s approval would count toward none of them (D858): they hold none of their roles, or their
        approval counts already, and an approval meets one role only (D859, D861). approveStep and an answer in the
        inbox make this one check."""
        facts = await self.facts(run, step, definition)
        roles = [role for role, missing in approvals_missing(definition, facts) if missing > 0]
        if not roles:
            return
        missing = [need.detail for need in approval_needs(definition, facts)]
        listed = " and ".join(missing)
        if member is not None and member in facts.approvers:
            raise Forbidden(
                f"Your approval of step {step.number} counts already; it still needs {listed} from another member.",
                extensions={"missing": missing},
            )
        if member is not None:
            for role in roles:
                if await self.holders(run, role, [member]):
                    return
        raise Forbidden(
            f"Step {step.number} still needs {listed}, which you cannot give.", extensions={"missing": missing}
        )
