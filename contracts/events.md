# Events: the journal catalog, the hash chain, the live stream and webhooks

One catalog for the journal, the SSE live stream, MCP notices and (next release) webhooks, so all agree. Decisions
behind it: [ADR 0004](../docs/adr/0004-state-tables-and-hash-chained-journal.md),
[ADR 0007](../docs/adr/0007-live-fan-out-listen-notify-sse.md), [ADR 0013](../docs/adr/0013-cloudevents-envelope.md),
[ADR 0016](../docs/adr/0016-personal-data-erasure-and-retention.md). Storage: [data-model.md](../docs/architecture/data-model.md#journal).

## Contents

- [Journal entry](#journal-entry)
- [Trust levels](#trust-levels)
- [Hash chain](#hash-chain)
- [Checkpoints](#checkpoints)
- [Verification](#verification)
- [Export format](#export-format)
- [Catalog](#catalog)
- [Live stream](#live-stream)
- [Webhooks (next release)](#webhooks-next-release)
- [Versioning the catalog](#versioning-the-catalog)
- [Changelog](#changelog)

## Journal entry

An entry records one state change (R9.1). Its canonical content, the bytes that are hashed, is this JSON object
(every key always present, `null` when absent):

```json
{
  "v": 1,
  "org": "0193e2a4-5b1c-7d2e-8f00-1a2b3c4d5e6f",
  "chain": "0193e2a4-5b1c-7d2e-8f00-aaaaaaaaaaaa",
  "seq": 1042,
  "id": "0193e2b0-0c11-7a00-9b1e-0f0e0d0c0b0a",
  "type": "claim.granted",
  "type_version": 1,
  "recorded_at": "2026-12-21T10:02:03.123456Z",
  "subject": {"type": "claim", "id": "0193e2b0-0c11-7a00-9b1e-111111111111"},
  "project": "0193e2a4-5b1c-7d2e-8f00-bbbbbbbbbbbb",
  "attribution": {
    "member": "…", "agent": "…", "device": "…", "device_label": null, "session": "…", "lane": null,
    "service_account": null, "on_behalf_of": null, "activity": null, "item": null
  },
  "trust": "device_hook",
  "payload": {"…": "per type, below"},
  "texts": [{"field": "reason", "text": "0193e2b0-…", "commitment": "5f2a…64 hex…"}],
  "client": {"seq": null, "time": null, "outage": false}
}
```

Rules for every value:

- Ids are lowercase canonical UUID strings (`8-4-4-4-12`), never TypeIDs, so verification needs no id codec.
- Times are UTC RFC 3339 strings with exactly six fractional digits and `Z`.
- Numbers are integers in `[-2^53+1, 2^53-1]`; durations are milliseconds, sizes bytes. No floats anywhere.
- Strings are NFC; keys are ASCII `snake_case`.
- `payload` holds metadata only (R9.7): ids, paths, URIs, hashes (lowercase hex), tool names, outcomes, counts,
  durations, states. Never contents, diffs, prompts, transcripts or command lines; commands appear only as the safe
  words of R33.3 (program and subcommands, other words replaced by their length: `pytest <12>`).
- Personal data never appears: people, agents and devices are ids; free text is a `texts` reference with its salted
  commitment ([ADR 0016](../docs/adr/0016-personal-data-erasure-and-retention.md)). No email, no hash of an email or
  of any other personal value, and no `user@machine` string: commit authors are member ids (G-3), imported actors
  are member or placeholder ids (G-2), and the identity strings live only in the import's identity map, which erasure
  scrubs ([ADR 0025](../docs/adr/0025-others-history-and-personal-data-in-shared-records.md)). A catalog lint fails
  on a payload field named `*name*`, `*email*`, `*actor*` or `*_sha256` of a personal value unless it is listed as
  safe (CO-02).
- `device_label` is set when there is no device record: `web_console`, `connector`, `cloud`, and `runner`, which is
  reserved: nothing in v1 writes it (ADR 0041).

**Outside the hashed content** each entry row stores `txn_id`, the writing transaction (`baton.txn`). The
transaction's **journal position** is its row in `journal_transactions`, allocated under the live lock as the last
step before commit ([ADR 0036](../docs/adr/0036-time-travel-with-history-tables-and-journal-positions.md)), so
positions follow commit order across every chain of the deployment and every entry of one transaction shares one
position. Exports and `listJournalEntries` show it as `position`; checkpoints anchor it (`last_position`).

**The verified state.** Entries of claims, work items, handoffs, and runs and steps carry `after`: the verified
fields of their subject after the change, which `baton verify state` folds and compares with the state at the same
position ([ADR 0035](../docs/adr/0035-determinism-and-state-verification.md)). They are ids, states, versions and
tokens only:

| Family | Subject types | `after` fields |
| --- | --- | --- |
| claims | claim | `state`, `mode`, `lease_class`, `holder_session`, `holder_member`, `fencing_token`, `resource_key`, `carried_by`, `parked_from_handoff`, `ended_reason`, `successor`, `version` |
| work_items | item | `state`, `type`, `template`, `bucket`, `priority`, `assignee_member`, `assignee_team`, `assignee_agent`, `parent`, `lock_claim`, `version` |
| handoffs | handoff | `state`, `sender_session`, `receiver_member`, `receiver_team`, `accepting_session`, `claims` (sorted ids), `items` (sorted ids), `claims_parked_until`, `version` |
| runs | run, step | run: `state`, `owner`, `session`, `playbook`, `item`, `version`; step: `run`, `number`, `state`, `outcome`, `assignee_member`, `assignee_agent`, `definition_key`, `instance`, `version` |

A subject's `version` moves only in a transaction that journals that subject's `after`, in every family. The other
way does not hold: every transaction that changes a verified field journals its subject's `after`, and a field read
from another record, such as an item's `lock_claim` from its claim, may change with the version as it was
(`item.lock_changed`, [ADR 0051](../docs/adr/0051-refused-sign-ins-emulated-issuers-the-requirement-start-lock-changes-and-the-session-start-text.md) decision 5). A run and
its steps are separate subjects (D313): a run's `version` counts the run's own changes (its state, owner and
session), and a step's change (added, changed, assigned, transitioned, approved, held or released) moves only that
step's `version`, never the run's. A write that changes both journals both, each with its own `after`, as a step's
block that blocks its run does (`step.transitioned` and `run.state_changed`).

## Trust levels

`trust` says how the fact reached baton ([ADR 0008](../docs/adr/0008-integration-surfaces-and-fail-open.md)):

| Value | Meaning | Source in views (R33.5) |
| --- | --- | --- |
| `system` | baton's own decision or timer (grant from a queue, expiry, sweeper) | observed |
| `device_hook` | A host hook on a registered device with a session token | observed |
| `git_hook` | A git hook on a registered device | observed |
| `device_cli` | A person's CLI command on a registered device | observed |
| `console` | A person in the console | observed |
| `mcp_device` | An MCP call with a device or session token (header helper) | reported |
| `mcp_connector` | An MCP call through an OAuth connector (claude.ai, Claude Desktop, ChatGPT) | reported |
| `cloud_runner` | A cloud session with a platform-issued runner identity | observed |
| `cloud_reported` | A cloud session without a runner identity, through the member's connector (D30) | reported |
| `service` | An integrating system (CI, forge, agent bridge, devkit) with a service or delegated token | reported |
| `replayed` | Sent from a client's outage buffer after an outage | reported |
| `imported` | devkit history brought in by the importer | reported |
| `device_watch` | `baton watch` on a registered device: the file change is observed, its actor is the signal's inference (ADR 0039) | observed for the file, reported for the actor |

An entry carries the trust of the call that wrote it, never the trust its session started with: a write made at
`/mcp` is `mcp_device` or `mcp_connector` even when it acts in a session the hooks or the CLI started, and a hook
event or CLI command in a session an MCP call started keeps `device_hook` or `device_cli` (D752).

## Hash chain

```text
canonical   = JCS(entry content above)                 ; RFC 8785 over the restricted value domain
prev_hash   = hash of the previous entry of the chain, or 32 zero bytes for seq 1
hash        = SHA-256( "baton-journal-v1\n" || canonical || "\n" || lowercase_hex(prev_hash) )
```

On the restricted domain (ASCII keys, integers only, NFC strings), JCS equals Python's
`json.dumps(content, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")`. The server's
journal adapter computes it inside the appending transaction after locking the chain head; the database checks the
sequence and the link ([data-model.md](../docs/architecture/data-model.md#who-computes-the-chain-and-what-the-database-enforces)).
`seq` starts at 1 per chain and has no gaps. Chains: one per organization (members, devices, tokens, organization
policy, imports, data requests, operations), one per project, one per initiative.

## Checkpoints

A checkpoint states a chain's verified extent at a moment (OQ-7). Written every hour for chains that changed, every
10,000 entries, before each retention run, at each export and at the end of each import:

```json
{
  "v": 1,
  "org": "…",
  "chain": "…",
  "chain_kind": "project",
  "first_seq": 1,
  "first_prev_hash": "0000…64 hex…",
  "last_seq": 52000,
  "last_hash": "9c1e…64 hex…",
  "issued_at": "2026-12-21T11:00:00.000000Z",
  "reason": "hourly",
  "prev_checkpoint": "3b7a…64 hex… or null",
  "last_position": 1204330
}
```

`last_position` is the journal position of the entry at `last_seq`; verification checks it against
`journal_transactions`, so an operator who re-associates entries with other transactions breaks a checkpoint.

`digest = SHA-256("baton-checkpoint-v1\n" || JCS(body))`. The body is stored in `journal_checkpoints` and written
as `<chain>/<last_seq>-<digest>.json` to the external checkpoint sink. Next release adds
`{"algorithm": "ed25519", "key_ref": "…", "signature": "<base64url over the digest's input bytes>"}` beside the body;
the body and digest do not change.

## Verification

`POST /v1/journal/verifications` and `baton journal verify` (UC-14, R9.4), in one REPEATABLE READ snapshot:

1. Read the chain head (`seq`, `hash`, `first_retained_seq`, `retained_prev_hash`).
2. Walk entries `first_retained_seq … head.seq` in order. For each: the sequence is the previous plus one (else
   **missing entries** at that point); `prev_hash` equals the previous hash (or `retained_prev_hash` for the first);
   recomputing the canonical content (with the entry's text commitments as stored) gives the stored `hash` (else
   **altered** at that sequence).
3. Compare the walk's last hash with `head.hash` (else **head mismatch**).
4. Read **every** checkpoint of the chain from the external sink, not the database copy, from the last retention
   checkpoint on (C-BE-26, TM-06). For each, in `last_seq` order: its `prev_checkpoint` must equal the digest of
   the one before it (else **checkpoint chain broken**: a checkpoint was removed, replaced or forged); its
   `last_seq` must be ≤ the head; and the entry at its `last_seq` must carry its `last_hash` (else **rewritten or
   truncated after a checkpoint**). Comparing with the latest checkpoint alone misses a forger who rewrites the chain
   and then writes a fresh latest checkpoint. A sink that cannot be read fails the verification (`sink_unreadable`);
   it never falls back to the database copy.
5. Answer `{"verified": true, "entries": N, "last_seq": …, "last_hash": …, "anchored_by": <newest matching
   checkpoint id or null>, "checkpoints_checked": K}` or the first failure `{"verified": false, "failure":
   "altered|missing|reordered|head_mismatch|checkpoint_mismatch|checkpoint_chain_broken|sink_unreadable", "at_seq": …,
   "at_checkpoint": …}`.

An auditor runs the same procedure independently: `baton journal verify --sink <url>` from their own machine, with
read-only sink credentials and a `journal:export` export, so a compromised server cannot misreport the result.

### State verification

`POST /v1/journal/state-verifications` and `baton verify state` (R50.8, ADR 0035): fold the `after` objects of the
requested families up to a position, read the state as of that position, compare both in subject id order, and
answer `{"agree": true, "position": P, "checked": {…}}` or the first difference `{"agree": false, "difference":
{"family", "subject", "field", "journal_value", "state_value", "missing_in", "journal_position"}}`. The outcome is
journaled as `journal.state_verified`. It runs nightly on the reporting replica and before every release.

Erasure keeps verification green because only `texts.body` and `texts.salt` are deleted; the commitment inside the
entry never changes (AC-45). Retention keeps it green because the verifier starts at `first_retained_seq` with the
retention checkpoint's `first_prev_hash` (AC-49).

## Export format

`GET /v1/journal/export` streams `application/x-ndjson`: one header line
`{"format": "baton-journal-export", "v": 1, "org": …, "chain": …, "from_seq": …, "to_seq": …}`, then one line per
entry `{"entry": <canonical content>, "prev_hash": "…", "hash": "…"}`, then one line per checkpoint in range
`{"checkpoint": <body>, "digest": "…"}`. An auditor recomputes every hash offline with the rules above (UC-14 step 3).

## Catalog

Notation: payload fields as `name: type`, `?` optional (present as `null` when absent), `[]` list. `path` values are
wire paths; `pattern` values are patterns as written. The **emitted by** column names the operation id of
[openapi.yaml](openapi.yaml), the MCP tool, the hook event or `system`. Every type is version 1 in v1.

### Organization chain: identity and administration

| Type | Subject | Payload | Emitted by |
| --- | --- | --- | --- |
| `org.created` | org | `slug: str` | `baton admin bootstrap` |
| `org.settings_changed` | org | `changed: [str]` (field names), `retention_months?: int`, `stale_end_minutes?: int`, `idle_after_minutes?: int`, `surface_contact?: nobody\|admins\|text` (whom a `surface-disabled` refusal names, D521; the text in `texts` as `surface_contact_text`, never in the payload) | `updateOrganization` |
| `org.surface_changed` | org | `surface: claude_connectors\|chatgpt_app\|api_tokens`, `enabled: bool` | `updateOrganization` |
| `schema.published` | schema | `ref: str`, `kind: str`, `digest: str`, `project?: uuid`, `based_on?: str` | `publishSchemaVersion`, `createItemType`, `updateItemType`; `system` for the baton namespace at start |
| `schema.withdrawn` | schema | `ref: str`, `fixed_by: str` | `withdrawSchemaVersion` |
| `item_type.created`, `item_type.changed` | item_type | `key: str`, `prefix: str`, `template: str`, `changed?: [str]`, `hidden?: bool` | `createItemType`, `updateItemType` |
| `agent.capabilities_changed` | agent | `capabilities: [str]` (sorted), `surfaces: [str]` (sorted) | `updateAgent` |
| `journal.state_verified` | org | `agree: bool`, `position: int`, `families: [str]`, `checked: {…}`, `difference?: {family, subject, field, journal_position}` (values omitted) | `verifyState` |
| `retention.state_removed` | org | `table: str`, `rows: int`, `cutoff: time` | `system` (state cleanups that history must see, ADR 0036) |
| `org.legal_hold_set`, `org.legal_hold_released` | org | — (reason in `texts`) | `updateOrganization`; `system` from `baton-server revocations reapply` (the organization's last hold change after the restored moment, applied again before the erasures of the next restore step look at the hold, with the fixed reason `the legal hold was set after the restored moment and is set again after the restore` or `… released after the restored moment and is released again after the restore`, followed by `: journal entry <seq> of the replaced database, recorded <time>`, the hold change of the replaced database it applies, [ADR 0037](../docs/adr/0037-resilience-and-recovery.md)) |
| `team.created`, `team.renamed`, `team.archived` | team | `name?: str`, `leads?: [uuid]` (on `team.created`) | `createTeam`, `updateTeam` |
| `team.member_added`, `team.member_removed`, `team.role_changed` | team | `member: uuid`, `role?: lead\|member\|viewer`, `handoff?: uuid` (the handoff that moved the removed member's open work, D146, or a new viewer's, D200; the reason in `texts`), `via?: manual\|mapping` (`mapping`: a group mapping at a sign-in through the organization's provider, with `provider: uuid` and `console_session: uuid`, the console session that sign-in opened, R61.7; null reads as manual) | `addTeamMember`, `removeTeamMember`, `/auth/callback` (group mappings) |
| `member.invited` | invitation | `org_role: str`, `team?: uuid` (no email) | `createInvitation` |
| `member.invitation_replaced` | invitation (the expired one) | `replaced_by: uuid` (the new invitation; no email) | `createInvitation`, when an expired invitation of the same email that nobody accepted is replaced, recorded before the new one's `member.invited` (D437) |
| `member.invitation_withdrawn` | invitation | `org_role: str` (no email) | `deleteInvitation` (D455) |
| `member.joined` | member | `via: invitation\|domain\|group\|bootstrap\|import` (`domain`: a verified domain with joining on, R61.6; `import`: a placeholder member for an imported identity, trust `imported`; the `user@machine` string never in a payload, G-2), `provider?: uuid` (the organization provider of the sign-in; null for the deployment provider) | `/auth/callback`, the devkit importer |
| `member.role_changed` | member | `org_role: admin\|auditor\|member` | `updateMember`; `system` from `baton-server admins add` (the operator makes another active person an admin when the only active admin is a member a restore erases; refused when the organization has another active admin; its text, with no author, is the fixed reason `the only active admin was erased after the restored moment; ticket <ticket>`, the ticket given with the required `--ticket` as one reference of 1 to 100 letters, digits and `. _ : / # -` with no white space, never free text, which could name the erased admin, D815; every active admin of the organization, the new one too, gets an inbox notice that refers to the new admin) and from `baton-server revocations reapply` (a lowered role applied again after a restore, never a raised one), [ADR 0037](../docs/adr/0037-resilience-and-recovery.md) |
| `member.profile_changed` | member | `changed: [display_name\|time_zone]` (field names; the values are personal data and stay out) | `updateMember`, `updateMe` |
| `identity_provider.created` | identity_provider | `kind: entra_id\|google_workspace\|oidc` (the reason in `texts`; no setting value, never the secret) | `createIdentityProvider` |
| `identity_provider.changed` | identity_provider | `changed: [str]` (field names, `client_secret` included when it changed, never its value), `staged: bool` (saved while on, applied by the next passing test) | `updateIdentityProvider` |
| `identity_provider.tested` | identity_provider | `test: uuid`, `of: live\|staged`, `outcome: passed\|failed\|expired`, `failed_step?: discovery\|keys\|sign_in\|token\|id_token\|claims`, `applied: bool` (a pass of staged settings applied them, R61.4); never the claims that arrived | `/auth/callback` (test purpose), `system` (expired after 10 minutes) |
| `identity_provider.enabled`, `identity_provider.disabled`, `identity_provider.removed` | identity_provider | — (the reason in `texts`; none when `system` writes it) | `enableIdentityProvider`, `disableIdentityProvider`, `removeIdentityProvider`; `system` for `disabled` and `removed` from `baton-server revocations reapply` (a provider turned off or removed after the restored moment, applied again as `disable` and `remove` do, a removal with its `member.identity_unlinked` and `identity_link.revoked` entries; it never turns a provider on: a provider the restored organization requires stays on and answers `still required`, and every active admin gets an inbox notice to check the sign-in settings, [ADR 0037](../docs/adr/0037-resilience-and-recovery.md)) |
| `identity_provider.mappings_changed` | identity_provider | `count: int`, `teams: [uuid]` (sorted), `before: [{mapping: uuid, group_sha256: str, team: uuid, role: member\|lead}]`, `after: [...]` the same (both sorted by mapping id; `group_sha256` is the SHA-256 hex of the group value, so the entry proves which mapping changed while the values and display names, which an `oidc` provider may fill with any text, stay in the mapping rows and their history) | `putGroupMappings` |
| `identity_provider.secret_ending` | identity_provider | `ends_on: date`, `ended: bool` | `system` (the daily job: 30 days before the end date, and on it) |
| `identity_provider.secret_resealed` | identity_provider | `fields: [str]` (the names of the secret fields sealed again, `client_secret` and `staged_client_secret`; never a secret, its last 4 characters or a ciphertext), `key_id: str` (the active key they are sealed under now) | `system` (the hourly job after a key rotation seals each stored client secret that names another key again under the active key, so the old key can leave the ring; the provider's `version` does not move, [ADR 0049](../docs/adr/0049-organization-sign-in-through-its-own-identity-provider.md) decision 8, D822) |
| `org.sign_in_policy_changed` | org | `required: bool`, `break_glass_admins: [uuid]` (sorted), `suspend_after_days: int`, `required_since?: time` (when the organization last started requiring its provider; null while it does not; the suspension window counts a deployment provider sign-in only up to it, [ADR 0051](../docs/adr/0051-refused-sign-ins-emulated-issuers-the-requirement-start-lock-changes-and-the-session-start-text.md) decision 3) (the reason in `texts`) | `putSignInPolicy` |
| `domain.added`, `domain.changed`, `domain.removed` | domain | `domain: str` (an organization's email domain, not personal data), `join?: bool` | `addVerifiedDomain`, `updateVerifiedDomain`, `removeVerifiedDomain`; `system` for `domain.removed` from `baton-server revocations reapply` (a domain removed after the restored moment stops routing and joining again, [ADR 0037](../docs/adr/0037-resilience-and-recovery.md)) |
| `domain.verified`, `domain.failing`, `domain.lapsed` | domain | `domain: str` | `verifyDomain`, `system` (the daily lookup: `failing` the first day without the record, `lapsed` after 7, R61.5) |
| `member.identity_linked` | member | `identity: uuid`, `provider?: uuid` (null for the deployment provider), `via: sign_in\|invitation\|domain\|group\|link\|bootstrap`; never the issuer or subject. The backfill of `member_identities` (revision 0047) writes no entry: its rows' `linked_via = 'backfill'` and the revision are the record, as for the data revisions 0035 and 0038 (D325) | `/auth/callback`, `startMyIdentityLink`'s callback |
| `member.identity_unlinked` | member | `identity: uuid`, `provider?: uuid`, `reason: admin\|provider_removed\|erased` (an admin's reason in `texts`) | `unlinkMemberIdentity`, `removeIdentityProvider`, `system` (erasure) |
| `identity_link.created`, `identity_link.used`, `identity_link.revoked`, `identity_link.expired` | identity_link | `member: uuid`, `provider: uuid` | `createIdentityLinks`, the link's callback, `revokeIdentityLink`, `system` (expiry after 7 days; `revoked` from a provider's removal and from `baton-server revocations reapply`, an open link revoked after the restored moment applied again, [ADR 0037](../docs/adr/0037-resilience-and-recovery.md)) |
| `member.break_glass_signed_in` | member | `console_session: uuid`, `second_factor: amr\|acr` | `/auth/callback` (R61.8; every admin gets a notice) |
| `sign_in.refused` | identity_provider (the organization's provider), or org (the deployment provider) | `attempt: uuid` (the login attempt; the request log names it too), `purpose: sign_in\|step_up\|link\|broker`, `provider?: uuid` (null for the deployment provider), `reason: provider_error\|token_request\|iss_parameter\|signature\|issuer\|audience\|expired\|not_yet_valid\|nonce\|auth_time\|tenant\|token_version\|guest\|hosted_domain\|secret_ended\|provider_required\|second_factor_required\|not_a_member\|member_inactive\|identity_linked_elsewhere\|email_of_member\|subject` (baton's fixed words; `subject`: an ID token that names no subject, `sub` or for Entra ID `oid`, D376; `email_of_member`: an identity that links to no member would join, by an invitation, a verified domain or a mapped group, with the kind's verified email that an active member of the organization holds, D342; every admin gets one inbox notice per member, provider and day that names the member and the provider's kind, never the identity; the provider's error code, its text and every claim that arrived stay out, ADR 0049 decision 7), `member?: uuid` (baton's own knowledge only: the member the attempt is bound to, or the member an ID token links to after the signature, the common checks and the kind's checks all passed, or with `email_of_member` the active member who holds that email; never from a token that failed one). No email, `login_hint`, client address, user agent, `state`, authorization code or provider `error` parameter; the attempt id is a record id. Written in its own transaction after a callback whose `state` names a live attempt bound to an organization opens no console session, at most once per attempt and at most 60 per organization per hour; a deployment provider refusal goes to each organization whose rule refused it (R61.1, AC-385, D326) | `/auth/callback` |
| `sign_in.refusals_counted` | org | `from: time`, `until: time` (the hour), `counts: {reason: int}` (the refusals past the hour's first 60, by the reasons of `sign_in.refused`), `providers: [uuid]` (sorted; the deployment provider is not listed) | `system` (the hourly job, for an hour that went over) |
| `member.sign_in_suspended` | member | `provider: uuid`, `since: time` (when the window ran out; written once per suspension by the job that sends the notice 2 days before) | `system` (R61.10, D297) |
| `team.mapping_kept_lead` | team | `member: uuid`, `provider: uuid` (a mapping would have taken out the team's last lead; the leads and the admins get a notice, R61.7) | `/auth/callback` |
| `member.deactivated` | member | `successor: uuid\|null`, `handoff: uuid\|null` (both `null` only for a deactivation that `baton-server erasures reapply` or `baton-server revocations reapply` applies again after a restore when the restored database does not hold its successor as another active person: nothing is handed over, and every other active admin gets an inbox notice that says the member's open work (items, claims and runs) stays with them until an admin hands it to another member, D766; the notice names the member by the pseudonym their erasure gave only when the erasure ran, and names nobody, referring to the member, when `erasures reapply` deactivates a member under a legal hold, whose erasure waits for the hold, or when `baton-server revocations reapply` deactivates again a member who is not erased) | `deactivateMember`; `system` (a deactivation applied again after a restore by `baton-server erasures reapply` or `baton-server revocations reapply`, [ADR 0037](../docs/adr/0037-resilience-and-recovery.md); one with no successor publishes the in-process fact `MemberDeactivatedWithoutHandoff` instead of `MemberDeactivated`, on which each of the member's OAuth connector clients gets its revocation watermark in the same transaction and its sessions are revoked at the authorization server after the commit, as at any deactivation) |
| `member.reactivated` | member | — | `reactivateMember` |
| `member.capacity_changed` | member | `capacity: int`, `by_lead: bool` (a lead of a team the person belongs to set it, R59.5) | `setMemberWork` |
| `member.capabilities_changed` | member | `capabilities: [str]` (sorted, D158) | `setMemberWork` |
| `member.away_added`, `member.away_removed` | member | `period: uuid`, `starts_on: date`, `ends_on: date` (the note is personal data: in `texts`, never in a payload) | `addAwayPeriod`, `removeAwayPeriod` |
| `agent.capacity_changed` | agent | `capacity: int` | `updateAgent` (its person only, F11) |
| `member.erased` | member | `pseudonym_no: int`, `texts_erased: int` | `system` (data request) |
| `member.merged` | member | `into: uuid` (placeholder merged) | `mergeMember` |
| `service_account.created`, `service_account.disabled`, `service_account.enabled` | service_account | — (the admin's reason of `service_account.disabled` and `.enabled` in `texts`; the entry's actor, time and subject say who changed which account and when, ids only) | `createServiceAccount`, `updateServiceAccount` (`status: disabled` journals `disabled`, `status: active` on a disabled account journals `enabled`; a status the account has already journals nothing); `system` for `service_account.disabled` from `baton-server revocations reapply` (an account whose last `service_account.disabled` after the restored moment no `service_account.enabled` follows, applied again as `updateServiceAccount` does, with a `token.revoked` entry, reason `admin`, for each token it holds or acts with; an account enabled again after its last `disabled` is not listed and stays as the restored database holds it, [ADR 0037](../docs/adr/0037-resilience-and-recovery.md)) |
| `agent.registered` | agent | `host_kind: str`, `label: str` | `system` (first session, R1.3) |
| `agent.relabeled` | agent | `label: str` | `updateAgent` |
| `device.registered` | device | `kind: local\|cloud\|connector`, `platform?: str`, `reused: bool` | `pollDeviceToken`, connector first call, `createConnectorToken`; later, the runner exchange (ADR 0041) |
| `device.renamed` | device | — (name is personal data: not in the payload) | `updateDevice` |
| `device.revoked` | device | `reason: lost\|revoked`, `tokens_revoked: int`, `sessions_ended: int`, `claims_released?: int` (every claim its sessions held, those carried in a pending handoff included; parked claims and member-bound locks are the member's and stay, D323, D343) | `revokeDevice`; `system` from `baton-server revocations reapply` (applied again after a restore, with no reason text: the admin's went with the replaced database, [ADR 0037](../docs/adr/0037-resilience-and-recovery.md)) |
| `token.issued` | token | `kind: device\|session\|runner\|delegated\|service\|connector\|admin`, `scopes: [str]`, `expires_at: time`, `device?: uuid`, `session?: uuid` | device flow (`kind` device or admin), `startSession`, `createServiceAccountToken`, `createDelegatedToken`, `createConnectorToken`; later, `exchangeToken` (`kind` runner is reserved: v1 issues none, ADR 0041) |
| `token.rotated` | token | `successor: uuid`, `reason?: rotation\|idempotent_replay` (`null` reads as rotation) | `rotateToken`; a replay of a token-issuing call, which revokes the token issued under the key (D54) |
| `token.revoked` | token | `reason: str` | `revokeToken`; `system` from `baton-server revocations reapply` (a revocation or a rotation applied again after a restore, and every token with `--all-tokens`, [ADR 0037](../docs/adr/0037-resilience-and-recovery.md)) |
| `token.compromise_reported` | token | `usable_from: time` (never before the token's issue), `usable_until: time` (the report, or the revocation on a token already revoked), `entries_marked: int` (the annotation of EC-13) | `revokeToken` with `compromised`; once more on a token already revoked (its member with a recent sign-in, or an admin), the period ending at the revocation and the reason in `texts` (D691) |
| `person_confirmation.requested`, `person_confirmation.approved`, `person_confirmation.declined`, `person_confirmation.used` | person_confirmation | `operation: str` (the operationId), `device: uuid`, `by?: console\|cli` (on `declined`); the request's body digest stays in the confirmation's row and its summary in `texts`, never here | a device token's person-only write (`requested`), `approvePersonConfirmation`, `declinePersonConfirmation`, the confirmed write (`used`, in its transaction) (D169, ADR 0047) |
| `delegation.granted`, `delegation.revoked` | delegation | `service_account: uuid`, `scopes: [str]`, `projects: [uuid]`, `expires_at: time` | `createDelegation`, `revokeDelegation`; `system` for `delegation.revoked` from `baton-server revocations reapply` (applied again after a restore, [ADR 0037](../docs/adr/0037-resilience-and-recovery.md)) |
| `runner_environment.mapped`, `runner_environment.changed` | runner_environment | `platform: str`, `issuer: str`, `enabled: bool` | later: `createRunnerEnvironment`, `updateRunnerEnvironment` (v1 writes neither, ADR 0041) |
| `policy.defaults_changed` | org | `policy_version: int`, `changed: [str]` | `putPolicyDefaults` |
| `import.started`, `import.completed`, `import.abandoned` | import | `source_system: devkit`, `dry_run: bool`, `counts?: {kind: int}`; `import.completed` and `import.abandoned` also `unverified_audit_records: int` (the audit records whose hash or link baton could not check, R6b of the import spec, D339); `import.abandoned` ends an open import that will not complete, keeping its report (D337); `import.started` also `identity_map_sha256: str`, the lowercase hex of `SHA-256("baton-identity-map-v1\n" \|\| JCS(identity_map))` over the map as received (RFC 8785), computed by the server, never taken from the client: the journaled approval of the map (C-MG-02, D125). It verifies only until erasure scrubs the map; a journal export carries it out of the organization, and for a map of one entry it can confirm a guessed `user@machine` | `createImport`, `completeImport`, `abandonImport` (the import's starter or an admin) |
| `import.map_changed` | import | `dry_run: bool`, `identity_map_sha256: str` (the digest of the new map, computed as `import.started`'s), `added: int`, `removed: int`, `remapped: int` (identities that the new map adds, drops, or maps to another member or device name); never an identity or a `user@machine` string. The journaled approval of the new map, as `import.started` is of the first (C-MG-02) | `updateImport` (the import's starter or an admin) |
| `imported.audit_record` | import | `original_id: str`, `original_hash: str`, `original_prev: str`, `action: str`, `target?: str` (the human id of the work item or plan the record names, `T-…` or `P-…`; null for anything else, D364), `original_time: time`, `original_member: uuid` (the member the record's chain's machine maps to in the import's identity map: the member whose chain baton checked the record against; never the actor the record itself names, and never the `user@machine` string, G-2, D653), `hash_checked: bool` (baton recomputed the record's hash and it matched; false for a record devkit cleaned when baton cannot re-derive the cleaning), `link_checked: bool` (baton checked the link to the record before it in its chain: the record this import sent before it, or the head the organization holds of that chain, which is the chain of the record's audit file and of the member its machine maps to (D635); true as well for a chain's first record sealed to the empty head; false for a `held` link, a `seal` after a held day or with no record before it that baton holds (D349), and a link of kind `unchecked` whose reason baton re-derived from its sealed tail) (D339). `link_checked: true` means the record is consistent with the chain baton holds for the member its machine maps to; it is not proof that the record came from that machine (D635). Every read that shows the entry shows a false flag as "not verified by baton"; an entry with a false flag never raises trust above `imported` and feeds no lesson provenance or decision. A record re-sent behind its chain's head with the hash the organization already applied there writes no second entry (counted `unchanged`) | `importBatch` |
| `operation.reported` | org | `kind: str` (worktree_removed, cleanup, adoption, import, settings_restored, …; `connector_sessions_revoked`, `connector_sessions_not_revoked` and `registered_client_deleted` from the connector cleanup, D154; `provider_groups_overage` when an Entra ID sign-in sent an overage instead of groups and no team changed, at most once per member per day, R61.7; from `baton-server revocations reapply` after a restore, `connector_watermark_set` when it moves an OAuth client's revocation watermark forward again, or to now with `--all-tokens`, and `console_sessions_ended` when it ends every console session of the organization), `target?: str` (the OAuth client id for the three connector cleanup kinds and `connector_watermark_set`; the member id for `provider_groups_overage`; none for `console_sessions_ended`) | `reportOperation`; `system` for the connector cleanup (D154) and for the restore's kinds ([ADR 0037](../docs/adr/0037-resilience-and-recovery.md)) |
| `data_request.created`, `data_request.approved`, `data_request.completed`, `data_request.refused` | data_request | `kind: export\|erasure`, `member: uuid`; `data_request.created` also `asked_at?: time` (only on a request `baton-server data-requests reapply` creates again after a restore: when the replaced database journaled its creation, which `created_at` and `due_at` keep, D814) | `createDataRequest`, `approveDataRequest`, `system` (the data request job); `system` from `baton-server erasures reapply`: a held member's erasure request the restored database lost is `created` (asked by the member, attributed to `system`) and `approved` with the reason `approved before the restore; waits for the legal hold; erased after the restored moment: journal entry <seq> of the replaced database, recorded <time>`, citing the member's `member.erased` entry there, and a request the restored database holds requested or approved is `approved` (`approved before the restore`, or the citation below) and `completed` with the reason `erased after the restored moment: journal entry <seq> of the replaced database, recorded <time>`, the approval journaled after the sweep with the completion; `system` from `baton-server data-requests reapply`: `created` again with `asked_at` and the reason `asked before the restore: journal entry <seq> of the replaced database, recorded <time>`, never `approved` ([ADR 0037](../docs/adr/0037-resilience-and-recovery.md)). The reasons are in `texts`; `approved` by `system` names no approver |
| `data_request.failed` | data_request | `kind: export`, `member: uuid` (nothing else: no category, no error text) | `system` (an export whose job failed 5 passes in a row ends `failed`, which is not open, so the member may ask again; the member gets an inbox notice, D647) |
| `data_request.downloaded` | data_request | `member: uuid` | `downloadDataRequestArtifact` (the one download, D55) |
| `data_request.expired` | data_request | `member: uuid` | `system` (an export not downloaded within 24 hours; the artifact is deleted) |
| `journal.retention_applied` | chain | `chain: uuid`, `through_seq: int`, `removed: int`, `checkpoint: uuid` | `system` |
| `journal.checkpoint_written` | chain | `checkpoint: uuid`, `last_seq: int`, `reason: str` | `system` (only for the organization chain's own checkpoints; others are rows, not entries) |
| `access.refused` | the target | `operation: str`, `reason: forbidden\|surface_disabled`, `target_type: str` | separate transaction after a refused break, replay or privileged call (UC-9 1x) |
| `access.member_history_read` | the member read about | `operation: listSessions\|listJournalEntries\|getSession`, `filters: [str]` (the filter names, such as `member`, `device`, `from`), `reader_role: admin\|auditor` (the reason in `texts`) | separate transaction before the answer of a history query that names another member (D51, [ADR 0025](../docs/adr/0025-others-history-and-personal-data-in-shared-records.md)) |

### Project chain: portfolio and policy

| Type | Subject | Payload | Emitted by |
| --- | --- | --- | --- |
| `project.registered` | project | `key: str`, `team: uuid`, `visibility: str` | `createProject` |
| `project.changed` | project | `changed: [str]`, plus the new and previous values of `status`, `priority`, `milestone`, `due_date`, `tags`, `stack`, `commands`, `default_branch`, `team`, `visibility`, `time_zone`, `default_item_type`, `open_to_take_default` that changed (`previous: {…}`, R58.2), `handoffs?: [uuid]` (a change of team: every handoff of orphaned work it created, one per person who leaves, in member id order, R58.3, D242), `handoff?: uuid` (deprecated: set, as before, only when the change created exactly one) | `updateProject` |
| `project.archived`, `project.unarchived` | project | `from_status?: str` (archived: the status it had; unarchived: the status it returns to), `withdrawn_requests?: int`, `withdrawn_handoffs?: int` (the reason in `texts`) | `archiveProject`, `unarchiveProject` |
| `milestone.created`, `milestone.changed` | milestone | `name: str`, `due_date?: date`, `changed?: [str]` (the description in `texts`) | `createMilestone`, `updateMilestone`, `updateProject` (a deprecated `milestone` name), the devkit importer |
| `milestone.transitioned` | milestone | `event: close\|cancel\|reopen`, `from: str`, `to: str`, `open_items: int` (the reason in `texts`) | `transitionMilestone` |
| `board.limits_changed` | project, plan or team | `scope_kind: project\|plan\|team`, `scope: uuid`, `limits: [{state: str, limit: int, lane_limit?: int}]` (a team's board goes to the organization chain) | `putBoardLimits` |
| `project.grant_set`, `project.grant_removed` | project | `member: uuid`, `role?: viewer\|contributor\|maintainer`, `previous_role?: viewer\|contributor\|maintainer`, `handoff?: uuid` (the handoff that moved the member's open work, D201; the reason in `texts`) | `putProjectGrant`, `deleteProjectGrant`, `revokeProjectGrant` (`grant_set` with role `viewer` when it keeps the member a viewer) |
| `source.bound`, `source.unbound` | binding | `source: uuid`, `normalized_url: str`, `path_prefix: str` | `bindSource`, `unbindSource` |
| `note.section_changed` | note | `section: str` (one of the four kinds or `other-<slug>`), `version: int`, `title?: str` (a section of kind other, on its first write and on a rename) | `updateNoteSection` |
| `policy.changed` | project | `policy_version: int`, `changed: [str]` | `putProjectPolicy` |
| `delivery_policy.revised` | project or initiative | `version: int`, `sha256: str` | `putDeliveryPolicy` |
| `corpus.entry_added`, `corpus.entry_removed` | source | `entry: uuid`, `corpus_version: int`, `uri?: str`, `result?: uuid` | `addCorpusEntry`, `removeCorpusEntry` |
| `document.alias_learned` | source | `uri_key: str`, `provider_id: str` | `reportDocumentAlias`, results and watch reports that carry both |
| `watch.observed` | source | `device: uuid`, `event: saved\|created\|renamed\|deleted\|metadata_changed`, `path: path`, `from_path?: path`, `content_hash?: str`, `size?: int`, `placeholder: bool`, `signal: agent_report\|agent_claim\|office_lock\|sync_client\|unattributed`, `session?: uuid` | `postWatchEvents` (trust `device_watch`) |

### Initiative chain

| Type | Subject | Payload | Emitted by |
| --- | --- | --- | --- |
| `initiative.created`, `initiative.changed` | initiative | `slug: str`, `changed?: [str]`, `status?: str` | `createInitiative`, `updateInitiative` |
| `initiative.project_joined`, `initiative.project_left` | initiative | `project: uuid` | `joinInitiative`, `leaveInitiative` |
| `initiative.workstream_changed` | initiative | `project: uuid`, `state: str`, `owner?: uuid` | `putWorkstream` |
| `initiative.section_changed` | initiative | `section: str` (`decisions_gotchas`, `links` or `other-<slug>`), `version: int`, `title?: str` (as `note.section_changed`) | `updateInitiativeSection` |
| `initiative.contract_changed` | contract | `kind: api\|event\|version`, `name: str`, `version_label: str`, `owner_project: uuid` | `createInitiativeContract`, `updateInitiativeContract` |
| `initiative.risk_changed` | risk | `likelihood: str`, `impact: str`, `status: str` | `createRisk`, `updateRisk` |

Work items, plans, decisions and lessons scoped to an initiative go to the initiative's chain with the types below.

### Work

| Type | Subject | Payload | Emitted by |
| --- | --- | --- | --- |
| `item.created` | item | `human_id: str`, `type: str`, `state: str`, `bucket: str`, `priority: str`, `parent?: uuid`, `version: 1`, `original_time?: time`, `original_member?: uuid` (import: the mapped member or placeholder, G-2) | `createItem` |
| `item.changed` | item | `version: int`, `changed: [str]`, plus new values of non-text fields (`priority`, `bucket`, `due_date`, `estimate_minutes`, `external_refs`, `links`, `labels`, `milestone`, `capability`) | `updateItem` |
| `item.transitioned` | item | `version: int`, `event: str` (a state machine event, or one of the system's: `lock_expired` (R24.3), `merged` (R24.7), `reconcile` (R24.6, lock missing), `delegate` (R24.5, the release returned it to ready)), `from: str`, `to: str`, `branch?: str`, `merge_commit?: str` and `pull_request?: str` (set with `merged`: the reported merge's commit, lowercase hex, and its pull request URI when the report named one, R24.7), `unchecked_criteria?: [int]`, `evidence?: [uuid]`, `lock_holder?: uuid` (the member whose lock expired; set with `lock_expired`), `via?: board` (a card move, R57.7), `wip?: {limit: int, count: int}` (the move went over the column's WIP limit, D140) | `transitionItem`, `delegateItem`, `applyReconcile`, `reportMerge`, `system` (lock expiry) |
| `item.lock_changed` | item | `cause: expired\|broken\|released\|transferred`, `claim: uuid` (the lock claim that ended), `successor?: uuid` (with `transferred`: the claim that holds the lock now, after a handoff's acceptance, a member's removal or a handoff's give-back, R35.7), `lock_holder?: uuid` (the member who held it), `after` (the item's `version` does not move). Written in the transaction that ends or moves an item's lock when no other entry of that item in it carries `after`, so the `work_items` fold sees `lock_claim` change (R24.3, R50.8, D329) | `system` (lock expiry, a handoff's expiry or window end), `breakClaim`, `releaseClaim`, `acceptHandoff`, `declineHandoff`, `withdrawHandoff`, `deactivateMember` |
| `item.assigned`, `item.delegated` | item | `version: int`, `to_member?: uuid`, `to_team?: uuid`, `to_agent?: uuid` (an agent's person in `to_member`), `from_member?: uuid`, `from_team?: uuid`, `from_agent?: uuid`, `via?: assign\|update\|delegate\|take\|team_take\|board\|distribution\|hand_back\|handoff` (`null` reads as update; `handoff`: an accepted handoff made the receiver responsible, ADR 0048), `distribution?: uuid`, `request?: uuid` (the accepted take request), `handoff?: uuid` (with `via: handoff`), `over_capacity?: {open: int, capacity: int}` (the reason in `texts`, R54.5) | `assignItem`, `updateItem`, `delegateItem`, `takeItem`, `takeInboxItem`, `moveItem`, `applyDistribution`, `answerRequest`, `acceptHandoff` and the handovers of `removeTeamMember`, `deactivateMember`, `updateProject`, `revokeProjectGrant` |
| `item.roles_changed` | item | `version: int`, `accountable?: {from?: uuid, to?: uuid}`, `consulted_added: [{kind, id}]`, `consulted_removed: [{kind, id}]`, `informed_added: [{kind, id}]`, `informed_removed: [{kind, id}]`, `distribution?: uuid` (the reason in `texts` when an accountable is replaced) | `assignItem`, `applyDistribution` |
| `item.reranked` | item | `follows?: uuid` (the item the card now follows), `precedes?: uuid` (the item it now precedes), and `after` as every item entry (no version change and no reason, D150, D498) | `moveItem` |
| `item.dependency_added`, `item.dependency_removed` | item | `blocker: uuid`, `blocked: uuid` | `addDependency`, `removeDependency` |
| `item.parent_set` | item | `parent?: uuid`, `depth: int` | `updateItem` |
| `item.linked_initiative` | item | `initiative: uuid` | `updateItem` |
| `item.reconciled` | item | `fix: lock_missing\|branch_merged`, `merge_commit?: str` | `applyReconcile` |
| `item.merge_noted` | item | `merge_commit: str`, `pull_request?: str`, `missing: [str]` (each check and approval the item's template still requires, named as Done needs names them, R41.4); a merge of the item's branch left it open because something its template requires is missing (D985); the item's `version` does not move, and its responsible and accountable get an inbox notice naming what is missing and the merge commit | `reportMerge`, `applyReconcile` |
| `item.labeled`, `item.unlabeled` | item | `label: uuid` | `updateItem` |
| `label.created` | label | `name: str` | `createLabel` (organization chain) |
| `comment.added`, `comment.edited`, `comment.deleted` | comment | `item: uuid`, `mentions: [uuid]` | `createComment`, `updateComment`, `deleteComment` |
| `watch.added`, `watch.removed` | item | `member: uuid` | `watchItem`, `unwatchItem` |
| `merge.reported` | project | `branch: str`, `merge_commit: str`, `pull_request?: str`, `items_closed: [uuid]` | `reportMerge` |
| `plan.created` | plan | `human_id: str`, `kind: str`, `version: 1`, `sha256: str` | `createPlan` |
| `plan.revised` | plan | `version: int`, `sha256: str`, `body_changed: bool`, `approval_reset_from?: int`, `anchors_added: [str]`, `anchors_removed: [str]` | `revisePlan` |
| `plan.approved` | plan | `version: int` (the revision the approval wrote: same body, `body_changed: false`, its own number; no `plan.revised` entry for it), `approval: uuid` | `approvePlan` |
| `plan.superseded` | plan | `by: uuid`, `moved_items: [uuid]`, `moved_runs: [uuid]` (R26.9) | `supersedePlan` |
| `plan.owner_changed` | plan | `from: uuid`, `to: uuid` (the reason in `texts`, R26.8) | `updatePlanSettings` |
| `plan.settings_changed` | plan | `settings_version: int`, `changed: [str]`, `open_to_take?: bool`, `default_accountable?: uuid`, `milestone?: uuid` | `updatePlanSettings` |
| `plan.work_added`, `plan.work_removed` | plan | `items: [uuid]`, `runs: [uuid]`, `moved_from?: [{item: uuid, plan: uuid}]` (the reason in `texts`; the body, version and approval do not change) | `addPlanWork`, `removePlanWork` |
| `distribution.applied` | plan | `distribution: uuid`, `by: [hand\|capability\|load]`, `reassign_not_started: bool`, `units: int`, `basis_position: int`, `inputs_sha256: str` (each change has its own `item.assigned` or `step.assigned` entry naming the distribution; the reason in `texts`) | `applyDistribution` |
| `plan.body_drift_detected` | plan | `recorded_sha256: str`, `received_sha256: str` | `verifyPlanBody` (R26.6) |

### Execution

| Type | Subject | Payload | Emitted by |
| --- | --- | --- | --- |
| `session.started` | session | `host_kind: str`, `host_detected: str`, `host_version?: str`, `branch?: str`, `place?: {source?: uuid, part_kind?: str, part?: str}`, `surface?: str`, `liveness: heartbeat\|calls`, `hooks_state: str`, `resumed_from?: uuid`, `forked_from?: uuid` | `startSession`, `baton_session` |
| `session.resumed` | session | `source: resume\|clear\|compact` | `startSession` |
| `session.state_changed` | session | `from: str`, `to: active\|idle\|stale`, `reason: heartbeat\|activity\|timeout` | `system`, `heartbeatSession` |
| `session.branch_changed` | session | `from?: str`, `to: str` (a git session; its place changes too) | session events |
| `session.place_changed` | session | `source?: uuid`, `part_kind?: str`, `part?: str` (the label, sanitized), `from_source?: uuid`, `from_part?: str` | session events, `heartbeatSession`, `startSession` |
| `session.hooks_state_changed` | session | `hooks_state: active\|inactive\|unknown` | `system`, `baton doctor` report |
| `session.ended` | session | `reason: str`, `claims_released: int`, `waiting_removed: int`, `activities_abandoned: int`, `run_orphaned?: uuid` | `endSession`, `system` |
| `session.log_written` | session_log_line | `project: uuid`, `branch?: str`, `commits: [str]` | `writeSessionLogLine`, `endSession` |
| `status.posted` | status_block | `session: uuid` | `postStatusBlock` |
| `lane.started`, `lane.ended` | lane | `label: str`, `agent_type?: str`, `step?: uuid`, `outcome?: done\|unverified\|stopped\|lost` | `startLane`, `endLane`, `agent.start`, `agent.stop` |
| `activity.started`, `activity.paused`, `activity.resumed`, `activity.ended` | activity | `item: uuid`, `step?: uuid`, `state: str`, `outcome?: succeeded\|failed\|abandoned`, `active_ms?: int` | `startActivity`, `transitionActivity`, `system` |
| `tool.recorded` | session | `tool: str`, `paths: [path]`, `content_hashes: [str]` (git blob hashes), `outcome: ok\|error`, `duration_ms: int`, `tool_use_id?: str`, `moves?: [{from: path, to: path}]`, `branch?: str` | hook `edit.done` |
| `edit.inside_foreign_claim` | session | `path: path`, `claims: [uuid]`, `level: advise\|enforce`, `decision: warned\|denied` | hook `edit.intent`, `checkPaths` |
| `conflict.after_outage` | session | `path: path`, `claims: [uuid]`, `outage_from: time`, `outage_to: time` | `replaySession` |
| `outage.gap_recorded` | session | `dropped_events: int`, `from_seq: int`, `to_seq: int` | `replaySession` |
| `hook.unknown_payload` | session | `host_kind: str`, `event: str`, `keys: [str]` (field names only, the event's `unknown_keys`: at most 200, each at most 100 characters) | session events with `host.kind` `unknown` |
| `usage.reported` | session | `model?: str`, `input_tokens?: int`, `output_tokens?: int` (raw; reports next release) | hook `turn.end` |
| `run.started` | run | `plan?: uuid`, `mode: auto\|guided`, `estimate_minutes?: int`, `steps: int`, `calibration_ratio_permille?: int`, `playbook?: str` (registry ref), `playbook_digest?: str`, `item?: uuid`, `unassigned_steps?: [str]`, `after` | `startRun`, `startPlaybookRun` |
| `run.state_changed` | run | `from: str`, `to: str`, `reason?: session_end\|handoff\|carried` (`null` when a step's block or unblock moved the run; `handoff`: an accepted handoff, the removal handover included, gave the run to a receiver with no session, so it is orphaned at once) | `system`, `endRun`, `carryRun`, `acceptHandoff`, `deactivateMember`, `removeTeamMember` (the removal handover) |
| `run.ended` | run | `outcome: done\|ended` (`ended`: ended with a reason while a step was open, a decision waited or an approval was missing, D423; a forced end), `forced: bool`, `active_minutes_x10: int`, `estimate_minutes?: int` | `endRun`, a close or an approval that takes the run to `end` |
| `run.carried` | run | `to_session: uuid\|null`, `via: session\|handoff` (`null` only with `handoff`: the accept gave no session, as when every claim parked; the receiver's next session carries the run with `carryRun`, `via: session`) | `carryRun`, `acceptHandoff`, `deactivateMember`, `removeTeamMember` (the removal handover) |
| `run.note_posted` | run | — (text in `texts`) | `postRunNote` |
| `step.added` | step | `run: uuid`, `number: int`, `kind_of_work?: str`, `estimate_minutes?: int`, `depends_on: [int]`, `definition_key?: str`, `instance?: int`, `part_text?: uuid` (the part's name in `texts`, never in the payload, D761) | `addSteps`; `transitionStep` starting a step of instances many with `parts`, one entry for each instance after the first |
| `step.changed` | step | `changed: [str]`, `assignee?: uuid` | `updateStep` |
| `step.assigned` | step | `to_member?: uuid`, `to_team?: uuid`, `to_agent?: uuid`, `to_lane?: uuid`, `from_member?: uuid`, `from_team?: uuid`, `from_agent?: uuid`, `from_lane?: uuid`, `via: assign\|update\|take\|team_take\|distribution\|hand_back\|crew\|handoff` (`handoff`: an accepted handoff, or a handover's reassignment of a step held in another person's run, D190), `distribution?: uuid`, `request?: uuid`, `handoff?: uuid` (with `via: handoff`), `over_capacity?: {open: int, capacity: int}` (the reason in `texts`) | `assignStep`, `updateStep`, `takeStep`, `takeInboxItem`, `applyDistribution`, `answerRequest`, `acceptHandoff` and the handovers of `removeTeamMember`, `deactivateMember`, `updateProject`, `revokeProjectGrant` |
| `step.roles_changed` | step | `accountable?: {from?: uuid, to: uuid}`, `consulted_added: [{kind, id}]`, `consulted_removed: [{kind, id}]`, `informed_added: [{kind, id}]`, `informed_removed: [{kind, id}]`, `distribution?: uuid` | `assignStep`, `applyDistribution`, `addPlanWork` and `supersedePlan` (a run that joins a plan hands each open step that answers to the run's owner to the plan's default accountable, one entry each, the move's reason in texts; ADR 0044 decision 3) |
| `step.transitioned` | step | `from: str`, `to: str`, `glyph?: ✓\|⚠\|✗`, `outcome?: str`, `transition_to?: str` (the step key it led to, or `end`), `results: [uuid]`, `flagged_for_recheck: [uuid]`, `part_text?: uuid` (only on the start of a step of instances many with `parts`: the part its first instance works on, in `texts`, never in the payload, D849), `after` | `transitionStep`, `system` |
| `step.checkpointed` | step or activity | `cause: note\|result\|claim\|resume_note\|session_ended`, `results: [uuid]`, `claims: [uuid]` (the note in `texts`) | `postCheckpoint`, `postActivityCheckpoint`, `system` |
| `step.unverified` | step | `session: uuid` (the session that ended), `checkpoint: uuid`, `after` | `system` (session end, ADR 0037) |
| `step.resumed` | step | `session: uuid`, `checkpoint: uuid`, `after` | `resumeStep` |
| `step.reassigned` | step | `from_member?: uuid`, `from_agent?: uuid`, `to_member?: uuid`, `to_agent?: uuid`, `to_team?: uuid`, `checkpoint?: uuid`, `after` (the reason in `texts`) | `reassignStep` |
| `decision.opened` | decision | `run?: uuid`, `initiative?: uuid` (set for a decision asked in an initiative, whose chain holds the entry, with `project` null), `options: int`, `recommended: A-D`, `mode: str`, `addressee?: uuid`, `due_at?: time` (the deadline given, shown and never enforced) | `createDecision` |
| `decision.taken` | decision | `chosen: A-D`, `automatic: bool`, `by?: uuid` | `createDecision` (auto), `decide` |
| `decision.changed` | decision | `from: A-D`, `to: A-D` | `decide` |
| `decision.withdrawn` | decision | — | `withdrawDecision` |
| `message.sent`, `message.acknowledged` | message | `run: uuid`, `kind: question\|answer\|notice`, `to_lane?: uuid`, `to_member?: uuid` | `sendRunMessage`, `ackRunMessage` |

### Coordination

| Type | Subject | Payload | Emitted by |
| --- | --- | --- | --- |
| `claim.granted` | claim | `resource_key: str` (first pattern's key, [claims.md](../docs/architecture/claims.md#resource-kinds-and-the-key-grammar)), `kind: str`, `patterns: [pattern]`, `branch_scope: str`, `mode: str`, `fencing_token: int`, `lease_class: session\|member\|connector`, `enforcement: enforced\|advisory`, `part?: {scheme, value}`, `dataset?: {namespace, name, partition}`, `hold_until?: time`, `lease_end?: time`, `via: request\|queue\|handoff\|return\|advise_intent\|adoption` (`adoption`: a session took a parked claim, [claims.md](../docs/architecture/claims.md#p16-adopt-parked-claims-d65)), `auto: bool`, `listed: [uuid]` (compatible others shown) | `createClaim`, hook `edit.intent`, `system` (P8), handoff acceptance |
| `claim.carried` | claim | `handoff: uuid` (the pending handoff that carries it), `until: time` (the handoff's expiry, which the claim's lease follows), `after` | `createHandoff` (claims.md P10) |
| `claim.parked` | claim | `resource_key: str`, `kind: str`, `patterns: [pattern]`, `branch_scope: str`, `mode: str`, `fencing_token: int`, `for_member: uuid` (the receiver), `handoff: uuid`, `lease_end: time` (the lapse) | `acceptHandoff` when the receiver has no eligible session (claims.md P10, D65) |
| `claim.queued` | claim | `position: int`, `blocked_by: [uuid]`, `wait_until: time` | `createClaim` |
| `claim.conflict_observed` | claim | `path: path` (a watched save), `device: uuid`, `signal: str`, `observer_member: uuid` | `postWatchEvents` (ADR 0039) |
| `claim.denied` | claim | `reason: conflict\|queue_full\|policy`, `conflicts: [uuid]` | `createClaim`, hook `edit.intent` |
| `claim.renewed` | claim | `lease_end: time`, `via: request\|lock_work\|connector_call` (explicit renewals, lock renewals, and connector claims renewed by a call at half-life, ADR 0040), `lock_cause?: activity\|step\|claim\|branch\|action\|watch` (with `lock_work`: what renewed a work item lock, D149 as changed), `after` | `renewClaim`, `renewItemLock`, `system`, any call of a connector session |
| `claim.upgraded` | claim | `from: shared`, `to: exclusive`, `fencing_token: int` | `createClaim` |
| `claim.extended` | claim | `added_pattern: pattern`, `from: path` | hook `edit.done` with moves |
| `claim.released` | claim | `reason: released\|session_end\|item_closed\|returned\|device_lost\|token_revoked` (`device_lost`: the holding session's device was revoked, for either reason of `device.revoked`; `token_revoked`: the token that session used was revoked; both also for a claim the session carried in a pending handoff, D323), `device?: uuid` (with `device_lost`), `token?: uuid` (with `token_revoked`), `handoff?: uuid` (the pending handoff the claim left, D323) | `releaseClaim`, `system`, `revokeDevice`, `revokeToken` |
| `claim.withdrawn` | claim | — | `withdrawClaim` |
| `claim.expired` | claim | `reason: lease\|max_hold\|handoff_window\|wait_time\|session_stale` (`handoff_window` also ends a parked claim that lapsed unadopted) | `system` |
| `claim.transferred` | claim | `to_claim: uuid`, `handoff: uuid`, `reason?: accepted\|adopted\|member_removed` (`null` reads as accepted) | `acceptHandoff`, `deactivateMember`, session start and return from stale (adoption, P16) |
| `claim.broken` | claim | `by: uuid`, `holder_was_active: bool` (reason in `texts`) | `breakClaim` |
| `claim.token_rejected` | claim | `presented_token: int`, `current_state: str`, `operation: str` | any claim-scoped call (R4.8) |
| `claim.met` | claim | `by_session: uuid`, `path?: path`, `option?: wait\|request_handoff\|pick_other_work` (contention; next release notifies, R6.5) | checks |

### Ledger

| Type | Subject | Payload | Emitted by |
| --- | --- | --- | --- |
| `result.recorded` | result | `kind: str`, `kind_ref: str`, `natural_key: str`, `source: observed\|reported`, `activity?: uuid`, `step?: uuid`, `item?: uuid`, `details: {…}` (the `ResultDetails` of [openapi.yaml](openapi.yaml), no contents; a commit's `author` is a member id or `null`, never an email or its hash, G-3; a commit the post-commit hook records has `session_resolution`, and `session_candidates` when it is `ambiguous`, R13.4) | `recordResult`, hook `commit.done`, `push.intent` |
| `result.superseded` | result | `by: uuid`, `reason: rewritten\|newer` | `recordResult` |
| `check.recorded` | check | `result: uuid`, `kind: str`, `kind_ref: str`, `command: str` (safe words, or the kind key), `outcome: passed\|partial\|failed`, `output_sha256?: str`, `independent: bool`, `citations?: [{citation: uuid, outcome: unchanged\|changed\|gone\|unreachable, observed_sha256?: str}]` (fact checks; the observed passage is never stored) | `recordCheck`, `baton_citation_check` |
| `finding.recorded` | result | `confidence?: str`, `topic?: str`, `citations: [{citation: uuid, ordinal: int, target_key: str, quote_sha256: str, retrieved_at: time (client), archive_url?: str}]` (statement and quotes in `texts`, D89; the hash only here) | `recordFinding`, `baton_finding_record` |
| `result.verification_changed` | result | `from: str`, `to: str`, `check?: uuid` | `recordCheck` |
| `approval.recorded` | approval | `target_kind: str`, `target: uuid`, `verdict: approved\|rejected`, `covers_version?: int`, `evidence: [uuid]`, `evidence_kind?: check\|result` (`null` reads as `check`; `result` for a step that requires no check, approved against the results it produced, D124), `self_approved_single_member: bool`, `approver_wrote?: {count: int, inputs: [{result: uuid, version: int}]}` (an approval of a result or a step: the inputs the approver wrote, at most 20, as recorded with the approval; D454) | `approveResult`, `rejectResult`, `approveStep`, `approvePlan` |
| `trace.linked` | the edge's from-node | `relation: str`, `to_type: str`, `to_id: str` (only for explicit links; implicit edges ride on the fact's own entry) | `createTraceLink` |
| `accounting.interval_closed` | session | not journaled: intervals are derived state (listed here so nobody adds it) | — |

### Handoffs and inbox

| Type | Subject | Payload | Emitted by |
| --- | --- | --- | --- |
| `handoff.proposed` | handoff | `receiver_kind: str`, `receiver: uuid`, `claims: [uuid]`, `items: [uuid]`, `runs: [uuid]`, `expires_at: time` (context in `texts`). The sending session is `after.sender_session`: the session that sent the handoff, or `null` when the person sent it herself, as from the console, whose sign-in session works in no project and sends nothing (D636, D675; the handoff's `sender_kind` is `member`) | `createHandoff` |
| `handoff.acknowledged` | handoff | `by: uuid` | `acknowledgeHandoff`, briefing shown |
| `handoff.accepted` | handoff | `by: uuid`, `session?: uuid` (the session that got the session-bound claims; `null` when every claim parked, set with `parked_claims` when a split accept parked the git path claims), `new_claims: [uuid]`, `parked_claims?: [uuid]`, `parked_until?: time` | `acceptHandoff` |
| `handoff.claims_adopted` | handoff | `session: uuid`, `claims: [uuid]` (the parked claims), `new_claims: [uuid]` | session start and return from stale (P16) |
| `handoff.declined`, `handoff.withdrawn`, `handoff.expired` | handoff | `returned_claims: [uuid]`, `released_claims: [uuid]` | `declineHandoff`, `withdrawHandoff`, `system` |
| `handoff.claims_released` | handoff | `claims: [uuid]` (sorted; the carried claims a revocation released), `reason: device_lost\|token_revoked`, `device?: uuid`, `token?: uuid`, `after` (the handoff keeps its state; `claims` loses them and `version` moves). One entry per pending handoff, in the revocation's transaction; it feeds one inbox item of kind `notice` per receiver (each member of a receiving team, one group), ref the handoff, whose summary names the claims (the first 5 resources, then the count) and the reason in baton's fixed words, such as "2 claims left Ana Ruiz's handoff because Ana Ruiz's device ana-mbp was revoked: `report.md` §Findings, `sales/2026-q4`" (naming the claims' device or session, never the receiver's: "because Ana Ruiz's device ana-mbp was reported lost" for a lost device, "because the token of Ana Ruiz's session on ana-mbp was revoked" for one token, "1 claim left …" for one claim; past 5, "and N more"; D340, ADR 0052) | `revokeDevice`, `revokeToken` |
| `request.sent` | request | `kind: question\|review\|approval\|handoff\|take`, `unit?: str` (a take: `item:<id>` or `step:<stp_ id>`), `for?: person\|agent`, `decider_basis?: accountable\|plan_owner\|maintainer`, `to_kind: member\|team\|agent`, `to: uuid`, `subject_ref?: str`, `due_at: time` | `createRequest`, `baton_ask`, `system` (step approval requests, D115) |
| `request.answered`, `request.declined`, `request.withdrawn`, `request.expired` | request | `by?: uuid`, `accepted?: bool` (a take request), `reason?: step_approved\|step_left_running\|approver_ineligible\|run_ended\|taken_by_other\|unit_closed\|project_archived\|plan_superseded\|requester_ineligible` (the last five: `system` withdraws a take request, R56.5, R56.8) (set only when `system` withdraws a step approval request: the step has its approvals or left running, the approver no longer holds the role or can no longer give an approval that counts (`approver_ineligible`, D861), or its run ended (`run_ended`, R28.4); step approval requests never expire while the step runs, D123) | `answerRequest`, `declineRequest`, `withdrawRequest`, `system` |
| `request.passed` | request | `from: uuid`, `to: uuid`, `reason: away\|no_role` (a take request's decider is away or holds no role, R56.3) | `system` |

### View marks

View marks are not journaled. Two writes change only what their own member sees, and append no entry: an
inbox item marked done (`markInboxDone`, `inbox_items.done_at`) and an accepted handoff dismissed from the receiver's
briefing (`dismissHandoff`, `handoffs.dismissed_at`, the receiver only). Neither changes a record's version, and
`dismissed_at` is excluded from the handoff's history ([data-model.md](../docs/architecture/data-model.md#journal-positions-and-history-tables)),
like other volatile columns. Listed here so nobody adds an entry type for them.

### Knowledge

| Type | Subject | Payload | Emitted by |
| --- | --- | --- | --- |
| `lesson.recorded` | lesson | `human_id: str`, `kind: str`, `severity: str`, `anchors: {files: [pattern], commands: [str], errors_count: int, activities: [str], stack: [str]}`, `shared?: bool` (true when recorded with trust `console` or `device_cli`, D47) | `createLesson` |
| `lesson.confirmed` | lesson | `via?: console\|import` (`null` reads as console; the confirming person is the attribution: trust `console`, or trust `imported` for the importing member's own lessons, D67) | `confirmLesson`, `confirmLessons` (D47), the devkit importer |
| `lesson.changed` | lesson | `version: int`, `changed: [str]` | `updateLesson` |
| `lesson.recurred` | lesson | `occurrences: int`, `session?: uuid` | `recurLesson` |
| `lesson.status_changed` | lesson | `from: str`, `to: open\|dormant\|prevented\|retired` | `updateLesson`, `retireLesson` |
| `lesson.superseded`, `lesson.merged` | lesson | `by: uuid` | `supersedeLesson`, `mergeLessons` |
| `lesson.recalled` | lesson | `session: uuid`, `anchor_kind: file\|command\|error\|activity\|stack`, `anchor: str` (the matched file pattern, command word or the index of the error anchor), `surface: briefing\|hook\|mcp` (OQ-25 answer); only for a lesson the text shows, so a lesson the session-start text collapsed is not recalled ([hooks.md](hooks.md#answers)) | briefing, hook answers, `recallLessons` |

### Personal data in these entries

Capacity is a number in `member.capacity_changed` and `agent.capacity_changed`; away periods appear only as their id
and dates in `member.away_added` and `member.away_removed`, and their notes, like every reason of an assignment, a
take request, a distribution or a removal, live in `texts`, so erasure scrubs them (ADR 0016). A person's load is
never journaled: it is computed when read (ADR 0045). Away periods are kept while the membership lasts; payloads hold
dates and ids only, and none of this reaches a vendor's tool results beyond what the reader may see.

## Live stream

`GET /v1/stream` (operation `streamEvents`) is `text/event-stream`:

```text
id: 48213
event: io.firefly.baton.claim.granted
data: {"specversion":"1.0","id":"jre_01jfb0…","source":"/orgs/acme/projects/acme/payments","type":"io.firefly.baton.claim.granted","subject":"claim:clm_01jfb0…","time":"2026-12-21T10:02:03.123456Z","datacontenttype":"application/json","dataschema":"https://baton.firefly.dev/schemas/events/claim.granted/v1.json","batonchain":"chn_01jf…","batonseq":1042,"batontrust":"device_hook","data":{…}}

: keep-alive
```

- `id` is the live event id; reconnect with `Last-Event-ID` to receive every later event of the last 2 hours in
  order, none twice (R10.2). An id older than the table holds answers one `io.firefly.baton.stream.reload` event,
  then live events.
- `data` is a CloudEvent ([ADR 0013](../docs/adr/0013-cloudevents-envelope.md)) whose `data` member holds the entry
  payload with ids as TypeIDs, plus `attribution` resolved to the display names the reader may see, plus the free
  texts the reader may see under `texts`.
- `batonposition` is the journal position of the entry's transaction (an extension attribute beside `batonchain`,
  `batonseq` and `batontrust`): a client that re-reads after an event passes it as `min_position`, so the read
  reflects at least that change. It is `null` for the events beyond the journal below.
- Query parameters: `project` (repeatable), `types` (comma-separated prefixes such as `claim.,handoff.`),
  `member=me` (only what concerns the reader).
- Events beyond the journal: `io.firefly.baton.presence.digest` (every 30 seconds per project:
  `{"sessions": [{"id", "state", "last_seen_at", "branch", "turn_started_at"}]}`),
  `io.firefly.baton.claim.lease_warning` (10 minutes before the maximum hold, and before a connector claim's own
  lease end, ADR 0040; below), `io.firefly.baton.inbox.item_added`
  (to its member only), `io.firefly.baton.stream.reload`.
- `io.firefly.baton.claim.lease_warning` is not journaled: `batonchain`, `batonseq` and `batontrust` are `null`,
  `subject` is `claim:<clm_ id>`, and `data` is
  `{"claim": "clm_…", "warning": "max_hold"|"lease", "ends_at": time|null, "session": "ses_…"|null,
  "attribution": {"member": …}, "texts": []}`: `max_hold` before the maximum hold ends, `lease` before a connector
  claim's own lease ends, `ends_at` the moment it ends, `session` the holding session, and the attribution's member
  the holder, so `member=me` finds it. It goes to the readers of the claim's project; a claim of no project warns
  its holder and admins only, and a service account's claim of no project warns no one.
- Visibility: an event is sent to a reader who may see its project (or, for organization chain events, admins and
  auditors, and the member concerned); inbox events only to their member. Filtering is done per event at fan-out.
  `claim.carried`, `claim.parked` and `handoff.claims_adopted` go to the project's readers, with the `handoff` member removed for a
  reader who may not see that handoff (only its sender, receiver and admins may), so others read a reserved claim
  without its context.
- A comment line (`: keep-alive`) every 15 seconds.

Agents do not hold the stream: their notices arrive once in the next hook answer or MCP tool answer
(`session_notices`, [hooks.md](hooks.md#answers)).

## Webhooks (next release)

Each delivery is one CloudEvent in structured JSON (`Content-Type: application/cloudevents+json`), the same event
the live stream carries minus free texts unless the endpoint opts in, signed with
`Baton-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256(secret, "<t>.<body>")>`, retried with exponential backoff
(1 minute doubling to 1 hour) for 24 hours through pyfly's transactional outbox, deduplicated by `id`. Event types
offered first: `claim.granted`, `claim.denied`, `claim.expired`, `claim.broken`, `handoff.*`, `item.transitioned`,
`approval.recorded` (R19.1).

## Versioning the catalog

Each type's payload schema is published in the registry as `baton:journal-payload/<name>@<type_version>` (and each
live event as `baton:live-event/<name>@1`), where `<name>` is the type with each dot replaced by a hyphen
(`claim.granted` is `claim-granted`, `item_type.created` is `item_type-created`), since registry names take no dot and
no type has a hyphen, so the mapping is one to one; the entry's `type` and the CloudEvent `type` keep the dots, built by the server from this catalog; the CloudEvent's `dataschema` names
it, and a contract test checks every entry the suite writes against it (R48.5). A type's payload may gain optional
fields in place (`null` until set) without a version change; removing or
retyping a field, or changing its meaning, makes `type_version` 2 and a new `dataschema` URL, and both versions stay
readable. Consumers ignore unknown fields and unknown types. Canonical content of version 1 entries never changes,
so old hashes stay valid forever.

## Changelog

### 2026-12-25: a decision asked in an initiative

- **Added:** `decision.opened.initiative`, the initiative a decision was asked in (`DecisionCreate.initiative`,
  AC-135). The entry goes to the initiative's chain with `project` null, as the initiative's items and plans do, and
  the field names it in the payload so a fold of `decisions` reads it without resolving the chain. No release has
  written the entry, so `type_version` stays 1.

### 2026-12-24: a merge's changelog line names its pull request and commit

- **Added:** `item.transitioned.merge_commit` and `item.transitioned.pull_request`, optional and set only with
  `event: merged`. They hold the merge commit and the pull request URI of the `reportMerge` that closed the item, so
  the item's changelog names both (R24.7, AC-96). Entries written before carry neither field.

### 2026-12-24: an unnamed commit with two live sessions is ambiguous

- **Added:** a commit's `result.recorded.details` carries `session_resolution` (`named`, `only_live`, `ambiguous`,
  `none`) and, when `ambiguous`, `session_candidates`, the ids of the live sessions that could have made it (UUIDs
  here, `ses_` ids in the live event and on the wire; R13.4, AC-46, [hooks.md](hooks.md#git-hooks)). The entry's
  attribution then names no session.

### 2026-12-24: an enabled service account, and the restore's cited entries

- **Added:** `service_account.enabled` (subject the account, no payload, the admin's reason in `texts`), journaled
  by `updateServiceAccount` when it enables a disabled account, as `service_account.disabled` is when it disables
  one. `revocations.sql` then lists a `service_account` line only for an account whose last disable no enable
  follows, so a restore no longer disables again an account the organization enabled after it (D875).
- **Changed:** the fixed reason of `org.legal_hold_set` and `org.legal_hold_released` from
  `baton-server revocations reapply` ends with `: journal entry <seq> of the replaced database, recorded <time>`,
  and the reason of a held member's `data_request.approved` from `baton-server erasures reapply` ends with
  `; erased after the restored moment: journal entry <seq> of the replaced database, recorded <time>`: each cites
  the replaced database's entry it applies (ADR 0037).

### 2026-12-24: the first instance's part

- **Added:** `step.transitioned` carries the optional `part_text` when `transitionStep` starts a step of instances
  many with `parts`: the part the first instance works on, whose `step.added` entries name only the instances after
  it (D761), so every instance's part is in the journal (D849). An optional field added in place, so `type_version`
  stays 1.

### 2026-12-24: sign-in, hold and data request changes applied again after a restore

- **Changed:** `baton-server revocations reapply` also writes, as `system`, `identity_provider.disabled` and
  `.removed` (with the removal's `member.identity_unlinked` and `identity_link.revoked`), `identity_link.revoked`,
  `domain.removed`, `service_account.disabled` (with `token.revoked` for its tokens) and `org.legal_hold_set` or
  `org.legal_hold_released` with a fixed reason: the five line kinds `provider`, `identity_link`, `domain`,
  `service_account` and `legal_hold` of `revocations.sql`. It never turns anything on: a provider the restored
  organization requires stays on, `still required`, and every active admin is told (ADR 0037).
- **Changed:** `member.role_changed` from `baton-server admins add` carries a fixed reason with the operator's
  `--ticket` reference instead of free text, and every active admin is told (D815).
- **Changed:** `data_request.created`, `.approved` and `.completed` are also written as `system` by
  `baton-server erasures reapply`, each approval and completion with a reason text; `data_request.created` gains the
  optional `asked_at`, written only by `baton-server data-requests reapply`, which creates a request the restore lost
  again with its original id and asked time, so its deadline stays, and never approves it (D814).
- **Changed:** a deactivation with no successor, applied again after a restore, publishes
  `MemberDeactivatedWithoutHandoff`, so the member's chat connectors lose their sign-ins as at any deactivation.
- **Added:** `identity_provider.secret_resealed` (`fields`, `key_id`), source `system`, from the hourly job that
  seals client secrets again after a key rotation (D822). No release has written these entries, so `type_version`
  stays 1.

### 2026-12-24: revocations applied again after a restore

- **Changed:** `token.revoked`, `device.revoked`, `delegation.revoked`, `member.deactivated` and
  `member.role_changed` are also written as `system` by `baton-server revocations reapply`, which applies again
  after a restore the revocations the restored database lost (ADR 0037); it never raises a role, and a re-applied
  `device.revoked` carries no reason text. `member.role_changed` is also written as `system` by
  `baton-server admins add`, with the operator's reason, when the only active admin is a member a restore erases.
- **Changed:** the admins' notice of a deactivation with no successor names the member by pseudonym only when the
  erasure ran; under a legal hold and for a member deactivated again who is not erased it names nobody.
- **Added:** `operation.reported` kinds `connector_watermark_set` (target the OAuth client id) and
  `console_sessions_ended` (no target), source `system`. No release has written these entries, so `type_version`
  stays 1.

### 2026-12-24: lesson anchors on resources wait for a later release

- **Removed:** `lesson.recorded.anchors.resources` and `lesson.recalled.anchor_kind` `resource`: v1's lessons have
  no resource anchors (R29.1, D631, D808), so no release writes either; a later release adds them back
  (F-iic6aey9h2wj). `type_version` stays 1.

### 2026-12-24: runner entries are later

- **Changed:** `runner_environment.mapped` and `runner_environment.changed`, `token.issued` of kind `runner` and
  the runner exchange's `device.registered` are emitted later, not by the next release: the runner token exchange
  waits until individual plans only (R38.19) is lifted (R38.17, R38.22, ADR 0041). v1 writes none of them, and
  `device_label` `runner` stays a reserved value. No type changes, so `type_version` stays 1.

### 2026-12-24: lesson anchors on resources

- **Added:** `lesson.recorded.anchors.resources` and `lesson.recalled.anchor_kind` `resource` with the matched resource
  key as `anchor`: a lesson anchored on a dataset, a question or a document (D535, R29.1) returns to v1 (D748 reverses
  D631). Resource keys are names of the work, like paths, never contents. No release has written either entry, so
  `type_version` stays 1.

### 2026-12-24: the inputs an approver wrote

- **Added:** `approval.recorded.approver_wrote`, the count and the first 20 inputs the approver wrote of what they
  approved, each by result id and version, as `Approval.approver_wrote` records them (D454). It returns to v1 (D748
  reverses D630). No release has written the entry, so `type_version` stays 1.

### 2026-12-24: a decision's deadline

- **Added:** `decision.opened.due_at`, the deadline `createDecision` was given (`DecisionCreate.due_at`), shown on the
  decision and as its inbox item's `ends_at`, never enforced (D748). No release has written the entry, so
  `type_version` stays 1.

### 2026-12-24: an open import's identity map changes

- **Added:** `import.map_changed` from the new `updateImport`: the new map's `identity_map_sha256`, computed as
  `import.started`'s, and the counts of identities added, removed and remapped; never an identity (ADR 0015 as amended,
  D748).

### 2026-12-24: a deactivation applied again after a restore

- **Changed:** `member.deactivated.successor` and `handoff` are `uuid|null`: both are `null` only when
  `baton-server erasures reapply` applies a deactivation again after a restore and the restored database does not hold
  its successor as another active person. Nothing is handed over, and every other active admin gets an inbox notice
  that names the member by the pseudonym their erasure gives and says their open work (items, claims and runs) stays
  with them until an admin hands it to another member (D766). Every other deactivation names both, as before. No
  release has written the entry, so `type_version` stays 1.

### 2026-12-24: one instance per part

- **Added:** `step.added` from `transitionStep` when a step of instances many starts with `parts`: one entry for
  each instance after the first, with `definition_key`, `instance` and `part_text` (D761).

### 2026-12-24: a run that joins a plan

- **Changed:** `step.roles_changed` is also written by `addPlanWork` and `supersedePlan`, once for each open step of
  a joining run that answered to the run's owner and now answers to the plan's default accountable.

### 2026-12-24: trust follows the call

- **Changed:** an entry's `trust` is the writing call's, never its session's starting trust, so a status, lane or
  other session write made at `/mcp` is `mcp_device` or `mcp_connector` (D752).

### 2026-12-23: a compromised token's period

- **Changed:** `token.compromise_reported` names a period the token was usable: `usable_from` is never before the
  token's issue and never after `usable_until`, and a token already revoked can be reported again by its member with
  a recent sign-in or by an admin, as one more entry whose period ends at the revocation (D691). The payload and
  `type_version` stay as they were.

### 2026-12-23: handoffs sent from the console

- **Changed:** `handoff.proposed` says who sent the handoff: `after.sender_session` is `null` for a handoff the
  person sent from the console, which is hers and names no sending session (D675). The payload and `type_version`
  stay as they were.

### 2026-12-23: failed exports, imported chains

- **Added:** `data_request.failed` for an export that failed 5 passes in a row (D647).
- **Changed:** `imported.audit_record.link_checked` says which link baton checks: within the chain of the record's
  file and of the member its machine maps to (D635); an already applied record is the organization's, not only this
  import's.
- **Changed:** `imported.audit_record.link_checked` says what a true flag does not prove: that the record came from
  its chain's machine (D635).
- **Changed:** `imported.audit_record.original_member` is the member the record's chain's machine maps to, never the
  actor the record names (D653). No release has written the entry, so `type_version` stays 1.

### 2026-12-23: the Run view and invitations

From the Run view plan P-iib5l9mdznst, before any entry exists:

- **Changed:** `item.reranked` names its neighbors `follows` and `precedes`; `after` is the item's verified state as
  in every item entry (D498).
- **Added:** `run.ended.outcome` `done|ended`: `ended` when a run ends with a reason while a step was open, a
  decision waited or an approval was missing (D423).
- **Added:** `member.invitation_replaced`, recorded before the new invitation's `member.invited` when an expired
  invitation of the same email that nobody accepted is replaced (D437).
- **Added:** `member.invitation_withdrawn` from `deleteInvitation`, so withdrawing an invitation leaves a record
  (D455).
- **Added:** `request.withdrawn.reason` `run_ended`: a run's end withdraws the approval requests its steps wait on
  (R28.4).
- **Added:** the live stream's `batonposition`, the entry's journal position, which a re-read passes as
  `min_position`; `null` beyond the journal.

### 2026-12-22: stopped imports, verified audit records, revocations and joins

From the import spec P-iiat2zghbmoc and [ADR 0052](../docs/adr/0052-what-a-revocation-ends-and-a-members-email-at-a-join.md),
before any entry exists:

- **Added:** `claim.carried` (D420): carrying a claim in a proposed handoff moves its `carried_by` and version, so
  state verification can follow it.
- **Added:** `import.abandoned` from the new `abandonImport` (D337); `unverified_audit_records` on
  `import.completed` and `import.abandoned`, and `hash_checked` and `link_checked` on `imported.audit_record`
  (D339).
- **Added:** `target` on `imported.audit_record`, the work item or plan the record names, so the trace shows on
  that node whether baton verified its imported records (`TraceNode.imported_checks`, D364).
- **Added:** `claim.released.reason` values `device_lost` and `token_revoked`, with `device`, `token` and `handoff`;
  `handoff.claims_released`, which feeds the receiver's inbox notice (D323, D340); `device.revoked.claims_released`.
- **Added:** `sign_in.refused.reason` value `email_of_member`, whose `member` is the active member who holds the
  email (D342).
- **Added:** `sign_in.refused.reason` value `subject`, an ID token that names no subject (D376).
- **Changed:** a revocation releases a session's claims with `device_lost` or `token_revoked` instead of
  `session_end`, carried claims included.

### 2026-12-22: refused sign-ins and lock changes

From [ADR 0051](../docs/adr/0051-refused-sign-ins-emulated-issuers-the-requirement-start-lock-changes-and-the-session-start-text.md),
before any entry exists:

- **Added:** `sign_in.refused` and `sign_in.refusals_counted` on the organization chain (AC-385, D326);
  `org.sign_in_policy_changed.required_since` (D328); `item.lock_changed` with `after`, so the `work_items` fold sees
  a lock end or move while the item is not in progress (the Code reviewer's finding, D329).
- **Changed:** `member.identity_linked` is not written by the backfill of revision 0047, and its `via` loses
  `backfill` (D325); `lesson.recalled` is written only for a lesson the text shows (D330).

### 2026-12-22: sign-in review and run versions

From the Security engineer's review of ADR 0049 (M1757) and the first state verification (D313):

- **Added:** `identity_provider.mappings_changed.before` and `after`; `team.member_added`, `team.member_removed` and
  `team.role_changed` with `via: mapping` carry `console_session`.
- **Changed:** a run's `version` counts only the run's own changes; a step's change moves only the step's
  `version` (D313). No entry changes shape.

### 2026-12-22: organization sign-in

From [ADR 0049](../docs/adr/0049-organization-sign-in-through-its-own-identity-provider.md) (R61), before any entry
exists:

- **Added:** `identity_provider.*`, `org.sign_in_policy_changed`, `domain.*`, `member.identity_linked`,
  `member.identity_unlinked`, `identity_link.*`, `member.break_glass_signed_in`, `member.sign_in_suspended` and
  `team.mapping_kept_lead` on the organization chain; no payload holds a secret, an issuer and subject pair, an email
  or the claims a test received.
- **Added:** `member.joined.via` value `domain` and `provider`; `team.member_*.via` with `provider`;
  `operation.reported` kind `provider_groups_overage`.

### 2026-12-22: contract gaps, seventh pass

- **Added:** `project.changed.handoffs`, every handoff a change of team created, since a team move hands over the
  work of each person who leaves (the Senior engineer, D242); `handoff` stays for the one-handoff case and is
  deprecated. Readers take `handoffs` when present.

### 2026-12-22: contract gaps, sixth pass

From [ADR 0048](../docs/adr/0048-viewers-and-revoking-a-grant.md), before any entry exists:

- **Added:** `item.assigned.via` and `step.assigned.via` value `handoff`, with `handoff`, from `acceptHandoff` and
  the handovers (the Backend engineer's `Via.HANDOFF`).
- **Added:** `project.grant_set` and `project.grant_removed` role `viewer`, `previous_role` and `handoff`, from
  `revokeProjectGrant` (D201); `team.*` role `viewer` and `team.role_changed.handoff` (D200).

### 2026-12-21: contract gaps, fifth pass

As the Backend engineer built them, before any entry exists:

- **Added:** the data of the live event `io.firefly.baton.claim.lease_warning` (claim, warning, end, session,
  holder) and its audience.
- **Added:** `run.state_changed.reason` `handoff`, from `acceptHandoff` and the removal handover
  (`deactivateMember`, `removeTeamMember`), which also emit `run.carried`.

### 2026-12-21: person confirmations

From [ADR 0047](../docs/adr/0047-places-person-confirmations-and-chain-breaks.md), before any entry exists:

- **Added:** `person_confirmation.requested`, `.approved`, `.declined` and `.used` (D169).

### 2026-12-21: plans decide who does what, the board, projects and teams

From [ADR 0044](../docs/adr/0044-plans-decide-who-does-what.md), [ADR 0045](../docs/adr/0045-work-board-projects-and-teams.md)
and [ADR 0046](../docs/adr/0046-fields-the-console-reads-and-connector-cleanup.md), before any entry exists:

- **Added:** `plan.owner_changed`, `plan.settings_changed`, `plan.work_added`, `plan.work_removed`,
  `distribution.applied`, `item.roles_changed`, `item.reranked`, `step.assigned`, `step.roles_changed`,
  `session.place_changed`, `request.passed`, `milestone.created`, `milestone.changed`, `milestone.transitioned`,
  `board.limits_changed`, `member.capacity_changed`, `member.capabilities_changed`, `member.away_added`,
  `member.away_removed`, `agent.capacity_changed`.
- **Added (optional fields):** `item.assigned` names the previous holder, the path and the distribution or request;
  `item.transitioned.via` and `wip`; `claim.renewed.lock_cause`; `request.sent` and `request.*` for take requests;
  `session.started.place` and `surface`; `run.started.plan`; `plan.superseded.moved_items` and `moved_runs`;
  `project.changed.previous`, `project.archived.from_status`; `team.created.leads`, `team.member_removed.handoff`;
  `step.reassigned.to_team`; three `operation.reported` kinds of the connector cleanup (D154).
- **Changed:** registry names of payloads map the type's dots to hyphens (`claim-granted`).

### 2026-12-21: contract gaps, third pass

From the devkit importer ([ADR 0015](../docs/adr/0015-devkit-importer-and-backend-contract.md), amended), before any
entry exists:

- **Added:** `import.started.identity_map_sha256`, the digest of the identity map the admin approved (C-MG-02, D125).
- **Added:** `note.section_changed.title` for a section of kind other (D130); `section` may be `other-<slug>`.
- **Added:** `initiative.section_changed` from the new `updateInitiativeSection` (D130, D131).

### 2026-12-21: contract gaps, second pass

Changes of version 1 payloads made before any entry exists, like those of the threat model review
([ADR 0043](../docs/adr/0043-approvals-from-a-chat-maintainer-writes-and-view-marks.md)):

- **Changed:** `run.carried.to_session` is `null` when an accept gave the run no session (every claim parked); the
  receiver's next session carries it with `carryRun`. `handoff.accepted.session` is set with `parked_claims` on a
  split accept.
- **Added:** `member.joined.via` value `import` (the devkit importer's placeholder members, the Security engineer);
  `approval.recorded.evidence_kind` (`result` for a step approved against its results, D124);
  `request.withdrawn.reason` for the step approval requests baton withdraws (D123, OQ-83).
- **Added:** [view marks](#view-marks) are not journaled: `markInboxDone` and `dismissHandoff`.

### 2026-12-21: contract gaps from the builders

- **Added:** `member.profile_changed` for a changed display name or time zone, from `updateMember` and the new
  console-only `updateMe` ([ADR 0042](../docs/adr/0042-role-scoped-writes-self-service-and-version-usage.md)).
- **Changed:** `team.member_added`, `team.member_removed` and `team.role_changed` also come from a team lead in the
  console, not only from an admin; the entry's actor says which.

### 2026-12-21: positions, the verified state, multipurpose entries

- **Added:** `txn_id` and the journal position outside the hashed content; `last_position` in checkpoints; `after`
  on the entries of claims, work items, handoffs, and runs and steps, and [State verification](#state-verification)
  (ADR 0035, ADR 0036).
- **Added:** trust level `device_watch`; entry types `schema.published`, `schema.withdrawn`, `item_type.created`,
  `item_type.changed`, `agent.capabilities_changed`, `journal.state_verified`, `retention.state_removed`,
  `corpus.entry_added`, `corpus.entry_removed`, `document.alias_learned`, `watch.observed`, `step.checkpointed`,
  `step.unverified`, `step.resumed`, `step.reassigned`, `claim.conflict_observed`, `finding.recorded`; playbook fields
  on `run.started`, outcomes on `step.transitioned`, kinds on `check.recorded` and `result.recorded`.
- **Added:** payload schemas in the registry (`baton:journal-payload/<type>@n`).

### 2026-12-21: parked claims, console flows and implementers' points

- **Added:** `claim.parked` and `handoff.claims_adopted` (D65, [ADR 0029](../docs/adr/0029-parked-claims-after-an-accepted-handoff.md));
  `claim.granted.via` value `adoption`; `claim.transferred.reason`; `handoff.accepted.parked_claims` and
  `parked_until`, and its `session` is `null` when the claims parked.
- **Added:** `item.transitioned.lock_holder` and the system event values `lock_expired`, `merged`, `reconcile` and
  `delegate` (R24.3 to R24.7).
- **Changed:** `plan.approved.version` names the revision the approval writes; no `plan.revised` entry for it.
- **Added:** `lesson.confirmed.via` (`import` for the importing member's own lessons, D67, and the bulk
  `confirmLessons`); `access.member_history_read.operation` value `getSession` (D62,
  [ADR 0030](../docs/adr/0030-console-only-flows-and-imported-lesson-confirmation.md)).

### 2026-12-21: threat model, compliance and data design review

- **Changed:** verification checks every external checkpoint read from the sink, and their links; new failures
  `checkpoint_chain_broken` and `sink_unreadable` (C-BE-26, TM-06).
- **Changed:** imported entries carry `original_member` (a member or placeholder id) instead of the `user@machine`
  string (G-2); commit results carry an `author` member id and no email hash (G-3, TM-20). Both are type changes
  of version 1 payloads made before any entry exists.
- **Added:** `access.member_history_read` (D51), `data_request.downloaded` and `data_request.expired` (D55),
  `lesson.confirmed` and `lesson.recorded.shared` (D47), `token.rotated.reason` (D54), the connector and admin token
  kinds (D45, ADR 0024), and `hook.unknown_payload` fed by `HookEvent.unknown_keys`.
