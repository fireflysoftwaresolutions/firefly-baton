# ADR 0025: Others' activity history, personal data out of hashed records, and the member's export

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** Software architect (The Architect), with the Compliance reviewer (Persephone); approval: the tech
  lead (Morpheus)
- **Applies:** D51 and D52 (gap G-1), D55 (DB-7, G-11), the compliance gaps G-2, G-3 and G-6, the threat model's
  TM-20 and C-BE-29, C-BE-30, C-DB-07
- **Amends:** [ADR 0015](0015-devkit-importer-and-backend-contract.md), [ADR 0016](0016-personal-data-erasure-and-retention.md),
  [ADR 0017](0017-sessions-lanes-and-host-sessions.md)

## Context

The DPIA ([docs/compliance/dpia.md](../compliance/dpia.md)) rates monitoring of working time as its highest risk
(R1). D21 keeps per-member time visible to the member only, but `listSessions` and `listJournalEntries` accepted a
filter on any member for anyone who could see the project, and ended sessions keep their start, end, and last
activity times, so a colleague could rebuild another person's working day (G-1). Two values in hashed journal
content could never be erased: the `user@machine` identity of imported entries (G-2) and the SHA-256 of a commit
author's email, which is reversible by guessing (G-3, TM-20). The member's export lacked the information article
15(1) requires (G-6), and its download rule said "24 hours" in the data model, "7 days" in the console design and
"once" in the controls (G-11).

Forces: handoffs need recent sessions of others; admins and auditors sometimes must investigate one person's
activity, and that access must itself be visible; the journal's hashed content never changes, so whatever enters it
stays for the retention period; the export must be complete for its member and useless to anyone else.

## Decision

1. **Others' sessions: live and for 24 hours (D51).** `listSessions` returns another member's sessions only while
   they are live and for 24 hours after they end; a member's own sessions without that limit. The live stream keeps
   its 2-hour window.
2. **Member-filtered history needs a role and a reason.** A `member` or `device` filter of `listSessions`, and a
   `member`, `agent`, `device` or `session` filter of `listJournalEntries`, that names another member (or that
   member's agent, device or session) needs the `admin` or `auditor` role and an `X-Baton-Access-Reason` header of
   10 to 500 characters. Before the answer, in its own transaction, baton appends `access.member_history_read`
   (subject: the member read about; payload: the operation, the filter names, the reader's role; the reason as a
   text). A session filter on a session the caller may list anyway (live, or ended within 24 hours) needs neither.
   Unfiltered queries by project, item, path or type stay open to the project's readers.
3. **No personal identifiers in hashed content.** Imported entries carry `original_member`, the id of the mapped
   member or of the import placeholder, never the `user@machine` string; the string lives only in the import's
   identity map and the placeholder member, which erasure scrubs (G-2). Commit records carry `author`, a member id
   or `null`: the post-commit hook still sends `author_email_sha256` (SHA-256 of the trimmed, lowercased author
   email), the server matches it against members' verified emails and discards it; no email or hash of one is
   stored, logged or journaled (G-3). A catalog lint over [events.md](../../contracts/events.md) fails on payload
   fields named like personal values (CO-02).
4. **The export: one download, within 24 hours, by the member (D55, G-11).** An export stays downloadable for 24
   hours after it completes. `createDataRequestLink` issues a 256-bit reference, stores only its SHA-256, and returns
   the link once; `downloadDataRequestArtifact` streams the artifact to the member's own authentication with that
   reference, once, then deletes it (`data_request.downloaded`); an export never downloaded is deleted after 24
   hours (`data_request.expired`). Every other case answers 404.
5. **The export carries article 15(1) information (G-6).** The artifact (`MemberDataExport`) has a `processing`
   section built at generation time from the organization's `privacy_notice` settings and its retention and surface
   settings: controller and contact, the notice's URL and version, purposes with their legal basis, categories with
   their source and retention, recipients (each vendor cloud reached through a surface the member used included),
   the rights, and the statement that baton makes no automated decisions about people. Restriction and objection
   stay requests to the privacy contact in v1.

## Options considered

| Option | Trade-off | Verdict |
| --- | --- | --- |
| A. Others' sessions live and 24 hours; member filter for admins and auditors with a reason, journaled (chosen) | Handoffs keep working; investigations stay possible and visible; colleagues cannot rebuild a day | **Chosen** (D51, D52) |
| B. Keep the API and rely on the usage policy (D51 option B) | No work, but the DPIA's highest risk stays medium to high | Rejected |
| C. Keep a keyed HMAC of the author email outside hashed content | Attribution of commits by unknown authors, but one more personal value to manage and erase | Rejected; a member id or null suffices for coordination |
| D. Keep `user@machine` in hashed payloads for fidelity to devkit | Exact provenance, but a name that erasure can never remove | Rejected (R9.8) |
| E. A reusable download link valid 7 days (D55 option B) | Convenient, but a forwarded link works for a week | Rejected |
| F. The download link in the completion notice | One step fewer, but the inbox and notices would store the reference in clear | Rejected for the two-step link |

## Consequences

- A team lead who is neither admin nor auditor sees colleagues' recent sessions but not their history; the console
  explains why. Admin and auditor reads of a person's history appear in the organization chain.
- The journal can no longer show who authored a commit when that person is not a member; the commit's sha remains,
  and the git history has the author.
- `ChangelogEntry.original_actor` is resolved at read time from the original member and the identity map, and shows
  the pseudonym after erasure.
- The console's data request screen says "ready within 1 hour; one download within 24 hours" and must ask for the
  link right before the download ([docs/design/console.md](../design/console.md) needs that change; it is not this
  record's file).
- Organizations fill in `privacy_notice` before the team rollout; an export without it carries `notice: null` and
  the rest of the section.
