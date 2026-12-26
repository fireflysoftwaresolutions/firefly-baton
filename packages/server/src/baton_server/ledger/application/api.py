"""The ledger's published interface (layout.md rule 3), in the caller's unit of work.

Work records a reported merge's results, reads the time spent on items and records plan approvals through it; the
knowledge context reads results for the team views; the execution context records step approvals and the trace
edges of its facts; the hook endpoints record commits seen by the git hooks and every session event's interval.
The types callers need come with it, so no context imports the ledger's domain.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from pyfly.container import service

from baton_protocol.ids import decode, encode, is_typeid
from baton_server.journal.application.api import AsOf
from baton_server.ledger.application.accounting import AccountingService
from baton_server.ledger.application.bodies import LedgerBodies, approval_body, approver_inputs_body, mark_body
from baton_server.ledger.application.commands import RecordResult
from baton_server.ledger.application.ports import (
    ApprovalRepository,
    TraceEdge,
    TraceGraph,
)
from baton_server.ledger.application.pushed import PushedCommits
from baton_server.ledger.application.results import ResultService, acts_as_person
from baton_server.ledger.application.views import (
    Contribution,
    EvidenceApproval,
    EvidenceCheck,
    EvidenceResult,
    ResultView,
    StepEvidence,
)
from baton_server.ledger.domain.accounting import WorkContext
from baton_server.ledger.domain.approvals import (
    ApprovalRules,
    EvidenceKind,
    Producer,
    TargetKind,
    Verdict,
    self_approved,
)
from baton_server.ledger.domain.refs import NodeRef, NodeType, Relation, check_edge
from baton_server.ledger.domain.results import HeldClaim, ResultDetails
from baton_server.ledger.domain.titles import check_parts, result_parts, result_words
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import ValidationFailed
from baton_server.shared.kernel.events import TextField
from baton_server.shared.kernel.ids import uuid7
from baton_server.shared.kernel.principal import Principal
from baton_server.shared.kernel.references import References

__all__ = [
    "ApprovalRules",
    "Contribution",
    "EvidenceApproval",
    "EvidenceCheck",
    "EvidenceKind",
    "EvidenceResult",
    "HeldClaim",
    "LedgerApi",
    "NodeRef",
    "NodeType",
    "Producer",
    "Relation",
    "ResultDetails",
    "ResultView",
    "StepEvidence",
    "TargetKind",
    "Verdict",
    "WorkContext",
    "approval_evidence",
]


def approval_evidence(values: Sequence[str]) -> tuple[EvidenceKind, tuple[uuid.UUID, ...]]:
    """An approval's evidence as approveStep and an answered step approval request take it: checks (``chk_``), or
    results (``res_``) where the step requires no check (D124), one kind per approval, decoded in the order given;
    anything else answers 422 at ``/evidence``. Both read it here, so their answers cannot drift apart."""
    for prefix, kind in (("chk", EvidenceKind.CHECK), ("res", EvidenceKind.RESULT)):
        if all(is_typeid(value, prefix) for value in values):
            return kind, tuple(decode(value, prefix) for value in values)
    raise ValidationFailed(
        "An approval names checks, or results where the step requires no check, never both.",
        errors=[("/evidence", "one kind of evidence")],
    )


@service
class LedgerApi:
    def __init__(
        self,
        results: ResultService,
        accounting: AccountingService,
        graph: TraceGraph,
        clock: DatabaseClock,
        bodies: LedgerBodies,
        approvals: ApprovalRepository | None = None,
        references: References | None = None,
        pushed: PushedCommits | None = None,
    ) -> None:
        """``approvals`` and ``references`` answer ``step_approvals`` (the Run view's steps); ``pushed`` queues the
        commits a push names."""
        self._results = results
        self._accounting = accounting
        self._graph = graph
        self._clock = clock
        self._bodies = bodies
        self._approvals = approvals
        self._references = references
        self._pushed = pushed

    # -- results -------------------------------------------------------------------------------------------------

    async def record_result(self, command: RecordResult) -> ResultView:
        """A result the hook endpoints observed (a commit from the git hooks), as ``recordResult`` records it."""
        return await self._results.record_result(command)

    async def queue_pushed_commits(
        self, principal: Principal, *, project_id: uuid.UUID, source_id: uuid.UUID, branch: str, shas: Sequence[str]
    ) -> int:
        """The commits a ``push.intent`` batch names, queued unless a live commit result or the queue has them, and
        recorded by ``PushedCommitRecorder`` shortly after as the caller's unattributed commit results
        (contracts/hooks.md "Pushed commits"). Answers how many were queued."""
        if self._pushed is None:
            raise RuntimeError("the ledger was built without its pushed commit queue")
        return await self._pushed.queue(principal, project_id=project_id, source_id=source_id, branch=branch, shas=shas)

    async def record_merge(
        self,
        principal: Principal,
        *,
        project_id: uuid.UUID,
        branch: str,
        merge_commit: str,
        pull_request: str | None,
        item_ids: Sequence[uuid.UUID],
    ) -> list[uuid.UUID]:
        """Work's ``MergeEvidence``: the results of a reported merge, part of every item it closes (R24.7)."""
        return await self._results.record_merge(
            principal,
            project_id=project_id,
            branch=branch,
            merge_commit=merge_commit,
            pull_request=pull_request,
            item_ids=item_ids,
        )

    async def results_since(
        self,
        principal: Principal,
        since: dt.datetime,
        project_ids: Collection[uuid.UUID],
        member_id: uuid.UUID | None,
        *,
        member_ids: Collection[uuid.UUID] | None = None,
        moment: AsOf | None = None,
    ) -> list[Contribution]:
        """The results recorded since ``since`` (as of ``moment``, those recorded by then) for the reports; with
        ``member_ids``, only those members' (a team's), read before the cap."""
        return await self._results.results_since(
            principal, since, project_ids, member_id, member_ids=member_ids, moment=moment
        )

    async def result_words(self, org_id: uuid.UUID, result_id: uuid.UUID) -> tuple[str, uuid.UUID | None] | None:
        """A result as baton's own texts name it, its kind then its title (``commit 3cff637466e3``), and its project;
        None for an id that names no result. A name, never text to show as it is: it reaches agents only through
        ``sanitize_inline()`` in a fixed slot."""
        found = await self._results.named(org_id, result_id)
        if found is None:
            return None
        label, project_id = found
        return result_words(label), project_id

    async def result_name(
        self, org_id: uuid.UUID, result_id: uuid.UUID
    ) -> tuple[str, str | None, uuid.UUID | None] | None:
        """``result_words`` with the title a person or an agent chose apart: baton's words (``report ``), that title
        (``EU pricing.docx``; None when baton's words name the result whole, ``commit 3cff637466e3``), and its
        project; None for an id that names no result. Names, never text to show as it is: they reach agents only
        through ``sanitize_inline()`` in a fixed slot."""
        found = await self._results.named(org_id, result_id)
        if found is None:
            return None
        label, project_id = found
        return *result_parts(label), project_id

    async def check_names(
        self, org_id: uuid.UUID, check_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, tuple[str, str | None, uuid.UUID | None]]:
        """Each check as baton's own texts name it, its kind and outcome on the result it checks, with that result's
        title a person or an agent chose apart (``tests passed on report `` and ``EU pricing.docx``; ``tests passed
        on commit 3cff637466e3`` and None), and that result's project; never its command. Ids that name no check are
        absent. Names, never text to show as it is: they reach agents only through ``sanitize_inline()`` in a fixed
        slot."""
        found = await self._results.named_checks(org_id, check_ids)
        return {
            check_id: (*check_parts(check.kind, check.outcome.value, label), project_id)
            for check_id, (check, label, project_id) in found.items()
        }

    async def commit_coverage(
        self,
        principal: Principal,
        since: dt.datetime,
        project_ids: Collection[uuid.UUID],
        *,
        moment: AsOf | None = None,
    ) -> tuple[int, int]:
        """The journal coverage metric (R13.7, R34.5, ADR 0057): the live commits recorded since a time in the projects
        the caller may see, and those a session made; as of ``moment``, those recorded by then."""
        return await self._results.commit_coverage(principal, since, project_ids, moment=moment)

    async def latest_commits(
        self, org_id: uuid.UUID, project_id: uuid.UUID, limit: int, *, moment: AsOf | None = None
    ) -> list[str]:
        """The SHAs of the project's latest commit results; as of ``moment``, of those recorded by then."""
        return await self._results.latest_commits(org_id, project_id, limit, moment=moment)

    # -- approvals -----------------------------------------------------------------------------------------------

    def check_approver(self, principal: Principal, producer: Producer, rules: ApprovalRules) -> bool:
        """R33.6 and R33.8 for a step's approval: 403 when the caller may not approve; True for the one-member
        organization's labeled self-approval."""
        approver = principal.attribution()
        return self_approved(approver, producer, rules, as_person=acts_as_person(principal, approver))

    async def record_plan_approval(
        self, principal: Principal, *, plan_id: uuid.UUID, human_id: str, version: int, project_id: uuid.UUID | None
    ) -> uuid.UUID:
        """Work's ``PlanApprovals``: the approval ``plan.approved`` names (the plan decided who may approve it)."""
        approval = await self._results.record_approval(
            principal,
            target_kind=TargetKind.PLAN,
            target_id=plan_id,
            target_ref=NodeRef.plan(human_id),
            project_id=project_id,
            covers_version=version,
        )
        return approval.id

    async def record_approval(
        self,
        principal: Principal,
        *,
        target_kind: TargetKind,
        target_id: uuid.UUID,
        target_ref: NodeRef,
        project_id: uuid.UUID | None,
        verdict: Verdict = Verdict.APPROVED,
        covers_version: int | None = None,
        reason: TextField | None = None,
        self_approved_single_member: bool = False,
    ) -> uuid.UUID:
        """A step's approval or rejection after ``check_approver`` (execution's ``approveStep``)."""
        approval = await self._results.record_approval(
            principal,
            target_kind=target_kind,
            target_id=target_id,
            target_ref=target_ref,
            project_id=project_id,
            verdict=verdict,
            covers_version=covers_version,
            reason=reason,
            self_approved_single_member=self_approved_single_member,
        )
        return approval.id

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
        verdict: Verdict = Verdict.APPROVED,
        evidence: Sequence[uuid.UUID] = (),
        reason: str | None = None,
        covers_version: int | None = None,
        session_id: uuid.UUID | None = None,
        evidence_kind: EvidenceKind = EvidenceKind.CHECK,
        requires_checks: bool | None = None,
        as_person: bool = False,
        required_checks: Sequence[str] = (),
    ) -> dict[str, Any]:
        """``approveStep`` and an answered step approval request, in the caller's unit: the ledger's approval rules
        with the step's kind of work, ``approval.recorded``, and the contract's ``Approval`` body. The member a
        caller names as producer answers 403 ``self-approval``; a producer of the step's own results or checks, or
        their session, 409 ``self-approval`` (D127). ``evidence`` is checks, or with ``evidence_kind`` result the
        step's results where ``requires_checks`` is False (D124), and names a check of a kind ``required_checks``
        lists, when it lists any (R37.10); ``as_person`` counts a host-confirmed chat answer as the person's.
        ``run_id`` names the run the step belongs to."""
        view = await self._results.approve_step(
            principal,
            step_id=step_id,
            project_id=project_id,
            kind_of_work=kind_of_work,
            producer=Producer(producer_member_id, producer_session_id),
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
        return await self._bodies.approval(view)

    async def step_producers(
        self, org_id: uuid.UUID, step_id: uuid.UUID, project_id: uuid.UUID | None
    ) -> tuple[frozenset[uuid.UUID], frozenset[uuid.UUID]]:
        """The members and sessions that produced a step's live results or the checks on them: they never approve
        the step (R33.6, D127), so its approval requests are not sent to them."""
        results, checks = await self._results.step_producers(org_id, step_id, project_id)
        members = {r.member_id for r in results} | {c.ran_by_member_id for c in checks}
        sessions = {r.session_id for r in results} | {c.ran_by_session_id for c in checks}
        return frozenset(m for m in members if m is not None), frozenset(s for s in sessions if s is not None)

    async def step_evidence(self, org_id: uuid.UUID, step_id: uuid.UUID, project_id: uuid.UUID | None) -> StepEvidence:
        """What a run step's playbook criteria are decided from (ADR 0034 decision 4): its live results in its run's
        project, the checks on them with whether each passed independently, its approvals newest first, and how many
        of its findings lack a citation whose latest fact check passed."""
        return await self._results.step_evidence(org_id, step_id, project_id)

    async def item_evidence(self, org_id: uuid.UUID, item_id: uuid.UUID, project_id: uuid.UUID | None) -> StepEvidence:
        """What an item's done is decided from (R41.4, R49.5): its live results in its project, the checks on them,
        and the approvals and rejections of each, newest first."""
        return await self._results.item_evidence(org_id, item_id, project_id)

    async def step_approvals(
        self, org_id: uuid.UUID, step_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, list[dict[str, Any]]]:
        """``Step.approvals`` of a run's steps (the console's Run view, D94): each step's approvals and rejections as
        the contract's ``Approval`` bodies, oldest first, in one read of the approvals and one reference book for all
        of them; [] for a step nobody answered."""
        if self._approvals is None or self._references is None:
            raise RuntimeError("the ledger was built without the approvals of steps")
        wanted = list(dict.fromkeys(step_ids))
        found = await self._approvals.for_targets(org_id, TargetKind.STEP, wanted) if wanted else {}
        every = [approval for approvals in found.values() for approval in approvals]
        authors = [a.reason.author_member_id for a in every if a.reason is not None and a.reason.author_member_id]
        book = await self._references.book(org_id, attributions=[a.approver for a in every], members=authors)
        labels = await self._results.approval_labels(org_id, every)
        return {
            step: [
                approval_body(approval, encode("stp", step), book, labels) for approval in reversed(found.get(step, []))
            ]
            for step in wanted
        }

    async def step_marks(
        self, org_id: uuid.UUID, step_id: uuid.UUID, project_id: uuid.UUID | None
    ) -> list[dict[str, Any]]:
        """``Step.marks`` as the contract's ``ResultMark`` bodies (OQ-81, ADR 0043 decision 10): computed when read
        from the results the step produced and what they were derived from."""
        return [mark_body(mark) for mark in await self._results.step_marks(org_id, step_id, project_id)]

    async def approver_inputs(
        self, reader: Principal, step_id: uuid.UUID, project_id: uuid.UUID | None, member_id: uuid.UUID
    ) -> dict[str, Any] | None:
        """``ApproverInputs`` without its ``member``, for the member a step approval request is addressed to: what the
        step uses that they wrote and what it approves that they produced, computed when read (R37.9, R44.7). None
        when ``reader``, who reads the request, cannot see the run's project now."""
        found = await self._results.approver_inputs(reader, step_id, project_id, member_id)
        return approver_inputs_body(found) if found is not None else None

    async def steps_marks(
        self, org_id: uuid.UUID, steps: Mapping[uuid.UUID, uuid.UUID | None]
    ) -> dict[uuid.UUID, list[dict[str, Any]]]:
        """``Step.marks`` of many run steps (each step with its run's project), as ``step_marks`` answers each, read
        at once: the inbox's approval items of a page carry them (``InboxItem.marks``)."""
        found = await self._results.steps_marks(org_id, steps)
        return {step: [mark_body(mark) for mark in marks] for step, marks in found.items()}

    async def item_marks(
        self, org_id: uuid.UUID, item_ids: Collection[uuid.UUID], visible_projects: frozenset[uuid.UUID]
    ) -> dict[uuid.UUID, list[dict[str, Any]]]:
        """``BoardCard.marks`` as the contract's ``ResultMark`` bodies, for every item of a board page in one read:
        the marks of each item's live results and of what they were derived from, each once; [] for an item
        without any."""
        found = await self._results.item_marks(org_id, item_ids, visible_projects)
        return {item: [mark_body(mark) for mark in marks] for item, marks in found.items()}

    async def commits_of_session(self, org_id: uuid.UUID, session_id: uuid.UUID, limit: int = 100) -> list[str]:
        """The SHAs of the session's live commit results, oldest first (the session log line, R27.1)."""
        return await self._results.commits_of_session(org_id, session_id, limit)

    # -- trace ---------------------------------------------------------------------------------------------------

    async def link(
        self,
        org_id: uuid.UUID,
        *,
        entry_id: uuid.UUID,
        project_id: uuid.UUID | None,
        edges: Sequence[tuple[NodeRef, Relation, NodeRef]],
        plan_ref: str | None = None,
    ) -> None:
        """The trace edges of another context's fact, on that fact's journal entry (ADR 0012)."""
        now = await self._clock.now()
        rows: list[TraceEdge] = []
        for from_ref, relation, to_ref in edges:
            check_edge(from_ref, relation, to_ref)
            rows.append(TraceEdge(uuid7(), org_id, from_ref, relation, to_ref, entry_id, now, project_id, plan_ref))
        if rows:
            await self._graph.add(rows)

    # -- accounting ----------------------------------------------------------------------------------------------

    async def record_activity(
        self,
        org_id: uuid.UUID,
        *,
        session_id: uuid.UUID,
        agent_id: uuid.UUID,
        member_id: uuid.UUID | None,
        context: WorkContext,
        at: dt.datetime,
    ) -> None:
        """Every session event of the hook endpoints: extend the session's interval or start the next (R36.1)."""
        await self._accounting.record_activity(
            org_id, session_id=session_id, agent_id=agent_id, member_id=member_id, context=context, at=at
        )

    async def spent_minutes(
        self, principal: Principal, item_ids: Collection[uuid.UUID]
    ) -> Mapping[uuid.UUID, int | None]:
        """Work's ``SpentTime``: each item's active minutes as the reader may see them, whole cells of the time report
        and the reader's own time (ADR 0058); None for "fewer than 3 people" (EC-42). Items nobody worked on are
        absent. They count from the first month the accounting reads answer, so a month retention began removing never
        counts and two reads never differ by a removed session."""
        return await self._accounting.spent_minutes(principal, item_ids)
