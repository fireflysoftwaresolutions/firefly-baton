# ADR 0031: Sources of every kind, document parts and dataset partitions as claimable resources

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** the developer (design v7, R41 to R47) and the tech lead (Morpheus), D74, D75, D87, D90; designed by
  the Software architect (The Architect); Backend engineer (Tank), Senior engineer (Neo) and Database engineer
  (Dozer) informed; the Security engineer (The Keymaker) reviews the threats below
- **Applies:** R42, R43, D75, D90, OQ-53; research note `2026-12-21-research-multipurpose.md` recommendations 1 to 5
- **Amends:** [ADR 0006](0006-claim-pattern-language-and-overlap.md) (new resource kinds and their overlap),
  [ADR 0005](0005-lease-model-and-grant-serialization.md) (advisory enforcement for documents)

## Context

baton was designed around git repositories: claims are path patterns in a source, documents are URIs with the
fragment removed, and a document part cannot be claimed at all. The developer's design v7 makes baton serve any
collaborative work (market research, document generation and analysis, data analysis, code), so a project may have
no repository (R41.6), and people and agents must be able to claim a section of a Word document, a slide, a sheet
range, a dataset partition or a research question with the same modes, leases, fencing, queues and handoffs as a
file (R43.1).

Forces:

- **Requirements:** sources of every kind with their own addressing (R42.1 to R42.5); claims on paths in folders
  that are not git, document parts, datasets and partitions, questions, topics and deliverables (R43.1 to R43.6);
  overlap decided from addresses only, never from contents (R43.6); a synced folder path and its document URI are one
  resource (D75).
- **Research findings (primary sources, 2026-12-21):** a cloud document's URL changes on move or rename while its
  provider id does not (Graph delta "track items by id"); OOXML and the Google, Confluence and Notion APIs expose
  stable part ids (content control `w:sdt` ids, `sldId`, Slides `objectId`, Sheets `sheetId`, Docs `headingId`, ADF
  `localId`, Notion block ids); no tool lets baton lock a Word section, a slide or a block, only whole files or Sheets
  ranges through provider APIs that v1 does not call; OpenLineage names datasets by namespace and name.
- **Tech lead's decisions:** D90, claims on documents and parts are advisory in v1, provider lock adapters after v1;
  D87, baton never fetches a cited source or a document.
- **What must not change:** mutual exclusion inside one scope lock (ADR 0005), the claim procedures P1 to P16, the
  hook budget, no contents stored (R9.7).

## Decision

1. **Source kinds.** `git`, `documents` (a library or a single document by URI), `folder` (a folder that is not
   git, mapped per device by `baton watch add`, optionally syncing a library base URI, D75), `dataset` (a database or
   warehouse table, files by path or URI, an object storage prefix), `corpus` (a named, versioned list of entries),
   and `uri` (any other URI). A source records its `provider` (`sharepoint`, `onedrive`, `google_drive`,
   `confluence`, `notion`, `web`, `local`, `s3`, `gcs`, `azure_blob`, `postgresql`, `bigquery`, `snowflake`,
   `file`, `other`) and its `path_case`: `insensitive` for SharePoint and OneDrive libraries and for folders that sync
   them (the research note's rule; the sync client refuses case-sensitive volumes), `sensitive` for web URIs and
   object storage, the project default otherwise. An address with a user, a password or a token-like query parameter
   is refused with 422 `credentials-in-address` naming the part (R42.5).
2. **Document identity: provider ids before URIs.** A document is identified by the provider's stable id when a
   client reports it (`sharepoint:<drive id>!<item id>`, `onedrive:<drive id>!<item id>`, `gdrive:<file id>`,
   `confluence:<cloud id>/<page id>`, `notion:<page id>`), and by its normalized URI otherwise. baton keeps the URI
   as a label and learns the pairing in `document_aliases` whenever a client reports both; a claim names either, and
   the server resolves a URI through the aliases of its source before the overlap test. Local and synced files are
   identified by source and relative path.
3. **New resource kinds `doc_part` and `dataset`.** A document part is a document plus a typed part selector
   `{scheme, value, label}` with schemes `heading`, `content_control`, `bookmark`, `sheet`, `range`, `named_range`,
   `slide`, `page`, `block` and `text_quote` ([claims.md](../architecture/claims.md#documents-parts-and-datasets)).
   A dataset is an OpenLineage `{namespace, name}` with an optional partition, an ordered list of `key=value` pairs.
   Paths in folder sources use the existing `path` kind (their branch scope is always `**`); questions, topics and
   deliverables use the existing `named` kind (`question:<name>`, `topic:<name>`, `deliverable:<name>`) and items.
4. **Overlap from addresses only.** A whole document covers every part. Within one scheme: heading paths cover the
   paths that start with them; ids (content control, bookmark, slide, block, named range) compare equal; a sheet
   covers its ranges; two A1 ranges of one sheet overlap when they share a cell; page ranges overlap when they
   intersect; text quotes overlap only when equal. Across schemes of one document the answer is a **possible
   overlap**: listed to both holders like an intent claim, never a conflict (research decision 3). When one claim
   names a heading by id and the other by text path, the same rule applies, unless both carry both forms. Datasets:
   a dataset covers its partitions; two partitions overlap when they agree on every key they share; an object
   storage name that ends in `/` covers every name under it.
5. **One scope per identity space.** Document and part claims of a registered documents source lock
   `doc:<source uuid>`, so alias resolution never crosses scopes; documents outside any source lock
   `doc:<scheme>://<host>` as before; datasets lock `dataset:<namespace>`. A folder source that syncs a base URI
   locks the scope of that library, and its path claims are compared in the library's document key space (the base
   URI joined with the relative path under the library's `path_case`), so a file claim and a part claim on the
   document it syncs collide (D75, R43.5).
6. **Advisory enforcement (D90).** Document and part claims grant, queue, deny, fence and hand off exactly as path
   claims do, so two agents asking through baton never both get a section. Nothing stops a person editing the
   document in Word or Google Docs, so the answer and the board label them `advisory`, project enforcement
   `enforce` does not apply to them, and `baton watch` reports conflicting saves (ADR 0039). Provider lock adapters
   (SharePoint checkout, Google content restrictions, Sheets protected ranges) are an opt-in milestone after v1,
   behind the same claim.
7. **Stable part ids (OQ-53).** A part selector carries the provider's stable id when the source has one, and its
   readable text form (heading path, sheet name, slide title) as `label`; baton compares ids when both claims carry
   them and text forms otherwise, never re-resolving a position itself. A heading renamed after a text-path claim no
   longer matches (EC-68 stays open for the next release's provider adapters).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../architecture/diagrams/resource-identity-dark.svg">
  <img src="../architecture/diagrams/resource-identity-light.svg" alt="A path in a folder that syncs a SharePoint library, the document's URI and its provider id resolve to one document in one claim scope, where part claims are compared by scheme; a dataset partition is compared in its namespace's scope." width="100%">
</picture>

## Options considered

| Option | Trade-off | Verdict |
| --- | --- | --- |
| A. New `doc_part` and `dataset` kinds; provider ids with URI aliases; scope per source (chosen) | Two kinds, one alias table; parts stay advisory; aliases resolve inside one scope lock | **Chosen** |
| B. Parts as URI fragments (`doc.docx#slide=4`) | No new kind, but claims.md removes fragments on normalization, and fragments have no typed overlap | Rejected: the research note shows the fragment is dropped and untyped |
| C. Refuse two schemes in one document | Simplest overlap, but blocks real work (one owner of a heading, another of a table's named range) | Rejected (research decision 3) |
| D. Real locks through provider APIs in v1 | Enforcement for whole files and Sheets ranges only; restricted OAuth scopes and security reviews; checkout blocks co-authoring | Rejected for v1 (D90); planned after v1 |
| E. URI as the only identity | No alias table; a moved or renamed cloud file escapes its claim | Rejected |
| F. One global document scope | Alias resolution never crosses scopes, but every document claim in the organization would serialize on one lock | Rejected: hot lock |

## Threats

Reviewed with the threat model's method (STRIDE plus abuse cases); pending the Security engineer's review.

| Entry point | Threat | Mitigation |
| --- | --- | --- |
| `bindSource`, `createClaim` with URIs of any scheme | Information disclosure: credentials in an address; stored XSS through `javascript:` links in the console | 422 `credentials-in-address`; only `http` and `https` render as links, everything else as text |
| Claims on SharePoint and OneDrive paths | Tampering with coordination: case variants dodge a claim | `path_case` insensitive for those providers and their synced folders |
| Part claims | Denial of service: a whole-document claim held to block a team | Same caps as paths (maximum hold, 50 waiters, a lead may break); root-like claims on a library need a maintainer as root path claims do |
| Alias reports | Spoofing: a client pairs a URI with another document's id to steal its claims | Aliases are learned only from members with contributor rights on the source's project, journaled, and a conflicting pairing is refused with 409 `alias-conflict` |

## Consequences

- A project needs no repository: every feature except git hooks and git path claims works with document, folder,
  dataset and corpus sources (R41.6).
- Claim answers carry `enforcement: advisory` for documents and parts; the briefing and the board say it.
- `claims` gains `doc_key`, `part_scheme`, `part_value`, `dataset_namespace`, `dataset_name`, `partition` and the
  `doc_part` and `dataset` kinds; `document_aliases` and the new source columns land in data-model.md.
- Provider adapters after v1 plug in behind the same claim without a contract change: a claim gains an optional
  `provider_lock` state.

> **Note** (2026-12-22, [ADR 0048](0048-viewers-and-revoking-a-grant.md)'s contract pass): decision 5's library key of a path claim inside a folder that syncs a library is stored in `claims.doc_uri` of that path claim, so the comparison with document and part claims reads one column and needs no migration (D75).
