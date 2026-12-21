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
   not imported (D14; images are out of scope).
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
