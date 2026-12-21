# Compliance controls: obligation, requirement, control, test

Each obligation that applies to firefly baton v1, mapped to the requirement that carries it, the control in the
code or the deployment that meets it, and the test that fails when the control is missing. Security controls
(`C-…`) are defined in [../security/controls.md](../security/controls.md); this page adds the compliance controls
(`CO-…`) and the gaps. Context: [processing-notice.md](processing-notice.md), [dpia.md](dpia.md),
[licenses.md](licenses.md).

**Status:** _designed_ (in the requirements or contracts; build and test it as written), _gap_ (needs a change
named here), _decision_ (needs the tech lead, and counsel where a question id is given), _controller_ (the
deploying organization's duty, outside the code).

## Privacy and data protection (GDPR, and Spanish labor and data protection law where named)

| Id | Obligation | Requirement | Control | Test (fails without the control) | Owner | Status |
| --- | --- | --- | --- | --- | --- | --- |
| CO-01 | Data minimization (art. 5(1)(c)): no contents | R9.7, NFR-11 | Hook parsers keep only allowlisted fields; journal payload schemas have no content fields; tool results never carry file contents, diffs, prompts, transcripts or command lines | AC-47; parser fixture test: a payload with `content`, `diff`, `prompt` or `command` fields is recorded without them | DevEx engineer (Kid), Backend engineer (Tank) | designed |
| CO-02 | Data protection by design (art. 25): personal data outside hashed content | R9.8, ADR 0016 | Entries name people by id; free text through `TextStore` commitments; `device.renamed` carries no name | Catalog lint over `contracts/events.md`: a payload field named `*name*`, `*email*`, `*actor*` or `*_sha256` of a personal value fails unless allowlisted | Backend engineer (Tank) | designed; see G-2, G-3 |
| CO-03 | Erasure (art. 17) without breaking the record | R9.10, ADR 0016 | Pseudonym `former member N`; identity cleared with a salted subject hash kept, devices renamed, text bodies and salts deleted, search rows deleted, `member.erased` in the organization chain | AC-45, EC-31: after erasure `baton journal verify` passes and no erased string is found in any table | Backend engineer (Tank), Database engineer (Dozer) | designed |
| CO-04 | Erasure reaches every copy (art. 17) | R9.10 | C-DB-08: idempotency bodies, session notices, inbox items, live events, import identity map and report, placeholder identities | e2e AB-63 | Database engineer (Dozer) | designed |
| CO-05 | Erasure and backups (art. 17, art. 32) | NFR-5 | C-DB-09: backups at most 30 days; restore re-applies every `member.erased` before writes open | Monthly restore drill with a canary erasure | Database engineer (Dozer), Release engineer (Link) | designed |
| CO-06 | Answer erasure within one month (art. 12(3)); refusal grounds (art. 17(3)) | NFR-11 | `data_requests.due_at` = request + 30 days; admin approval (C-BE-08, fresh sign-in); a legal hold refuses with `legal-hold`; a refusal keeps its reason | Integration: an erasure under legal hold answers 409 `legal-hold`; `due_at` equals 30 days after creation | Backend engineer (Tank) | designed; see G-4, G-5 |
| CO-07 | Access and portability (art. 15, art. 20) | NFR-11, C-BE-29 | Export as JSON within 1 hour, for the member only, covering every category of the notice | e2e: the export holds one non-empty section per category of [the inventory](processing-notice.md#what-baton-records) and nothing of another member | Backend engineer (Tank) | designed; see G-6, G-11 |
| CO-08 | Rectification (art. 16) | NFR-11 | `updateMember`: a member changes their own name and time zone; `updateDevice` renames; corrections to records are new entries | Contract test: a member renames self (200) and cannot rename another (403) | Backend engineer (Tank) | designed |
| CO-09 | Restriction (art. 18), objection (art. 21) | — | v1: the privacy contact handles them by hand (notice says so); next release: data request kinds `restriction` and `objection` | — | Controller | gap (G-6) |
| CO-10 | Storage limitation (art. 5(1)(e)) inside the database | NFR-10, D13, R9.9 | Retention jobs per table ([data-model.md](../architecture/data-model.md#retention-partitions-and-erasure)); legal hold stops journal removal; checkpoints keep the rest verifying | AC-49; one integration test per table with the database clock moved past the limit | Database engineer (Dozer), Backend engineer (Tank) | designed |
| CO-11 | Storage limitation outside the database | NFR-10 | Reverse proxy access logs 14 days; Keycloak user and admin events expire within 14 days or are off; observability backend retention set and written into the notice | Deployment check in the release checklist: each value read from the running configuration | Release engineer (Link) | gap (G-8) |
| CO-12 | Purpose limitation and employee monitoring limits (art. 5(1)(b), art. 88; Workers' Statute art. 20.3, LOPDGDD art. 87) | D21, R36.2, R36.3, R36.6 | Per-member time and agent time only to the member; any figure shown to others over at least 3 members, else `{"suppressed": "fewer than 3 people"}`; no rankings | AC-129, AC-130, AC-157, C-SN-03 | Backend engineer (Tank), Senior engineer (Neo) | designed |
| CO-13 | The same limits for session and journal history | D21 (extension needed) | Other members' sessions listed live only (plus those that ended in the last 24 hours, for handoffs); a `member` filter on another member in `listJournalEntries`, `listSessions` and `exportJournal` only for admins and auditors, with a reason, journaled as an access entry | Contract test: a contributor's `listSessions?member=<other>` returns only live sessions; `listJournalEntries?member=<other>` answers 403; an admin's query appends one access entry | Software architect (The Architect), Backend engineer (Tank) | decision (G-1) |
| CO-14 | No automated decisions about people (art. 22) | R36.2 | baton decides claims by fixed rules a person can override; no scoring of people | Review of each release's feature list | Tech lead | designed |
| CO-15 | Minimize what reaches AI vendors | R38.13, D31, D44 | Surface families off by default; a disabled surface answers 403; `baton_search` and `baton_plan_get` behind the surface switch | AC-169; C-AI-06 (e2e AB-60) | AI engineer (Rama-Kandra) | designed |
| CO-16 | Minimize what local hooks send to vendors | NFR-11 | v1: the notice and member guidance state it. Next release: field-level redaction (R38.18) and an organization setting for how agent-facing text names people | — | Tech lead | gap (G-9) |
| CO-17 | Logs without personal data | NFR-14 | C-BE-22 redaction; member ids only | AC-148 | Backend engineer (Tank) | designed |
| CO-18 | IP address minimization | NFR-10 | Device approval keeps the IP country only; notices show country and network | C-BE-05 tests | Backend engineer (Tank) | designed |
| CO-19 | Device names are often personal hostnames | NFR-11 | Proposed device names default away from the hostname (C-BE-05) | Unit: the proposed name never equals the machine's hostname | DevEx engineer (Kid) | designed |
| CO-20 | Import: lawful and minimal (art. 5, art. 14) | R32.3, R32.11 | Admin approves the identity map (C-MG-02); placeholders scrubbed on erasure (C-DB-08); retention counted from import with the count in the report (AC-154) | AB-65, AC-154 | Migration engineer (The Trainman) | designed; see G-2, G-17 |
| CO-21 | Security of processing (art. 32) | NFR-15 | [../security/controls.md](../security/controls.md) | As listed there | Security engineer (The Keymaker) | designed |
| CO-22 | Breach notification within 72 hours (art. 33, art. 34) | — | A breach procedure fed by journal verification alerts, compromised-token annotations and access refusals | Tabletop exercise before the team rollout | Tech lead, Controller | gap (G-15) |
| CO-23 | DPIA before the team rollout (art. 35) | NFR-11, product owner's v1 gate | [dpia.md](dpia.md) completed, counsel's answers recorded, signed | Release checklist item | Controller | controller |
| CO-24 | Record of processing (art. 30) | — | Entry in [dpia.md](dpia.md#record-of-processing-article-30) | — | Controller | controller |
| CO-25 | Processor contracts (art. 28) | — | Agreements with the hosting, backup and identity provider hosts | — | Controller | controller |
| CO-26 | Workers' representatives (Workers' Statute art. 64.5; LOPDGDD art. 87.3) | — | Inform or consult before rollout, as counsel advises (Q1) | — | Controller | decision (Q1) |
| CO-27 | Erasure beyond baton | NFR-11 | Runbook: delete the Keycloak user; tell the member what remains with vendors and on devices; confirm the backup window | Runbook dry run in the restore drill | Release engineer (Link), Controller | gap (G-7) |
| CO-28 | Cookies and device storage (ePrivacy art. 5(3)) | — | Only strictly necessary storage: the `__Host-` session and CSRF cookies, the CLI's credential store entries and data folder; no analytics; nothing in browser storage (C-FE-06) | C-FE-06 test; a console test that sets no other cookie | Frontend engineer (Trinity) | designed |
| CO-29 | Right to digital disconnection (LOPDGDD art. 88) | — | v1 sends nothing outside the app; email digests (next release, R37.8) stay off by default and respect the member's time zone and hours | Review when R37.8 ships | Senior engineer (Neo) | designed |
| CO-30 | Transparency before first use (art. 13) | NFR-11 | Organization settings `privacy_notice_url` and `privacy_notice_version`; the console shows the notice at first sign-in and after each new version; `baton login` prints its link; the first briefing of a connector session carries one line with the link; members record the version they saw (not consent) | e2e: a member without the current version sees the notice before the board; `baton login` output contains the URL | Software architect (The Architect), Frontend engineer (Trinity), DevEx engineer (Kid) | gap (G-10) |
| CO-31 | The notice names the surfaces turned on and their vendors | NFR-11, R38.13 | Turning a surface family on asks the admin to confirm the notice version that lists it; the `surface.enabled` entry records that version | Contract test: enabling a surface without a notice version answers 422 | Backend engineer (Tank) | gap (G-10) |

## Licenses

| Id | Obligation | Control | Test | Owner | Status |
| --- | --- | --- | --- | --- | --- |
| CO-41 | Apache-2.0 4(a): the license with every copy | Each `firefly-baton-*` wheel and sdist contains `LICENSE` | Release check: `unzip -l` of each wheel lists `LICENSE` | Release engineer (Link) | gap |
| CO-42 | Apache-2.0 4(d): keep dependencies' notices | The image keeps every `dist-info`; the build writes `THIRD-PARTY-NOTICES` from the installed metadata; SBOM (C-CI-07) | Release check: the file names pyfly, prometheus_client and structlog with their notices | Release engineer (Link) | gap |
| CO-43 | baton's copyright and brand exclusions | Root `NOTICE`: copyright holder, Manrope (OFL-1.1), Lucide (ISC), Firefly marks excluded from the Apache-2.0 grant | File present and reviewed by counsel (Q-L1) | Tech lead | decision (Q-L1) |
| CO-44 | MIT, ISC, Apache-2.0 notices in the browser bundles | Angular `extractLicenses` on; the self-contained MCP App file carries the notices or a link to them | Build test: `3rdpartylicenses.txt` exists and names `@angular/core`; the MCP App HTML contains the notice block | Frontend engineer (Trinity) | gap |
| CO-45 | OFL-1.1 and ISC: license with fonts and icons | The console build copies `OFL.txt` next to the font files and `icons/LICENSE` next to the sprite | Build test on the `dist/` tree | Frontend engineer (Trinity) | gap |
| CO-46 | GPL and LGPL source for the base image | Before publishing the image outside Firefly: source links for the Debian packages at the SBOM's versions | Release checklist item | Release engineer (Link) | decision (Q-L2) |
| CO-47 | No proprietary components redistributed | The image and wheels never include the `claude-agent-sdk` extra (its bundled Claude Code binary is Anthropic's) | Release check: the image's package list has no `claude-agent-sdk` and no `_bundled/claude` | Release engineer (Link) | gap |
| CO-48 | Only compatible licenses enter the tree | Allowed list in [licenses.md](licenses.md#how-to-check-again); any other license needs the Compliance reviewer | CI step: the metadata listing fails on a license outside the list | Release engineer (Link) | gap |

## Gaps

"Before rollout" gaps block the team rollout under the product owner's gate; the others are tracked for the next
release.

| Id | Gap | Why it matters | Proposed change | When |
| --- | --- | --- | --- | --- |
| G-1 | D21 covers accounting only. `listSessions` and `listJournalEntries` accept `member=<anyone>` for every member who may see the project, and ended sessions keep start, end and last activity times, so any colleague can rebuild another person's working timeline | Monitoring of working time (DPIA R1); defeats the purpose of D21 | CO-13 | Before rollout (decision for the tech lead with the Product owner and the Software architect) |
| G-2 | Imported entries carry `original_actor: str` (`user@machine`) in hashed journal payloads (`contracts/events.md`) | Personal data that erasure can never remove (R9.8) | Replace with the mapped member or placeholder id; keep the string only in the identity map, which C-DB-08 scrubs | Before rollout (contract change) |
| G-3 | `author_email_sha256` of commits sits in hashed content (`contracts/hooks.md`, `openapi.yaml`; threat model TM-20) | Reversible by guessing; never erasable | Map to a member id, or a keyed hash outside hashed content | Before rollout (contract change, already listed by the Security engineer) |
| G-4 | Erasure deletes every text the member authored, including plan bodies, item descriptions, notes and lessons, and agents' text counts as the member's | Work records disappear when a person leaves; counsel may find authorship pseudonymization enough for work product | Classify `texts.field` into personal text (deleted) and work product (kept, author pseudonymized), after Q4 | Before rollout (decision, Q4) |
| G-5 | "After the retention the security purpose needs" (ADR 0016, NFR-11) has no value | The erasure deadline cannot be computed or tested | Organization setting `erasure_delay_days`, default 0; a delay needs an article 17(3) reason recorded on the request | Before rollout (decision, Q4) |
| G-6 | The export holds the data but not the article 15(1) information (purposes, recipients, retention, source, rights); restriction and objection have no workflow | Incomplete access answer | Add a `processing` section to the export from the organization's notice settings; handle restriction and objection by hand in v1 | Export section before rollout; workflow next release |
| G-7 | Erasure does not reach Keycloak, vendor accounts or devices | Members expect erasure to be complete | Erasure runbook (CO-27) and the notice's list of what erasure does not reach | Before rollout |
| G-8 | No retention is set for observability data, Keycloak events or the reverse proxy outside the database | Storage limitation | Deployment defaults in `deploy/` and the deployment guide (CO-11) | Before rollout |
| G-9 | The local hooks of Claude Code and Codex send colleagues' names and framed text to vendors with no organization switch (D31 covers MCP-only surfaces) | Disclosure under consumer terms (DPIA R2) | Notice and guidance now; redaction and name settings next release (CO-16) | Next release |
| G-10 | No mechanism shows the processing notice before first use, or ties a surface to the notice that names it | Article 13 timing | CO-30, CO-31 | Before rollout |
| G-11 | The export download is "valid for 24 hours" in the data model, "valid 7 days" in the console design, and "downloaded once" in C-BE-29 | One of them is wrong; the test cannot be written | The Software architect picks one (recommended: once, within 24 hours) | Before the export is built |
| G-15 | No personal data breach procedure | 72-hour notification | CO-22 | Before rollout |
| G-17 | An import turns every unmapped `user@machine` into a placeholder member, including people who never join | Data of non-members kept for the journal's retention | The import drops or pseudonymizes non-member identities unless the admin keeps each with a reason; Q6 | Before importing a handoff repository shared by several people |
| G-L | Licensing: no root `NOTICE`, no `LICENSE` in the wheels, browser bundle notices, the brand mark exclusion, base image sources | Apache-2.0, OFL and GPL duties when baton is distributed | CO-41 to CO-48 | Before the first publication (PyPI, image, public repository) |

## What needs counsel

The questions are in [dpia.md](dpia.md#questions-for-counsel) (Q1 to Q9) and
[licenses.md](licenses.md#questions-for-counsel) (Q-L1 to Q-L3). The code and this page take no position on them;
each control that depends on an answer is marked _decision_.
