"""Marks read with results (R44.4, R44.5, ADR 0032 decision 6): computed from the trace and the latest records each
time a result is read, never stored.

A finding is marked by its citations' latest independent fact checks, an analysis by a newer version of a dataset it
read, and every result derived from marked results (``wasDerivedFrom``, up to five hops) shows their marks too: a
report built on a changed finding, an analysis of an analysis that read an old dataset version.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections import defaultdict, deque
from collections.abc import Mapping, Sequence

from pyfly.container import Provider, service

from baton_server.journal.application.api import AsOf
from baton_server.ledger.application.ports import FindingRepository, ResultRepository, TraceGraph, WalkQuery
from baton_server.ledger.domain.marks import Mark, citation_marks, input_marks, merged
from baton_server.ledger.domain.refs import Direction, NodeRef, Relation
from baton_server.ledger.domain.results import DatasetRef, Result, ResultKind
from baton_server.ledger.domain.titles import ResultLabel, result_title
from baton_server.shared.kernel.pagination import PageRequest

DERIVED_HOPS = 5
WALK_PAGE = 500
WALK_PAGES = 20


def label_of(result: Result, topic: str | None) -> ResultLabel:
    """The record a mark is on, as people name it (``ResultMark.result``)."""
    return ResultLabel(result.id, result.kind, result_title(result.kind, result.details, topic))


@service
class MarkReader:
    def __init__(self, results: ResultRepository, findings: Provider[FindingRepository], graph: TraceGraph) -> None:
        self._results = results
        self._findings = findings
        self._graph = graph

    async def ancestors(
        self, org_id: uuid.UUID, starts: Sequence[NodeRef], visible: frozenset[uuid.UUID], moment: AsOf | None
    ) -> Mapping[NodeRef, set[NodeRef]]:
        """For each start, the results it was derived from, through ``wasDerivedFrom`` up to five hops: the walk that
        both the marks and an approver's inputs read, so they read the same results."""
        parents: dict[NodeRef, set[NodeRef]] = defaultdict(set)
        query = WalkQuery(tuple(starts), Direction.UP, DERIVED_HOPS, frozenset({Relation.WAS_DERIVED_FROM}), visible)
        cursor: str | None = None
        for _ in range(WALK_PAGES):
            page = await self._graph.walk(org_id, query, PageRequest.of(WALK_PAGE, cursor), moment=moment)
            for step in page.items:
                parents[step.edge.from_ref].add(step.edge.to_ref)
            if page.next_cursor is None:
                break
            cursor = page.next_cursor
        found: dict[NodeRef, set[NodeRef]] = {}
        for start in starts:
            seen: set[NodeRef] = set()
            queue = deque(parents.get(start, ()))
            while queue:
                node = queue.popleft()
                if node not in seen and node != start:
                    seen.add(node)
                    queue.extend(parents.get(node, ()))
            found[start] = seen
        return found

    async def own_marks(
        self, org_id: uuid.UUID, results: Sequence[Result], *, moment: AsOf | None = None
    ) -> dict[uuid.UUID, list[Mark]]:
        """Each finding's and analysis's own marks; as of ``moment``, from the citations and dataset versions as they
        stood then."""
        marks: dict[uuid.UUID, list[Mark]] = {}
        by_id = {r.id: r for r in results}
        finding_ids = [r.id for r in results if r.kind is ResultKind.FINDING]
        if finding_ids:
            for result_id, finding in (await self._findings.get().many(org_id, finding_ids, moment=moment)).items():
                marks[result_id] = citation_marks(finding.citations, label_of(by_id[result_id], finding.topic))
        analyses = [r for r in results if r.kind is ResultKind.ANALYSIS and r.details.inputs]
        if analyses:
            inputs = await self._results.many(org_id, {i for r in analyses for i in r.details.inputs}, moment=moment)
            datasets = {
                r.details.dataset
                for r in inputs.values()
                if r.kind is ResultKind.DATASET_VERSION and r.details.dataset is not None
            }
            newest = await self._results.newest_dataset_versions(org_id, datasets, moment=moment) if datasets else {}
            latest = {dataset: (row.id, row.recorded_at) for dataset, row in newest.items()}
            for analysis in analyses:
                used: list[tuple[uuid.UUID, DatasetRef, dt.datetime]] = []
                for input_id in analysis.details.inputs:
                    row = inputs.get(input_id)
                    if row is not None and row.details.dataset is not None:
                        used.append((row.id, row.details.dataset, row.recorded_at))
                marks[analysis.id] = input_marks(used, latest, label_of(analysis, None))
        return marks

    async def marks(
        self,
        org_id: uuid.UUID,
        results: Sequence[Result],
        visible: frozenset[uuid.UUID],
        *,
        moment: AsOf | None = None,
    ) -> dict[uuid.UUID, list[Mark]]:
        """Each result's marks: its own and those of every result it was derived from, each once; as of ``moment``,
        as they stood then."""
        if not results:
            return {}
        ancestors = await self.ancestors(org_id, [r.node for r in results], visible, moment)
        nodes = {node for found in ancestors.values() for node in found}
        derived = await self._results.by_nodes(org_id, nodes, moment=moment) if nodes else {}
        everyone = {r.id: r for r in [*results, *derived.values()]}
        own = await self.own_marks(org_id, list(everyone.values()), moment=moment)
        return {
            r.id: merged(own.get(r.id, ()), *(own.get(derived[n].id, ()) for n in ancestors[r.node] if n in derived))
            for r in results
        }
