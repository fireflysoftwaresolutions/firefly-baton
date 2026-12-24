# ADR 0032: Results of every kind, findings with citations, and checks that clients run

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** the developer (design v7, R44) and the tech lead (Morpheus), D77, D78, D87, D89; designed by the
  Software architect (The Architect); Backend engineer (Tank) and Database engineer (Dozer) informed; the Security
  engineer (The Keymaker) and the Compliance reviewer review the quote storage
- **Applies:** R44, D77, D78, D87, D89; research note recommendations 5, 6 and 8
- **Revised:** 2026-12-22, decisions 5 and 6 for the console's step approval and Run view (D434, D435), with the
  Security engineer's review of their threat rows (M2610); 2026-12-23, decision 5's lists of the inputs the approver
  wrote (`Request.approver_inputs`, `Approval.approver_wrote`) are later and left the v1 contract (D630, OQ-162);
  the `self-approval` refusal stays; 2026-12-24, both return to v1 (D748): the developer asked for v1 with nothing
  pending, so what D630 deferred is built, and the approval records its list when it is written (D454)
- **Amends:** [ADR 0012](0012-traceability-in-prov-terms.md) (new PROV relations), [ADR 0016](0016-personal-data-erasure-and-retention.md)
  (quotes as erasable texts)

## Context

Results today are git and CI facts plus document versions; checks are commands with an outcome. Research,
document and data work need dataset versions, analyses, findings with their citations, decisions, reports and
decks, and checks that are not commands: peer review, fact check, data validation (R44.1, R44.3). A fact check must
know whether a cited passage is still there (R44.4), and an analysis must show when its input changed (R44.5).

Forces:

- **Requirements:** a finding needs at least one citation (R44.2); the trace graph links findings to sources and
  deliverables both ways (R44.6); a member who wrote some inputs may approve the deliverable, unless they produced
  it (D78); an analysis keeps its query or notebook as a URI and a SHA-256, never its text (D77).
- **Tech lead's decisions:** D87, clients fetch cited sources and send the retrieval time, the quoted passage's hash
  and an optional snapshot; baton never fetches. D89, quotes are capped at 500 characters, stored as erasable text
  with the finding, and only their hash enters the journal.
- **Research findings:** W3C Web Annotation's `TextQuoteSelector` (`exact`, `prefix`, `suffix`) anchors a quote in
  any text; dataset versions are references to the tool's own version (lakeFS commit, Delta version, Iceberg
  snapshot, DVC revision, dbt invocation, S3 `VersionId`), which can stop resolving after the tool's retention;
  PROV-O names the relations (`wasQuotedFrom`, `hadPrimarySource`, `wasDerivedFrom`).
- **What must not change:** no contents in the journal (R9.7), personal data out of hashed content (ADR 0025),
  approval independence (D10).

## Decision

1. **Result kinds are registry documents.** The eight kinds of R33.1 and six new ones, `dataset_version`,
   `analysis`, `finding`, `decision`, `report` and `deck`, are built-in documents under `contracts/schemas/result-kinds/`
   ([ADR 0033](0033-schema-registry-and-versioned-definitions.md)); each holds the JSON Schema of its `details`. A
   result names its kind's version (`kind_ref`), and the write is validated against exactly that schema.
2. **Dataset versions reference, never copy.** `details` holds the OpenLineage dataset (`namespace`, `name`,
   optional partition), the tool and its own version reference (`{tool: "lakefs", ref: "<commit id>"}`), and the
   fingerprint baton compares: row count, schema digest, checksum, plus an optional `expires_hint` when the tool's
   retention will remove the version. **Analyses** hold their inputs (result ids of dataset versions or documents),
   the query or notebook URI with its SHA-256 (D77) and an output digest. **Reports and decks** are document
   versions with their hash.
3. **Findings and citations.** A finding is a result of kind `finding`: a statement of up to 2,000 characters (an
   erasable text), a confidence (`low`, `medium`, `high`), its topic or question, and one or more citations (R44.2).
   A citation names its target (a URI, a DOI, a document version, a dataset version or an analysis result), the
   `retrieved_at` the client reports, optional HTTP validators (`etag`, `last_modified`), a `TextQuoteSelector` whose
   `exact` is at most 500 characters and whose `prefix` and `suffix` are at most 64, and an optional archive
   snapshot (URL and datetime). baton stores `exact`, `prefix` and `suffix` as erasable texts (D89) and computes the
   **quote hash** itself: SHA-256 of `quote-normalization-v1` (NFC, every run of Unicode white space replaced by one
   space, trimmed; no case folding). A client may send its own hash, which must match. Only the hash enters the
   journal.
4. **Checks of every kind.** A check names its check kind (`peer_review`, `fact_check`, `data_validation`, `tests`,
   `ci`, or an organization kind) and the kind's version; the existing command checks become kind `tests` or `ci`.
   A check's outcome is `passed`, `partial` or `failed`. A **fact check** carries one entry per citation of the
   finding with the outcome the client observed: `unchanged` (HTTP 304, or the quote's hash found again),
   `changed` (the source answered and the quote's hash is not found), `gone` (404 or 410) or `unreachable` (network
   error, timeout, refused). The client sends the passage it found now or its hash; baton hashes and compares and
   stores neither the passage nor the page. All `unchanged` passes; any `changed` marks the finding **source
   changed**, any `gone` or `unreachable` **source missing** (R44.4); either fails the check.
5. **Independence.** A fact check, a peer review or a data validation counts toward a step or template requirement
   only when its runner is not the producing member and session of the checked result, the same rule as approvals
   (D10). A deliverable's approver may have written some of its inputs, never the deliverable itself, and the
   approval lists the inputs the approver wrote (D78). A step's **inputs** are the live results its own results
   were derived from (`wasDerivedFrom`, up to five hops, in the run's project), each once: the records whose marks
   the approver reads. Before approving, the step approval request tells its addressee, when read
   (`Request.approver_inputs`, `getRequest` only): how many inputs the step has, those they wrote (up to 20 named,
   all counted), and what the step approves that they produced or checked, which approving would refuse as
   `self-approval` (D127, D435). The approval records the inputs the approver wrote when it is written
   (`Approval.approver_wrote`: the count and the first 20, each by result and version) and never changes them, so a
   later version of an input or a new input changes no approval already given (D454).
6. **Staleness propagates through the trace.** When a newer `dataset_version` of the same dataset is recorded, every
   analysis that used an older one, and every result and deliverable derived from it, shows **input changed since
   the analysis** with the newer version and its time (R44.5); when a fact check marks a finding, every deliverable
   that used it shows it. The marks are computed at read time from the trace edges and the latest versions; nothing
   is rewritten. Each mark names the record whose own mark it is (`ResultMark.result`: the finding or the
   analysis, with its id, kind and title), so a report built on a changed finding says which one; marks merge per
   mark, cause and record (D434). A result's **title** comes from its details, never from a statement: a finding's
   topic (none without a topic), a decision's question, an analysis's method file name, a dataset's name, a
   document's file name, a file's path, a commit's short hash, a pull request's number, a tag, a deployment's
   environment and version, a CI run's system and id, a test report's format; at most 200 characters.
7. **Trace in PROV terms.** New relations `wasQuotedFrom` (citation to source), `hadPrimarySource` (finding to its
   primary source), `wasDerivedFrom` (analysis to dataset version, report to finding), and `baton:cites` (finding to
   citation); the PROV-JSON export maps them one to one ([ADR 0012](0012-traceability-in-prov-terms.md)).

## Options considered

| Option | Trade-off | Verdict |
| --- | --- | --- |
| A. Quote kept, capped and erasable; server-computed hash; clients fetch (chosen) | A finding can be reviewed; no server egress; the quote is third-party text baton must erase on request | **Chosen** (D87, D89) |
| B. Hash only, the client resends the quote at each check | No stored content, but a reviewer cannot read the finding's evidence | Rejected by D89 |
| C. baton fetches sources in a worker with an egress policy | Uniform checks, but an SSRF and egress surface on the server and archive accounts to manage | Rejected for v1 by D87; possible later, opt-in |
| D. Citations as standalone results | Uniform with other results, but a citation without its finding has no meaning, and approvals of a citation make no sense | Rejected: citations are parts of a finding, queryable in their own table |
| E. Copy dataset fingerprints only, without the tool's reference | Simpler, but nobody can reproduce the analysis | Rejected |

How an approver learns what a mark is on and which inputs they wrote (decisions 5 and 6, revised 2026-12-22):

| Option | Trade-off | Verdict |
| --- | --- | --- |
| A. `ResultMark.result` with a title from details; `approver_inputs` on the request when read (chosen) | One read gives the approver everything in the order R37.9 asks; a finding without a topic has no title | **Chosen** (D434, D435) |
| B. Marks keep only their cause; the client reads each result | One read per mark, and agents get no name | Rejected |
| C. A finding's title from its statement | Every finding has a name, but author text would reach agents unframed | Rejected |
| D. The approver's inputs on every inbox row | Always at hand, but a trace walk for every row of every inbox page | Rejected |

## Threats

Pending the Security engineer's review.

| Entry point | Threat | Mitigation |
| --- | --- | --- |
| `recordFinding`, `baton_finding_record` | Prompt injection: a quote copied from a web page reaches other members' agents | Quotes reach agents only through `frame()` with the author and "quoted from" and the source host; never inside baton's own template text |
| Quote storage | Personal data and copyrighted text kept indefinitely | At most 500 characters, an erasable text (ADR 0016), erased with the member or on a data request; only the hash in the journal |
| `recordCheck` of kind `fact_check` | Repudiation and self-dealing: the finding's author reports "unchanged" for their own sources | Independence rule; the check's runner, trust and source (`reported`) are recorded and shown |
| Citation targets | SSRF | baton never fetches (D87) |
| `retrieved_at`, `last_modified` | Back-dating evidence | Client times are information only (R50.1); baton's own time is the record's |
| `ResultMark.result.title` | Prompt injection through a title an author controls | Never a statement; a topic or a question cut to 200 characters; text parts pass titles through `sanitize_inline()` (ADR 0026) |
| `getRequest` `approver_inputs` | Disclosure of the titles of results the reader may not read | Computed when read, in the run's project; null to a reader who holds no role on the run's project now, whose request stays readable while the run's results do not (R1.5); titles only of results the reader may read; omitted in lists and with `as_of` |
| `Approval.approver_wrote` | Tampering: an approval's list rewritten after the fact to hide a conflict of interest; disclosure of titles to a later reader | Written in the approval's unit, never updated (no operation changes it), and journaled in `approval.recorded` by result id and version; titles read when shown, only of results the reader may read, else the id and kind with a null title |

## Consequences

- New tables `findings`, `citations` and `check_citation_outcomes`; `results.kind_ref`, `checks.kind` and
  `checks.kind_ref` (data-model.md).
- New operations `recordFinding`, `listFindings`, `getFinding`, and the fact check through `recordCheck`; MCP tools
  `baton_finding_record` and `baton_citation_check`.
- `ResultRef`, `ApproverInputs`, `ResultMark.result` and `Request.approver_inputs` join the contract; the mark
  reader keeps the record each mark comes from (decisions 5 and 6, revised). `Approval.approver_wrote`
  (`ApproverWrote`) and `approvals.approver_wrote` record the approver's list with the approval (D454, D748).
- An organization that does not want quotes stored sets `findings.store_quotes: false` in its policy: the quote is
  hashed and discarded, and reviewers see the hash only (the research note's hash-only policy).
