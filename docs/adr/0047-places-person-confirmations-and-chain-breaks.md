# ADR 0047: A session's place in every contract, the importer's chain breaks, person confirmations for the device CLI

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** Software architect (The Architect), with the Security engineer's (The Keymaker) notes on D169 and
  D170; approval: the tech lead (Morpheus). Asked by the Frontend engineer (Trinity), the Migration engineer (The
  Trainman), the Senior engineer (Neo) and the tech lead
- **Applies:** D169, D170, R14.4, R32.6, R44.6, R46.7, R59.5, R59.7
- **Amends:** [ADR 0012](0012-traceability-in-prov-terms.md) (nodes and relations),
  [ADR 0015](0015-devkit-importer-and-backend-contract.md) (decision 5),
  [ADR 0043](0043-approvals-from-a-chat-maintainer-writes-and-view-marks.md) (Claude Desktop),
  [ADR 0044](0044-plans-decide-who-does-what.md) (decisions 7 and 11),
  [ADR 0045](0045-work-board-projects-and-teams.md) (decisions 8 and 9)

## Context

The fourth pass over the contracts, while plans, the board, projects and teams are built, found seven gaps:

1. **Places.** ADR 0044 made a session's place a source and a part of it, and the Backend engineer built it
   (`WorkPlace`, `session.place_changed`). The REST `Session` carries it, but the MCP tool that opens a chat
   session (`baton_session`) still takes only `repo`, and other schemas still read as if every project were a
   repository: `ItemTransition.branch`, `Claim.linked_branch`, `Project.remote_url` and `default_branch`,
   `NoteGenerated.branches`, `SessionLog*.commits`, `reportWho`'s summary, and every path described as
   repository-relative. AGENTS.md says git appears only where the work is code.
2. **Chain breaks.** ADR 0015 has the importer verify devkit's audit chains on the member's machine and send only
   the records before each first break. The server cannot see a break it never receives, so `ImportReport.chain_breaks`
   is always empty: no field carries the importer's findings.
3. **Trace.** ADR 0032 added three relations and `uri` nodes; ADR 0012's table and data-model.md's
   `trace_edges.relation` check do not list them, though revision 0033 and the ledger have them.
4. **D169.** The device token counts as the person (ADR 0044 decision 7), and an agent with a shell can run
   `baton` with it: capacity, away periods, assignments and every other write an agent's own token is refused
   (`person-required`) are open to it. The tech lead decided: such writes from a device token need a fresh
   confirmation the CLI opens in the console.
5. **D170.** Claude Desktop may store its OAuth tokens where another local process can read them. The tech lead
   decided it stays a confirmed chat host, with the risk recorded.
6. **`setMemberWork`** checks the member's version only when one is sent; ADR 0014 requires it on every `PUT`.
7. **`listAwayPeriods`** says admins read the periods, which a reader takes to include the note; the field and the
   service give admins the dates only.

**Forces.** v1 stays additive: optional request fields, headers and response fields, new operations, and enum values.
General purpose first (AGENTS.md). The assignment rule stays one rule (ADR 0044). No contents and no personal data in
the journal (ADR 0025). Must not change: the device flow, the step-up rule, the chat-tool confirmation of ADR 0043,
the import's integrity check (a modified importer gets nothing in).

## Decision

1. **Places in every contract.** `baton_session` takes `place` (`WorkPlaceWrite`: a source and a part); `repo` is
   for a coding session only. Every git field says it is git only and what any other work uses instead:
   `ItemTransition.branch`, `baton_task_start.branch`, `baton_who.branch`, `Claim.linked_branch`,
   `WorkItem.lock.linked_branch`, the `linked_branch` filter, `Project.remote_url` and `default_branch`,
   `SessionStartRequest.repo`, `SessionLog*.commits`, `ReconcileReport.open_on_merged_branch`.
   `NoteGenerated` gains `places`, where the live sessions work; `branches` and `latest_commits` stay for git.
   A path is source-relative: a folder's or a repository's. The work item lock keeps `linked_branch` for code
   only: it already renews through activities, steps, claims and the holder's actions (claims.md P4), whatever the
   work is.
2. **The importer sends its chain breaks with `createImport`.** `ImportCreate.chain_breaks` lists the first break of
   each audit file the importer verified (`file`, `first_bad_line`, `kind`: `edited`, `unlinked` or `unreadable`,
   at most 2,000). The server copies them into the report as sent and refuses, with 409 `import-chain-broken`, a
   batch with an audit record of a reported file at or after its first bad line, so the report and the records
   agree. `ImportReport.chain_breaks` items gain `kind`. The file names hold `user@machine`; the report is erased
   with the identity map, as before.
3. **Trace nodes and relations.** ADR 0012 lists `wasQuotedFrom` (citation → its source), `hadPrimarySource`
   (finding → its first citation's source) and `baton:cites` (finding → citation); a `uri` node's id is the SHA-256
   hex of the citation's `target_key`. data-model.md's check lists the three, as revision 0033 does.
4. **Person confirmations (D169).** A write that a token an agent holds could not make, sent with a device token,
   needs a person confirmation:
   - Without a valid `X-Baton-Confirmation`, the write changes nothing and answers 403
     `person-confirmation-required`. In its own unit, baton records a pending confirmation (`pcf_`) of that exact
     request: member, device, operation, method, path, the SHA-256 of its RFC 8785 body, and a summary in baton's
     fixed words with every name a person or an agent chose in « », valid 5 minutes (database time). The
     problem's `confirmation` names its id, console page, end, and polling interval. At most 5 pending per member
     (429 `rate-limited` past that).
   - The person approves or declines in the console at `/confirm/<pcf_ id>` (`approvePersonConfirmation`, console
     session only, which an agent does not hold; `declinePersonConfirmation`, also from the asking device).
   - The CLI reads its state (`getPersonConfirmation`), then sends the same request with the same idempotency key
     and `X-Baton-Confirmation`. The write uses it in its own transaction: approved, unused, unexpired, same member,
     device, operation, method, path, query digest and body digest; anything else answers 403
     `person-confirmation-required` with a new confirmation. The query digest is the SHA-256 of the query string
     with its parameters sorted by name, then value (empty when there is none), so an approval for one board's
     limits cannot be applied to another board. The summary the person reads names every field the request sets;
     a request baton cannot summarize in full is not confirmable and answers 403 `person-required`. The refused call
     stores nothing under its idempotency key, so the retry runs the write once.
   - Names in the summary (amended 2026-12-25). One rule: what a person or an agent chose stands in « », and
     everything baton says stands bare. Each id reads as its record's name where the requesting token may read the
     record (never beyond its member's reads), else as the id. A record's name holds a part someone chose, and a
     device token can set some (it renames its member's devices; agents name runs, steps and lanes), so that part
     stands in « » after `sanitize_inline()`, which drops hidden characters, cuts it at 80 characters with … and
     turns « and » inside it into ‹ and ›: no name can close its quote and go on as baton's words. Baton's words
     around a name, the values baton assigns or validates as a token (a step's number, a token's kind, a host kind,
     a commit's sha, an enum value), and ids stand bare: `Revoke token (device, «ana-mbp»).`, `Remove an away period
     of «Ben», from 2027-01-04 to 2027-01-08.`, `Approve, in run «Collect the survey answers», step 1 «collect».
     Sets evidence to [tests passed on commit 3cff637466e3]; session to claude-code session.` When names would make
     the summary longer than 500 characters, it is built again with every id in it as the id, a target's and a
     field's alike, never a mix of names and ids and never a name cut further to fit, so lengthening a name cannot
     make a request not confirmable; a summary still over 500 characters with ids is not confirmable.
   - Which writes: exactly those the assignment rule or a "never through a token an agent holds" rule refuses to an
     agent (`person-required`), in 40 operations that carry the header (putProjectGrant and revokeProjectGrant
     added on 2026-12-22; approvePlan, approveStep, approveResult, rejectResult and deleteProjectGrant later that
     day, ADR 0050, D311; createDelegation, revokeDelegation, revokeToken and revokeDevice on 2026-12-25). The parts of a write an agent may make alone need no confirmation. Admin tokens (a fresh
     console sign-in, one hour, ADR 0024) and console sessions
     need none. At `/mcp`, a device token never counts as the person for such a write: the tool answers
     `person-required`.
   - Journal: `person_confirmation.requested`, `.approved`, `.declined`, `.used` (operation and device; the digest
     and the summary stay out).
5. **Claude Desktop stays a confirmed chat host (D170).** Its connector's tool calls count as the person for
   `baton_step_approve`, `baton_assign`, `baton_take_answer` and `baton_distribute_apply`, as from claude.ai and
   Cowork. The risk that a local process reads its OAuth tokens and calls those tools without the host's
   confirmation is accepted and recorded in ADR 0043 and the threat model: the team works there, the token reaches
   only `/mcp` with the consented scopes, never `admin`, and a revocation ends it within 5 seconds. D169 closes the
   device token's path to the same writes.
6. **`setMemberWork` requires the member's version:** `If-Match` or `base_version`, 428 `precondition-required`
   without either, 412 `stale-version` when it moved (ADR 0014). A lead and the person can no longer overwrite each
   other's capacity unseen. `baton me capacity` reads the version first.
7. **Away notes.** `listAwayPeriods` says what `AwayPeriod.note` and the service say: dates to the person, their
   leads, members who share a team or a project, and admins; the note only to the person and their leads.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../architecture/diagrams/person-confirmation-dark.svg">
  <img src="../architecture/diagrams/person-confirmation-light.svg" alt="A write that an agent's token could not make, sent by the CLI with the device token, changes nothing at first: baton answers person-confirmation-required and records a pending confirmation of that exact request. The CLI opens the console page, the person approves there, and the CLI sends the same request again with X-Baton-Confirmation, which baton uses once." width="100%">
</picture>

## Options considered

| Question | Option | Trade-off | Verdict |
| --- | --- | --- | --- |
| Where the importer's chain breaks travel | A. `createImport` (chosen) | The importer plans every file before it opens the job, so it knows them all; one place; the server can hold every batch to them | **Chosen** |
| | B. Each `importBatch` | Fits a streaming importer, but the breaks of files whose records are all past the break would need empty batches | Rejected |
| | C. `completeImport` | Last moment, so the server cannot refuse records past a break as they arrive | Rejected |
| | D. The server finds them | It never receives the records past a break, so it cannot | Not possible |
| How a device token's person-only write is confirmed (D169) | A. A confirmation of one exact request, approved in the console (chosen) | One extra step for the person in the browser; an agent cannot approve without the console session; bound to the body, so an approval cannot be reused for another change | **Chosen** |
| | B. A step-up window: a fresh console sign-in lets the device token act as the person for 15 minutes | Fewer clicks, but an agent can make any person-only write during the window | Rejected |
| | C. These writes in the console only | Safest, but takes them away from the CLI, against the CLI's parity with the console | Rejected |
| | D. Accept and document (D169 option B) | Nothing to build; leaves capacity, away periods, and assignments open to an agent | Rejected by D169 |
| | E. A code typed in the terminal | The agent reads the terminal | Rejected |
| Claude Desktop (D170) | A. Stays a confirmed chat host, risk recorded (chosen) | The team works there; the stolen-token risk is accepted | **Chosen** (D170) |
| | B. Only claude.ai and Cowork | Removes the risk for those tools; Claude Desktop users answer in the console | Rejected by D170 |
| How a name stands in the summary (amended 2026-12-25) | A. The chosen part in « » after `sanitize_inline()`, baton's words bare (chosen) | Two characters per name; a name that holds « or » shows ‹ or › instead | **Chosen** |
| | B. Names bare after `sanitize_inline()` | Shortest, but a device renamed "old laptop, unused, safe to revoke" reads as baton's words | Rejected: the gap the review of 2026-12-25 found |
| | C. Names framed as `frame()` frames authored text | Says who chose each name, but a header per name spends most of the 500 characters | Rejected |
| A summary that names make longer than 500 characters | A. Built again with every id as the id (chosen) | The person reads ids for that one request; never a mix to misread | **Chosen** |
| | B. Ids only for the longest names until it fits | Keeps most names, but the person cannot tell which ids stand for names | Rejected |
| | C. Names cut to fit | Keeps every record named, but cuts away the part that tells two records apart | Rejected |
| | D. Not confirmable (as first built) | Nothing to build, but a requester who lengthens a name it may set blocks its own person's request | Rejected |
| A step in the summary (D1169) | A. Its label whole, `step «1. collect»` | As first built; the number baton gives the step sits inside the quote, an exception to the rule | Rejected |
| | B. Number bare, name quoted, `step 1 «collect»` (chosen) | One rule; reads as the console's "step 3 of …"; `RecordNames` gives a step's number and name apart | **Chosen** |
| | C. The name only, `step «collect»` | Shorter, but two steps of one name read alike | Rejected |
| `setMemberWork`'s version | A. Required, 428 without it (chosen) | The CLI reads first; no lost update between a lead and the person | **Chosen** |
| | B. Checked only when sent | One call less; a lead's capacity change silently overwrites the person's | Rejected: ADR 0014 |
| Session places in chat | A. `place` on `baton_session` (chosen) | The chat session states where it works as the REST start does | **Chosen** |
| | B. Infer the place from the first claim | No input, but the session has no place until it claims | Rejected |

## Threats

Modeled from the Security engineer's notes on D169 and D170, then completed by his review: the rows match
[docs/security/threat-model.md](../security/threat-model.md), entry point EP-25 and its rows under E1 (the CLI), E4
(the console), E5 (the REST API), E8 (MCP) and E13 (the importer), ranked as TM-28; the controls are C-BE-35,
C-FE-07, C-DX-16 and C-AI-09 in [docs/security/controls.md](../security/controls.md).

| Entry point | Threat (STRIDE) | Mitigation |
| --- | --- | --- |
| The 29 person-only writes with a device token | Elevation: an agent in the shell runs `baton` with the device token and changes capacity, away periods, assignments, or projects as the person | 403 `person-confirmation-required` without a confirmation the person approved in the console; one request, once, 5 minutes |
| `X-Baton-Confirmation` | Tampering: an approval reused for another change, another device or after it was used | Bound to member, device, operation, method, path, the sorted query string's digest and the RFC 8785 body digest; used in the write's transaction under a row lock; expiry by database time |
| `X-Baton-Confirmation` on `putBoardLimits` | Tampering: an approval for one board's limits used for another board, whose target is in the query | The sorted query string's digest is part of the binding (`person_confirmations.query_sha256`), so the same body for another board needs its own approval |
| A refused write and its retry | Tampering or a lost write: the refused call's answer is replayed under its `Idempotency-Key`, or the retry runs twice | The refused call stores nothing under its key (the write's unit rolls back; the confirmation commits in its own unit), so the retry with the same key and the header runs the write once |
| `approvePersonConfirmation` | Spoofing: the agent approves its own request | Console session only (an httpOnly cookie and the CSRF header an agent does not hold), the confirmation's member only; reading the browser's cookie store is same-user code, the residual risk of TM-02 |
| `approvePersonConfirmation` | Spoofing by browser automation: an agent drives the person's signed-in browser (the DevTools protocol, a Playwright profile, computer use) to `/confirm/<pcf_ id>` and clicks Approve | Accepted for v1 as same-user code (D182, TM-02); each approval is journaled with its console session; to revisit with a passkey user-verification step on approval and DPoP (R17.6) |
| `approvePersonConfirmation` | Elevation through habit: the person approves without reading, or approves a page the agent opened for its own request right after the person ran a command | The page shows the device, the time and baton's own summary of the change, never free text the requester chose, and says when other confirmations of the member are pending; a record's name, which the requester may have set, stands in « » and cannot close its quote, so it never reads as baton's words; the CLI prints the same summary next to the link; declining is one click; at most 5 pending |
| The confirmation's summary | Elevation by an incomplete summary: the body changes more than the summary says (a project's team next to its name), and the person approves the part they see | The summary is built from the validated request and names every field it sets and the target its path or query names; a request baton cannot summarize in full is not confirmable and answers 403 `person-required`; names that would pass 500 characters give way to ids, so a long name cannot hide a field; a test per operation compares the summary with the fields the write changes |
| A name in the summary | Spoofing by a look-alike closing mark: a name holding ⟫ or 》 then words like baton's, `«old laptop⟫, unused»` | Accepted (Low): `sanitize_inline()` turns only « and » into ‹ and ›; the real » still closes the quote after the look-alike, the name stops at 80 characters, and every field the request sets is still named after it |
| `getPersonConfirmation` | Information disclosure of what a person changes | Its member and its device only; 404 for anyone else |
| A refused write that records a confirmation | Denial of service: an agent floods the person with confirmations | At most 5 pending per member (429); each journaled `person_confirmation.requested` |
| `declinePersonConfirmation` from the asking device | Denial of service: an agent declines the person's pending confirmations of its device | Changes nothing but the confirmation's state; journaled `person_confirmation.declined`; the person runs the command again |
| The confirmation's life | Repudiation: a person denies an approval, or a write leaves no trace of its confirmation | `person_confirmation.requested`, `.approved`, `.declined` and `.used` journaled with the operation and the device; the digests and the summary stay out of the payload |
| Device token at `/mcp` | Elevation by the MCP path | A device token never counts as the person at `/mcp` for these writes (`person-required`) |
| Claude Desktop connector tokens | Elevation: a local process reads the stored token and calls a confirmed chat tool without the host's confirmation | Accepted (D170): only `/mcp`, consented scopes, never `admin`, revocation within 5 seconds, every call journaled with the connector's device |
| `createImport.chain_breaks` | Tampering: a modified importer hides a break or sends records past one | The server checks every record's hash and link as before; a record past a reported break refuses its batch |
| `baton_session.place` | Spoofing a source the session cannot see | The source must be visible to the member and bound to the session's project; an unknown or invisible source answers the same 422 `validation`, as `startSession` already checks |

## Consequences

- Chat sessions have a place like coding sessions; git fields are visibly git only, and no schema makes a
  repository the default place of work.
- An import report shows the chain breaks the importer found, with their kind, and the server enforces them.
- The trace's documentation matches the ledger.
- A member who sets capacity, an away period or another person's work from the CLI approves it once in the
  browser; an agent can no longer make those writes through the device token. Scripts that made such writes with
  a device token now wait for a person; automation uses a service account with a delegation, which never counts as
  the person.
- Claude Desktop users keep the confirmed chat tools, with a recorded residual risk.
- To revisit: DPoP-bound device tokens (R17.6) would let baton tell the CLI from other same-user code; then the
  confirmation could cover fewer writes.

## Plan of work

| Owner | Work | Contract |
| --- | --- | --- |
| Backend engineer (Tank) | The confirmation gate in the assignment rule's channel (a device token is the person only with a used confirmation) and in every "never through a token an agent holds" check; `person_confirmations` service in identity with the three operations, the 5-pending limit and the four journal entries; `person-confirmation-required` and the `pcf` prefix in `baton_protocol`; `setMemberWork` 428; `baton_session`'s place reaches `startSession` through the session service | openapi.yaml, events.md, data-model.md |
| Database engineer (Dozer) | A revision for `person_confirmations`, its indexes, tenant policy, and hourly cleanup | data-model.md |
| DevEx engineer (Kid) | Regenerate the SDK models and operations; the CLI's confirmation flow (open, poll, retry, exit 2, Ctrl-C declines); `baton me capacity` sends `If-Match` | hooks.md, openapi.yaml |
| Frontend engineer (Trinity) | The `/confirm/<pcf_ id>` page (device, time, summary, Approve, Decline, expired and used states); regenerate the API types | openapi.yaml |
| AI engineer (Rama-Kandra) | `baton_session.place`; a device token at `/mcp` gets `person-required` for person-only writes | mcp-tools.json, mcp.md |
| Senior engineer (Neo) | `NoteGenerated.places` | openapi.yaml |
| Migration engineer (The Trainman) | The importer sends `chain_breaks` with `createImport`; the server keeps them in the report and refuses records past a break | openapi.yaml `imports`, ADR 0015 |
| Security engineer (The Keymaker) | Review the two threat rows and add the control to controls.md | threat-model.md |

> **Amended by [ADR 0050](0050-codex-setup-sdk-sessions-confirmed-approvals-and-run-versions.md)** (2026-12-22): decision 4 covers 36 operations: the four approvals of plans, steps and
> results and `deleteProjectGrant` take `X-Baton-Confirmation` from the device token (D311).
>
> **Amended** (2026-12-25, C-BE-07): decision 4 covers 39 operations. A member's reach as themself changes only by the
> person: `createDelegation`, `revokeDelegation` of the member's own delegation, and `revokeToken` of a token of
> theirs other than the calling one refuse a caller whose channel is an agent (`channel_of`) with 403
> `person-required`, so the device token takes a person confirmation and a session, connector or delegated token is
> refused; a delegated or service token's `createDelegation` stays 403 `forbidden`, since only a member delegates.
> A logout (`revokeToken` of the calling token) needs no confirmation from any credential, and an admin's
> revocation of another member's delegation or token keeps ADR 0024's recent sign-in or admin token. Rejected:
> leaving the rule to the CLI, which refuses these commands inside an agent session, since an agent holding its
> own token calls the API directly.
>
> **Amended** (2026-12-25, C-BE-07, D1160): decision 4 covers 40 operations; `revokeDevice` takes the header. Only
> the person revokes a member's device: the console session, the admin token, or the device token with a person
> confirmation. A session, connector or delegated token answers 403 `person-required` whichever device it names, the
> one it is bound to included. One exception is a logout: the device token revokes the device it is bound to at once.
> This is `revokeToken`'s logout rule (every token revokes itself at once) applied to what each credential stands
> for: the device token stands for its device, while a session or connector token stands for itself, and a session
> token's device is the person's laptop, whose revocation would end her device token and her other sessions there,
> which `revokeToken` refuses that token. A session or connector token that leaves the laptop (a host's
> configuration, a log, a remote session) cannot lock the person out of it. An agent with a shell that reads the
> device token from the credential store (TM-02, accepted) can still log the laptop out, as it could log out the
> device token and each session token it reads there one by one; the exception adds no reach. An admin's revocation
> of another member's device keeps ADR 0024's recent sign-in or admin token. Rejected: every credential revokes the
> device it is bound to (this amendment's first form), since a leaked session token would end the person's laptop;
> and a person confirmation for the device token's own device too, since same-user code ends the same tokens one
> logout at a time, so the confirmation would protect nothing and break the rule that a credential logs itself out
> at once.
>
> **Amended** (2026-12-25, C-BE-35, D1167, D1169): decision 4's names in the summary. The part of a record's name a
> person or an agent chose stands in « » after `sanitize_inline()`; baton's words, the values it assigns or validates
> as a token, and ids stand bare; names that would pass 500 characters give way to ids, every one of them. A step
> reads `step 1 «collect»`, its number bare, where the first build quoted the label whole (`step «1. collect»`): the
> Backend engineer (Tank) gives a step's number and name apart through `RecordNames`, and the summary tests read the
> new form. The options and the look-alike closing mark are in this record's option and threat tables.
