# ADR 0012: The trace graph as typed edges in W3C PROV terms; requirement anchors in plans

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** Software architect (The Architect); approved by the tech lead (Morpheus)
- **Settles:** OQ-22; applies the OQ-24 answer (kind `doc` is not parsed)

## Context

The trace graph links initiatives, plans, requirements, work items, activities, steps, sessions, agents, devices,
members, results, checks, approvals, decisions, handoffs and claims (R34.1), walkable down from a requirement and up
from a commit, release, deployment, document version or file hash, one to five hops per call, paged (R34.2 to
R34.4). Requirements live inside plan bodies (OQ-22). A standard vocabulary keeps a later PROV-JSON, PROV-O or
in-toto export a mapping, not a remodel.

## Decision

1. **Nodes** are typed references `<type>:<id>` (`commit:<sha>`, `item:T-…`, `plan:P-…#R4.3`, `session:ses_…`).
   A cited source outside baton (a web page, a DOI) is a `uri` node whose id is the SHA-256 hex of its key, the
   citation's `target_key` (the normalized URI, or `doi:` and the DOI in lowercase), because a URI can be longer than
   a node id may be; a walk that starts at `uri:<a URI>` or `uri:doi:<a DOI>` hashes it the same way (ADR 0032).
2. **Edges** are rows of `trace_edges` written by the context that owns the fact, in the transaction of the fact:

   | Relation | From → to | PROV term |
   | --- | --- | --- |
   | `wasGeneratedBy` | result → activity, step, session | PROV |
   | `used` | activity or step → plan, requirement, result, item | PROV |
   | `wasAssociatedWith` | activity or session → agent (with the item or plan as `plan`) | PROV |
   | `actedOnBehalfOf` | agent or service account → member | PROV |
   | `wasAttributedTo` | result → member | PROV |
   | `wasDerivedFrom` | result → result (rewrite, supersede) | PROV |
   | `wasInformedBy` | activity or session → handoff | PROV |
   | `baton:implements` | item → requirement, plan | baton |
   | `baton:partOf` | item → initiative, parent item; activity → item; step → run; run → item, plan (the run's item and its plan, R26.9); result → item (a result that names an item but no activity) | baton |
   | `baton:checks` | check → result | baton |
   | `baton:approves` | approval → result, step, plan, item | baton |
   | `baton:decides` | decision → run, item, plan, project | baton |
   | `baton:carries` | handoff → claim, item, run | baton |
   | `baton:ranOn` | session → device | baton |
   | `wasQuotedFrom` | citation → its source: a result or a `uri` node (ADR 0032) | PROV |
   | `hadPrimarySource` | finding → its first citation's source: a result or a `uri` node (ADR 0032) | PROV |
   | `baton:cites` | finding → citation (ADR 0032) | baton |

3. **Walk.** A recursive CTE bounded to 5 hops over `trace_edges` in both directions, paged by `(depth, created_at,
   edge id)`, filtered by the reader's visible projects; nodes are expanded with their attribution and verification
   state. A result with no `wasGeneratedBy` edge is "unattributed" (R34.5).
4. **Anchors (OQ-22).** Each revision of a plan of kind plan, spec, spike, bugfix or adr is scanned for requirement
   ids `R<n>`, `R<n>.<m>` and criterion ids `AC-<n>` at the start of a heading or of a bullet's bold lead
   (`**R4.3**`); each becomes a row of `plan_anchors` with its first and last version, addressable as `P-…#R4.3`.
   A revision that removes an anchor ends it (`last_version`) and keeps its links. Kind `doc` is never parsed.

## Options considered

| Option | Trade-off | Verdict |
| --- | --- | --- |
| A. Typed edge table in PROV terms (chosen) | One walk for every question; standard names | **Chosen** |
| B. Foreign keys only, walked by bespoke joins | No extra table, but every new question is a new query | Rejected |
| C. A graph database | Native traversal, but a second store outside the journal transaction | Rejected |
| D. Requirements as their own records | Exact, but devkit writes requirements in plan bodies | Rejected; anchors are derived |

## Consequences

- PROV-JSON, PROV-O and in-toto Statement exports are mappings of this table (later).
- Edges are immutable; a correction is a retracting edge type `baton:retracts` pointing at the edge id.

> **Amended by [ADR 0032](0032-results-findings-citations-and-checks-of-every-kind.md)** (2026-12-21): relations `wasQuotedFrom`, `hadPrimarySource` and `baton:cites`, and nodes for findings, citations, datasets, sources and URIs; a result that names a work item but no activity is `baton:partOf` that item, and a decision on a project is walkable (`project` nodes; the Senior engineer's points).
>
> **Amended by [ADR 0047](0047-places-person-confirmations-and-chain-breaks.md)** (2026-12-21): the relation table and the nodes state what ADR 0032 added and the ledger builds: `wasQuotedFrom`, `hadPrimarySource`, `baton:cites`, and `uri` node ids as the SHA-256 hex of the citation's `target_key` (the Senior engineer's points).
>
> **Amended by [ADR 0056](0056-documents-need-claims-by-default-and-requirement-ids-in-table-rows.md)** (2026-12-24): decision 4 also reads a table row whose first cell is exactly a requirement or criterion id, the row's next non-empty cell as its heading (D972, AC-103).
>
> **Amended** (2026-12-25, D1014, AC-122): `baton:decides` also links a decision to the plan it was taken on, and `baton:partOf` links a run to its item and its plan, so a walk up from a commit reaches a decision taken in the run of its item or on its plan within the 5 hops (commit, activity, item, run, decision). Rewording AC-122 to what the graph reached was rejected: R34.3 promises the decision behind a commit.
