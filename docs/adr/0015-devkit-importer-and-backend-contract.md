# ADR 0015: A client-side devkit importer over an import API; the devkit backend contract

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** Software architect (The Architect); approved by the tech lead (Morpheus); Migration engineer (The Trainman) consulted
- **Applies:** OQ-21 (D16), OQ-24 answer (kind `doc`), PO-2 (import retention), PO-7 (parity target)

## Context

baton must import a devkit handoff repository (projects, initiatives, items, plans, session logs, lessons, policies,
audit) with ids, versions, changelogs and timestamps (R32.1, R32.2), map `user@machine` identities (R32.3), verify
devkit's audit chain first (R32.6), be idempotent (R32.5), offer a dry run (R32.7), redact secrets (R32.10), and run
in under 10 minutes for this workspace's size (NFR-8). devkit must be able to use baton as its backend through a
versioned contract covering every operation of the parity table (R32.8), with a passing contract test per row
(PO-7). The developer's repository holds 13 months of audit and older items; a 13-month retention must not delete
them on its first run (PO-2).

## Decision

1. **Client-side parsing, server-side application.** `firefly-baton-devkit-import` (`baton_import`) reads the
   repository on the member's machine and sends typed records to the import API; the server never reads a file
   system. `baton import devkit <path> [--dry-run]` runs it.
2. **Import API** ([openapi.yaml](../../contracts/openapi.yaml), tag `imports`): `POST /v1/imports` opens a job with
   the source (`devkit`), the repository's HEAD commit, the dry-run flag and the identity map;
   `POST /v1/imports/{id}/batches` sends up to 500 records; `POST /v1/imports/{id}:complete` closes it and returns
   the report (created, updated, unchanged, skipped, unmapped identities, secrets redacted, chain breaks, entries
   older than retention). A dry-run job validates and plans every batch and writes nothing but the job's report.
3. **Records keep their identity.** Each record carries `source_id` (`T-ihu5cyodam75`, `P-…`, `L-…`, a project key, a
   session line digest), `source_version`, `source_file`, `source_commit`, the payload and its changelog lines.
   `import_records (org, source_system, source_id, source_version)` is unique, so a second run changes nothing and a
   later run applies only new versions (R32.5).
4. **History becomes journal entries** of their native types (`item.created`, `item.transitioned`, `plan.revised`,
   `lesson.recorded`, …) with trust `imported`, the original time in `payload.original_time`, the original actor
   as the id of its mapped member or placeholder in `payload.original_member` (never the `user@machine` string,
   [ADR 0025](0025-others-history-and-personal-data-in-shared-records.md)), and the import time as the entry time. Retention counts from the entry time,
   so imported history is never removed on the first retention run (PO-2); the report counts entries whose original
   time is older than the organization's retention.
5. **devkit audit trail.** The importer verifies each `audit/<user>@<machine>/YYYY-MM.jsonl` chain (`prev`, `hash`)
   with devkit's algorithm, reports the first break, and imports verified records as `imported.audit_record`
   entries of the organization chain with their original id, hash and previous hash in the payload (R32.6).
6. **Mapping.** devkit states map todo → ready, doing → in progress, blocked → blocked, done → done, cancelled →
   canceled (D16); buckets now, next, later as they are; devkit locks (`claimed_by`, `lock_expires`) import as
   history only (no live lock is granted from an import); initiative documents (`source.md`, `MIGRATION.md`,
   `docs/*`) become plans of kind `doc` scoped to the initiative (OQ-24 answer); `policies/<scope>.json` become
   delivery policy documents; `log/YYYY-MM.md` lines become `operation.reported` entries; `crew/` and `visual/` are
   not imported (D14; images are out of scope). Note and initiative sections map as
   [Sections and decisions](#sections-and-decisions) says.
7. **Identities.** Each `user@machine` maps through the job's identity map to a member and a device; an unmapped one
   becomes a placeholder member `unmapped: <user>@<machine>` and a device, which an admin can merge into a real
   member later (`POST /v1/members/{id}:merge`).
8. **Secrets.** The importer scans every text field with the secret rules of the repository's scanner configuration
   and redacts matches as `[redacted:<rule>]` before sending; the server scans again and counts both (R32.10).
9. **Backend contract.** devkit uses the public `/v1` API; there is no devkit-only endpoint. The parity table below
   maps each devkit operation to its operations; the contract test suite (`e2e/contract/devkit/`) has one test per
   row and runs in CI.

### devkit parity table

| devkit operation | baton operations (operationId) |
| --- | --- |
| `dev task add` | `createItem` |
| `dev task start` (lock linked to a branch) | `transitionItem` with `start` |
| `dev task release` | `transitionItem` with `release` |
| `dev task done`, `block`, `unblock`, `cancel`, `reopen`, `move`, `edit` | `transitionItem`, `updateItem` |
| `dev task delegate` | `delegateItem` |
| `dev task reconcile` (list, apply) | `getReconcileReport`, `applyReconcile` |
| `dev task show` (history) | `getItem`, `listItemChangelog` |
| `dev pr merge` closes the branch's items | `reportMerge` |
| `dev plan new`, `revise`, `approve`, `supersede`, drift check | `createPlan`, `revisePlan`, `approvePlan`, `supersedePlan`, `verifyPlanBody` |
| `dev note set`, handoff note sections | `updateProject`, `updateNoteSection` |
| `dev handoff --log` | `writeSessionLogLine` |
| Session start and end, presence | `startSession`, `heartbeatSession`, `endSession`, `getPresence` |
| Status block | `postStatusBlock` |
| `dev progress start`, `step`, `note`, `add`, `assign`, `reopen`, `skip`, `done` | `startRun`, `addSteps`, `transitionStep`, `postRunNote`, `updateStep`, `endRun` |
| Crew lanes | `startLane`, `endLane` |
| `dev crew ask`, `answer`, `decide`, `withdraw`, messages | `createDecision`, `decide`, `withdrawDecision`, `sendRunMessage`, `ackRunMessage`, `createRequest`, `answerRequest` |
| `dev lesson add`, `recur`, `anchor`, `supersede`, `retire`, recall | `createLesson`, `recurLesson`, `updateLesson`, `supersedeLesson`, `retireLesson`, `mergeLessons`, `recallLessons` |
| `dev session claim` (`release:`, `push:`, `branch:`, `custom:`) | `createClaim` (named resources), `releaseClaim` |
| `dev session tell`, `ask`, `answer`, `escalate` | `createRequest`, `answerRequest` |
| `dev team`, `dev standup`, `dev report`, `dev overview` | `reportWho`, `reportStandup`, `reportProject`, `reportOverview` |
| `dev time`, estimate calibration | `accountingTime`, `getCalibration` |
| `dev delivery`, `dev delivery apply` | `getDeliveryPolicy`, `putDeliveryPolicy` |
| Initiatives | `createInitiative`, `updateInitiative`, `joinInitiative`, `putWorkstream`, `createInitiativeContract`, `createRisk` |
| Operations log (`log/`) | `reportOperation` |
| `dev watch --wait` | `GET /v1/stream` (`streamEvents`) |

## Options considered

| Option | Trade-off | Verdict |
| --- | --- | --- |
| A. Client parse plus import API (chosen) | The server stays file-system free; the dry run is the same code path | **Chosen** |
| B. Server-side import of an uploaded archive | One request, but the server parses untrusted archives and needs large uploads | Rejected |
| C. Replay devkit commands against the API | No import API, but loses original ids, times and history | Rejected |
| D. A devkit-specific backend API | Tailored, but a second contract to keep | Rejected: one public API |

## Consequences

- The import API is a privileged surface (scope `import`, admin or the member importing their own data).
- The importer must reproduce devkit's audit hash exactly; the Migration engineer pins it to devkit's code with
  recorded fixtures.

> **Amended by [ADR 0025](0025-others-history-and-personal-data-in-shared-records.md)** (2026-12-21): imported
> entries carry the mapped member or placeholder id (`original_member`), never the `user@machine` string, which
> stays in the identity map that erasure scrubs (G-2).
>
> **Amended by [ADR 0030](0030-console-only-flows-and-imported-lesson-confirmation.md)** (2026-12-21): the importer
> records each lesson's author as the member or placeholder it maps to, and confirms the importing member's own
> lessons (D67).
>
> **Amended** (2026-12-21, contract gaps from the importer): ids of 11 characters, note and initiative sections of
> kind other, decisions and `crew/`, and the identity map's digest, in the section below.

## Amendment: what the importer met in real repositories

### Ids of 11 characters

devkit wrote 5-character time parts until 2026-12-16, so most real work item and plan ids have 11 characters after
the prefix (1,194 of 2,016 items and 228 plans in the developer's repository). Work item ids are
`^[A-Z]{1,3}-[0-9a-z]{11,13}$` and plan ids `^P-[0-9a-z]{11,13}$` everywhere they appear (openapi.yaml,
mcp-tools.json, the `human_id` checks of data-model.md), as lesson ids already were. The change only widens what is
accepted; uniqueness stays the database's.

### Sections and decisions

A devkit note or initiative README holds sections the four named kinds do not name. A section of kind **other**
keeps each of them, with its own title, version and conflict check (D130):

- Its key is `other-<slug>` (`^other-[a-z0-9][a-z0-9-]{0,59}$`), chosen by the writer and never renamed: the
  importer slugs the heading and adds `-2`, `-3` on a clash. The title is separate (1 to 120 characters, one line,
  no control characters), required on the first write and renamable later (D132).
- A note or an initiative holds at most 30 of them; the service counts them inside the write's transaction under
  the project's (or initiative's) row lock, so concurrent first writes cannot both pass. Titles go through the
  secret scan on both sides like the text (R32.10) and reach agents only through `sanitize_inline()`.
- `getNote` lists the four kinds in their order, then those of kind other in the order they were first written; its
  Markdown form gives each its title as the heading.
- An initiative keeps its sections the same way (`Initiative.sections`, `updateInitiativeSection`, scope `work`,
  contributor of a member project, D131), for what its fields do not hold.

| devkit section | Project note | Initiative |
| --- | --- | --- |
| Purpose | `purpose` | kind other |
| Goal | kind other | `goal` |
| Scope | kind other | `scope_in`, the whole text (devkit does not split in and out) |
| Current state | `current_state` | `current_state` |
| Decisions and gotchas | `decisions_gotchas` | `decisions_gotchas` |
| Links | `links` | `links` |
| Workstreams | kind other | kind other; the workstream records come from the `projects` front matter (`joinInitiative`) |
| Risks and open questions | kind other | kind other; not parsed into risk records, whose likelihood and impact the text does not give |
| Next steps, any other heading | kind other | kind other |
| Tasks | not imported: devkit generates it from the items | not imported, likewise |
| Session log | session lines (`writeSessionLogLine`), not a section | the same |

**Decisions ride in sections, and `crew/` is skipped (D126).** baton has no record kind for devkit's crew roster or
its numbered crew decisions, and the import adds none: a project's or initiative's decisions arrive as the text of
its Decisions and gotchas section, and the importer parses `crew/` only to list each of its files in the import
report as skipped, with the reason `the crew roster is not imported (D14)`. The record kinds stay `project`, `note`,
`initiative`, `item`, `plan`, `session_line`, `lesson`, `delivery_policy`, `audit_record` and `operation`.

| Option | Trade-off | Verdict |
| --- | --- | --- |
| Kind other with a writer-chosen key (chosen) | One path per owner; the title can change without breaking links | **Chosen** (D130, D132) |
| Import only the four kinds and report the rest | No contract change, but custom sections, Next steps and an initiative's Workstreams and Risks are lost | Rejected |
| The title as the key | No slug, but a rename moves the section and breaks references and the conflict check | Rejected |
| Fold an initiative's extra sections into `current_state` | No new operation, but they lose their own version, title, and conflict check | Rejected (D131) |
| Crew and decision record kinds | Decisions as records, but a second decision model beside baton's own, for history only | Rejected (D126) |

### The identity map's digest

`import.started` carries `identity_map_sha256`, the lowercase hex of
`SHA-256("baton-identity-map-v1\n" || JCS(identity_map))` over the map as the server received it, computed by the
server and never taken from the client ([events.md](../../contracts/events.md)). An admin's non-dry-run
`createImport` with step-up is the approval of the map, and the digest journals what was approved (C-MG-02, D125).
It verifies only until erasure scrubs the map; a journal export carries it out of the organization, and for a map of
one entry it can confirm a guessed `user@machine`. A keyed digest would remove that, but auditors outside baton
could not verify it, so the plain digest stays, on the advice of the Security engineer (The Keymaker).

### Consequences of the amendment

- The Database engineer (Dozer) adds a revision: the widened `human_id` checks, `note_sections.section` and `title`
  with `note_sections_title_ck`, and `initiative_sections`.
- The Senior engineer (Neo) widens the portfolio's section names to the key pattern and adds the title, the limit of
  30, `Initiative.sections` and `updateInitiativeSection`; the item and plan id patterns of the server's web models
  and OpenAI tools widen to 11 characters.
- The Migration engineer (The Trainman) maps sections by the mapping table of this amendment, writes `other-<slug>` keys, and reports
  `crew/` as skipped.

> **Amended by [ADR 0047](0047-places-person-confirmations-and-chain-breaks.md)** (2026-12-21): decision 5's chain breaks travel with `createImport` (`ImportCreate.chain_breaks`: file, first bad line and kind); the server keeps them in the report as sent and refuses a batch with an audit record of a reported file at or after its first bad line (`import-chain-broken`).
>
> **Amended** (2026-12-22, D220): one machine's month is one chain across its files: the month file
> `audit/<user>@<machine>/YYYY-MM.jsonl`, then its day files `YYYY-MM/YYYY-MM-DD.jsonl` and held days
> `YYYY-MM/YYYY-MM-DD.held.json`, in that string order. `ImportCreate.chain_breaks[].file` names any of the three (a
> held day with `first_bad_line` 0), and a record past a break is one of that file at or after its first bad line or
> of a later file of the same chain.
>
> **Amended** (2026-12-22, D337, D339; spec P-iiat2zghbmoc): an open import that will not complete ends with
> `abandonImport` (its starter or an admin; `import.abandoned`), and `createImport` with one open answers 409
> `import-open` naming who started it, so the importer resumes its own import of the same source and dry run whatever
> its commit. A re-sent audit record behind its chain's head counts `unchanged` when this import already applied it
> (its source id `audit:<hash>` is in `import_records`, which a dry run keeps nothing of; no new column). The server
> re-derives an `unchecked` link and a cleaned record only from what it can check; each `imported.audit_record`
> carries `hash_checked` and `link_checked`, the report counts `unverified_audit_records`, reads show a record with a
> false flag as not verified by baton, and `ImportCreate.refuse_unverified` refuses such records instead.
>
> **Amended** (2026-12-24, D748): a resumed import keeps the identity map it opened with, so a machine found since
> (a new hostname of a member's machine, a teammate's trail the member now maps) left the person only abandoning the
> import and running it again. Every `Import` answer now carries its `identity_map` and a `version`, and
> `updateImport` (`PATCH /v1/imports/{importId}`, `base_version` or `If-Match`) replaces an open import's map whole,
> under createImport's rules (a member maps only to themself; an admin's map of others needs a recent sign-in). An
> identity whose records the import already applied keeps its member (422 `validation` at `/identity_map/<identity>`),
> because a machine's audit trail is one member's chain (D635); batches applied before the change keep what they
> applied. `import.map_changed` journals the new map's digest and counts, never an identity. Only the starter and
> admins read an import, so the map reaches no one else. Rejected: a merge patch of map entries (a client could not
> remove an identity it mapped by mistake, and the digest would cover a map no client sent), and a second
> `createImport` with a new map (one open import per organization, D337, so it would answer `import-open`).
