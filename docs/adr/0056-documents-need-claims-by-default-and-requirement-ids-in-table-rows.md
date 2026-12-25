# ADR 0056: Documents need claims by default, and requirement ids in table rows are anchors

- **Status:** Proposed
- **Date:** 2026-12-24
- **Deciders:** Software architect (The Architect); approval: the tech lead (Morpheus). The Backend engineer (Tank)
  builds the default; the Senior engineer (Neo) builds the anchors
- **Applies:** D970 (R8.1, R8.5, AC-33); D972 (R26.5, AC-103)
- **Amends:** [ADR 0012](0012-traceability-in-prov-terms.md) decision 4, for table rows; R8.1's default kinds

## Context

1. **Documents were not coordinated by default.** The server's default policy needs claims on paths, work items and
   named resources (R8.1). Since a check of a kind the policy does not coordinate answers `no_claim_required`
   ([ADR 0055](0055-request-digests-in-full-rfc-8785-estimates-per-item-mention-links-and-kinds-without-claims.md)
   decision 5), a check of a document or of one of its sections in a project on the defaults answers
   `no_claim_required`, never `conflict`. Two people writing the same section of a report get no warning, while two
   people changing the same file of a repository do. That is a default built for code, and baton is general purpose:
   research, documents and data come first, and the built-in document generation playbook claims a `doc_part` per
   section.
2. **Requirement ids in tables were not addressable.** AC-103 links a work item to `P-1#R4` in a plan whose body
   has a requirements table. ADR 0012 decision 4 reads ids only at the start of a heading or as a bullet's bold lead,
   so a row `| R4 | Refunds within 14 days |` gives no anchor, and the link is refused as unknown. Tables are how
   many teams write requirements and criteria, in specs as in research and analysis plans.

## Decision

1. **Documents and their parts need claims by default.** The server's default `kinds_needing_claims` is `path`,
   `item`, `named`, `doc` and `doc_part`. An organization that never stored defaults reads them as version 1 of its
   defaults (`getPolicyDefaults`); a project or an organization that stored its own list keeps it. The default
   enforcement stays `advise`, so a conflict on a document warns and lets the edit through (R8.3). `dataset` and
   `activity` stay out of the default.
2. **A table row whose first cell is an id is an anchor.** Besides the start of a heading and a bullet's bold lead,
   a row of a Markdown table whose first cell is exactly `R<n>`, `R<n>.<m>` or `AC-<n>`, bold or not, is an anchor.
   Its `heading` is the row's next non-empty cell, at most 300 characters. A header row and the delimiter row are
   never anchors, rows inside fenced code are not read, and the first place an id appears counts, as before. An id
   in any other cell, or in prose, is a mention and no anchor.

## Options considered

### Documents by default

| Option | Gains | Costs | Verdict |
| --- | --- | --- | --- |
| **A. Default `doc` and `doc_part` (chosen)** | Documents are coordinated out of the box, as paths are; the document playbooks' claims are checked in every project | More claims where a surface claims on edit; a project that wants documents unchecked must say so | Chosen (D970) |
| B. Keep path, item and named; document projects opt in | No change | Document teams on the defaults never learn of a collision, the failure baton exists to prevent | Rejected |
| C. Also default `dataset` | Data teams get the same | A dataset is often read by many and written by a pipeline; claiming it by default needs its own look at shared modes | Not now: a separate decision |

### Anchors in tables

| Option | Gains | Costs | Verdict |
| --- | --- | --- | --- |
| **A. First cell of a table row (chosen)** | Requirements tables work as AC-103 says; the first cell is where a table defines an id, as a heading's start is | One more pattern in the parser; a cross-reference table that lists ids in its first column makes anchors for them | Chosen (D972) |
| B. Reword AC-103 to name headings and bold leads | No code change | Teams that write requirements in tables get ids nobody can link to, without an error | Rejected |
| C. Any id anywhere in the body | Simplest rule | Every mention becomes an anchor, so `P-1#R10` is accepted when R10 is only mentioned, and the refusal AC-103 asks for is lost | Rejected |

## Consequences

- A document check in a project on the defaults answers `ok`, `held`, `conflict` or `listed` instead of
  `no_claim_required`; tests that relied on the old default name their policy. AC-33 keeps its own policy, one that
  leaves documents out.
- R8.1's list of default kinds changes; the requirements follow this ADR.
- A plan that lists requirement ids in the first column of a cross-reference table gets anchors for them where no
  heading or bullet defined them earlier. The link resolves to that row, which names the id.

> **Amends [ADR 0012](0012-traceability-in-prov-terms.md)** (2026-12-24): decision 4 also reads the first cell of a
> table row, as decision 2 of this ADR says.
