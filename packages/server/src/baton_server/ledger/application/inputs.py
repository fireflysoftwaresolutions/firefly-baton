"""What a run step or a result approves, seen from one member (ADR 0032 decision 5, R37.9, R44.7): the inputs it was
derived from, which of them the member wrote, and which of its own results the member produced or checked.

The inputs are the walk the marks read (``MarkReader.ancestors``: ``wasDerivedFrom``, up to five hops, in the run's
project), resolved to live results, each once and without the approved results themselves; so a request shows its
marks and its inputs from the same results.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass

from pyfly.container import Provider

from baton_server.ledger.application.marks import MarkReader
from baton_server.ledger.application.ports import FindingRepository, ResultRepository
from baton_server.ledger.domain.checks import Check
from baton_server.ledger.domain.results import Result, ResultKind, ResultState
from baton_server.ledger.domain.titles import ResultLabel, result_title

LISTED = 20
"""``ApproverInputs.wrote`` and ``produced``, and ``ApproverWrote.inputs``, name at most this many."""


@dataclass(frozen=True, slots=True)
class WrittenInput:
    """An input the member wrote, with the version it had when read."""

    label: ResultLabel
    version: int


@dataclass(frozen=True, slots=True)
class ApproverInputs:
    """``ApproverInputs`` without its member: how many inputs, how many of them the member wrote and the first 20,
    oldest first, and the first 20 approved results the member produced or checked."""

    inputs: int
    wrote_count: int
    wrote: tuple[WrittenInput, ...]
    produced: tuple[ResultLabel, ...]


def _oldest_first(results: Iterable[Result]) -> list[Result]:
    return sorted(results, key=lambda result: (result.recorded_at, result.id))


class InputsReader:
    """Reads an approver's inputs from the ledger's repositories and the marks' walk."""

    def __init__(self, results: ResultRepository, findings: Provider[FindingRepository], marks: MarkReader) -> None:
        self._results = results
        self._findings = findings
        self._marks = marks

    async def labels(self, org_id: uuid.UUID, results: Collection[Result]) -> dict[uuid.UUID, ResultLabel]:
        """Each result as people name it; a finding's title comes from its topic, read in one batch."""
        finding_ids = [result.id for result in results if result.kind is ResultKind.FINDING]
        findings = await self._findings.get().many(org_id, finding_ids) if finding_ids else {}
        return {
            result.id: ResultLabel(
                result.id,
                result.kind,
                result_title(result.kind, result.details, findings[result.id].topic if result.id in findings else None),
            )
            for result in results
        }

    async def of(
        self,
        org_id: uuid.UUID,
        approved: Sequence[Result],
        checks: Sequence[Check],
        project_id: uuid.UUID | None,
        member_id: uuid.UUID,
    ) -> ApproverInputs:
        """``approved`` are the step's live results (or the one result an approval names) and ``checks`` the checks
        on them; ``project_id`` the run's (or the result's) project, the only one the walk reads."""
        visible = frozenset({project_id}) if project_id is not None else frozenset[uuid.UUID]()
        found = await self._marks.ancestors(org_id, [result.node for result in approved], visible, None)
        nodes = {node for reached in found.values() for node in reached}
        derived = await self._results.by_nodes(org_id, nodes) if nodes else {}
        own = {result.id for result in approved}
        inputs = {
            result.id: result
            for result in derived.values()
            if result.id not in own and result.state is not ResultState.SUPERSEDED and result.project_id == project_id
        }
        wrote = _oldest_first(result for result in inputs.values() if result.member_id == member_id)
        checked = {check.result_id for check in checks if check.ran_by_member_id == member_id}
        produced = _oldest_first(
            result for result in approved if result.member_id == member_id or result.id in checked
        )[:LISTED]
        labels = await self.labels(org_id, [*wrote[:LISTED], *produced])
        return ApproverInputs(
            inputs=len(inputs),
            wrote_count=len(wrote),
            wrote=tuple(WrittenInput(labels[result.id], result.version) for result in wrote[:LISTED]),
            produced=tuple(labels[result.id] for result in produced),
        )
