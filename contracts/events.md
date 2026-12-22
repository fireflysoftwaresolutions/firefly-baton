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
- `device_label` is set when there is no device record: `web_console`, `connector`, `cloud`, `runner`.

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
| `org.settings_changed` | org | `changed: [str]` (field names), `retention_months?: int`, `stale_end_minutes?: int`, `idle_after_minutes?: int` | `updateOrganization` |
| `org.surface_changed` | org | `surface: claude_connectors\|chatgpt_app\|api_tokens`, `enabled: bool` | `updateOrganization` |
| `schema.published` | schema | `ref: str`, `kind: str`, `digest: str`, `project?: uuid`, `based_on?: str` | `publishSchemaVersion`, `createItemType`, `updateItemType`; `system` for the baton namespace at start |
| `schema.withdrawn` | schema | `ref: str`, `fixed_by: str` | `withdrawSchemaVersion` |
| `item_type.created`, `item_type.changed` | item_type | `key: str`, `prefix: str`, `template: str`, `changed?: [str]`, `hidden?: bool` | `createItemType`, `updateItemType` |
| `agent.capabilities_changed` | agent | `capabilities: [str]` (sorted), `surfaces: [str]` (sorted) | `updateAgent` |
| `journal.state_verified` | org | `agree: bool`, `position: int`, `families: [str]`, `checked: {…}`, `difference?: {family, subject, field, journal_position}` (values omitted) | `verifyState` |
| `retention.state_removed` | org | `table: str`, `rows: int`, `cutoff: time` | `system` (state cleanups that history must see, ADR 0036) |
| `org.legal_hold_set`, `org.legal_hold_released` | org | — (reason in `texts`) | `updateOrganization` |
| `team.created`, `team.renamed`, `team.archived` | team | `name?: str`, `leads?: [uuid]` (on `team.created`) | `createTeam`, `updateTeam` |
| `team.member_added`, `team.member_removed`, `team.role_changed` | team | `member: uuid`, `role?: lead\|member\|viewer`, `handoff?: uuid` (the handoff that moved the removed member's open work, D146, or a new viewer's, D200; the reason in `texts`) | `addTeamMember`, `removeTeamMember` |
| `member.invited` | invitation | `org_role: str`, `team?: uuid` (no email) | `createInvitation` |
| `member.joined` | member | `via: invitation\|group\|bootstrap\|import` (`import`: a placeholder member for an imported identity, trust `imported`; the `user@machine` string never in a payload, G-2) | `/auth/callback`, the devkit importer |
| `member.role_changed` | member | `org_role: admin\|auditor\|member` | `updateMember` |
| `member.profile_changed` | member | `changed: [display_name\|time_zone]` (field names; the values are personal data and stay out) | `updateMember`, `updateMe` |
| `member.deactivated` | member | `successor: uuid`, `handoff: uuid` | `deactivateMember` |
| `member.reactivated` | member | — | `reactivateMember` |
| `member.capacity_changed` | member | `capacity: int`, `by_lead: bool` (a lead of a team the person belongs to set it, R59.5) | `setMemberWork` |
| `member.capabilities_changed` | member | `capabilities: [str]` (sorted, D158) | `setMemberWork` |
| `member.away_added`, `member.away_removed` | member | `period: uuid`, `starts_on: date`, `ends_on: date` (the note is personal data: in `texts`, never in a payload) | `addAwayPeriod`, `removeAwayPeriod` |
| `agent.capacity_changed` | agent | `capacity: int` | `updateAgent` (its person only, F11) |
| `member.erased` | member | `pseudonym_no: int`, `texts_erased: int` | `system` (data request) |
| `member.merged` | member | `into: uuid` (placeholder merged) | `mergeMember` |
| `service_account.created`, `service_account.disabled` | service_account | — | `createServiceAccount`, `updateServiceAccount` |
| `agent.registered` | agent | `host_kind: str`, `label: str` | `system` (first session, R1.3) |
| `agent.relabeled` | agent | `label: str` | `updateAgent` |
| `device.registered` | device | `kind: local\|cloud\|connector`, `platform?: str`, `reused: bool` | `pollDeviceToken`, connector first call, `createConnectorToken`, runner exchange |
| `device.renamed` | device | — (name is personal data: not in the payload) | `updateDevice` |
| `device.revoked` | device | `reason: lost\|revoked`, `tokens_revoked: int`, `sessions_ended: int` | `revokeDevice` |
| `token.issued` | token | `kind: device\|session\|runner\|delegated\|service\|connector\|admin`, `scopes: [str]`, `expires_at: time`, `device?: uuid`, `session?: uuid` | device flow (`kind` device or admin), `startSession`, `createServiceAccountToken`, `createDelegatedToken`, `createConnectorToken`, `exchangeToken` |
| `token.rotated` | token | `successor: uuid`, `reason?: rotation\|idempotent_replay` (`null` reads as rotation) | `rotateToken`; a replay of a token-issuing call, which revokes the token issued under the key (D54) |
| `token.revoked` | token | `reason: str` | `revokeToken` |
| `token.compromise_reported` | token | `usable_from: time`, `usable_until: time`, `entries_marked: int` (the annotation of EC-13) | `revokeToken` with `compromised` |
| `person_confirmation.requested`, `person_confirmation.approved`, `person_confirmation.declined`, `person_confirmation.used` | person_confirmation | `operation: str` (the operationId), `device: uuid`, `by?: console\|cli` (on `declined`); the request's body digest stays in the confirmation's row and its summary in `texts`, never here | a device token's person-only write (`requested`), `approvePersonConfirmation`, `declinePersonConfirmation`, the confirmed write (`used`, in its transaction) (D169, ADR 0047) |
| `delegation.granted`, `delegation.revoked` | delegation | `service_account: uuid`, `scopes: [str]`, `projects: [uuid]`, `expires_at: time` | `createDelegation`, `revokeDelegation` |
| `runner_environment.mapped`, `runner_environment.changed` | runner_environment | `platform: str`, `issuer: str`, `enabled: bool` | `createRunnerEnvironment`, `updateRunnerEnvironment` |
| `policy.defaults_changed` | org | `policy_version: int`, `changed: [str]` | `putPolicyDefaults` |
| `import.started`, `import.completed` | import | `source_system: devkit`, `dry_run: bool`, `counts?: {kind: int}`; `import.started` also `identity_map_sha256: str`, the lowercase hex of `SHA-256("baton-identity-map-v1\n" \|\| JCS(identity_map))` over the map as received (RFC 8785), computed by the server, never taken from the client: the journaled approval of the map (C-MG-02, D125). It verifies only until erasure scrubs the map; a journal export carries it out of the organization, and for a map of one entry it can confirm a guessed `user@machine` | `createImport`, `completeImport` |
| `imported.audit_record` | import | `original_id: str`, `original_hash: str`, `original_prev: str`, `action: str`, `original_time: time`, `original_member: uuid` (the mapped member or the import placeholder; never the `user@machine` string, G-2) | `importBatch` |
| `operation.reported` | org | `kind: str` (worktree_removed, cleanup, adoption, import, settings_restored, …; `connector_sessions_revoked`, `connector_sessions_not_revoked` and `registered_client_deleted` from the connector cleanup, D154), `target?: str` (the OAuth client id for those three) | `reportOperation`; `system` for the connector cleanup (D154) |
| `data_request.created`, `data_request.approved`, `data_request.completed`, `data_request.refused` | data_request | `kind: export\|erasure`, `member: uuid` | `createDataRequest`, `approveDataRequest`, `system` |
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
| `item.transitioned` | item | `version: int`, `event: str` (a state machine event, or one of the system's: `lock_expired` (R24.3), `merged` (R24.7), `reconcile` (R24.6, lock missing), `delegate` (R24.5, the release returned it to ready)), `from: str`, `to: str`, `branch?: str`, `unchecked_criteria?: [int]`, `evidence?: [uuid]`, `lock_holder?: uuid` (the member whose lock expired; set with `lock_expired`), `via?: board` (a card move, R57.7), `wip?: {limit: int, count: int}` (the move went over the column's WIP limit, D140) | `transitionItem`, `delegateItem`, `applyReconcile`, `reportMerge`, `system` (lock expiry) |
| `item.assigned`, `item.delegated` | item | `version: int`, `to_member?: uuid`, `to_team?: uuid`, `to_agent?: uuid` (an agent's person in `to_member`), `from_member?: uuid`, `from_team?: uuid`, `from_agent?: uuid`, `via?: assign\|update\|delegate\|take\|team_take\|board\|distribution\|hand_back\|handoff` (`null` reads as update; `handoff`: an accepted handoff made the receiver responsible, ADR 0048), `distribution?: uuid`, `request?: uuid` (the accepted take request), `handoff?: uuid` (with `via: handoff`), `over_capacity?: {open: int, capacity: int}` (the reason in `texts`, R54.5) | `assignItem`, `updateItem`, `delegateItem`, `takeItem`, `takeInboxItem`, `moveItem`, `applyDistribution`, `answerRequest`, `acceptHandoff` and the handovers of `removeTeamMember`, `deactivateMember`, `updateProject`, `revokeProjectGrant` |
| `item.roles_changed` | item | `version: int`, `accountable?: {from?: uuid, to?: uuid}`, `consulted_added: [{kind, id}]`, `consulted_removed: [{kind, id}]`, `informed_added: [{kind, id}]`, `informed_removed: [{kind, id}]`, `distribution?: uuid` (the reason in `texts` when an accountable is replaced) | `assignItem`, `applyDistribution` |
| `item.reranked` | item | `after?: uuid`, `before?: uuid` (no version change and no reason, D150) | `moveItem` |
| `item.dependency_added`, `item.dependency_removed` | item | `blocker: uuid`, `blocked: uuid` | `addDependency`, `removeDependency` |
| `item.parent_set` | item | `parent?: uuid`, `depth: int` | `updateItem` |
| `item.linked_initiative` | item | `initiative: uuid` | `updateItem` |
| `item.reconciled` | item | `fix: lock_missing\|branch_merged`, `merge_commit?: str` | `applyReconcile` |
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
| `run.ended` | run | `outcome: done`, `forced: bool`, `active_minutes_x10: int`, `estimate_minutes?: int` | `endRun` |
| `run.carried` | run | `to_session: uuid\|null`, `via: session\|handoff` (`null` only with `handoff`: the accept gave no session, as when every claim parked; the receiver's next session carries the run with `carryRun`, `via: session`) | `carryRun`, `acceptHandoff`, `deactivateMember`, `removeTeamMember` (the removal handover) |
| `run.note_posted` | run | — (text in `texts`) | `postRunNote` |
| `step.added` | step | `run: uuid`, `number: int`, `kind_of_work?: str`, `estimate_minutes?: int`, `depends_on: [int]` | `addSteps` |
| `step.changed` | step | `changed: [str]`, `assignee?: uuid` | `updateStep` |
| `step.assigned` | step | `to_member?: uuid`, `to_team?: uuid`, `to_agent?: uuid`, `to_lane?: uuid`, `from_member?: uuid`, `from_team?: uuid`, `from_agent?: uuid`, `from_lane?: uuid`, `via: assign\|update\|take\|team_take\|distribution\|hand_back\|crew\|handoff` (`handoff`: an accepted handoff, or a handover's reassignment of a step held in another person's run, D190), `distribution?: uuid`, `request?: uuid`, `handoff?: uuid` (with `via: handoff`), `over_capacity?: {open: int, capacity: int}` (the reason in `texts`) | `assignStep`, `updateStep`, `takeStep`, `takeInboxItem`, `applyDistribution`, `answerRequest`, `acceptHandoff` and the handovers of `removeTeamMember`, `deactivateMember`, `updateProject`, `revokeProjectGrant` |
| `step.roles_changed` | step | `accountable?: {from?: uuid, to: uuid}`, `consulted_added: [{kind, id}]`, `consulted_removed: [{kind, id}]`, `informed_added: [{kind, id}]`, `informed_removed: [{kind, id}]`, `distribution?: uuid` | `assignStep`, `applyDistribution` |
| `step.transitioned` | step | `from: str`, `to: str`, `glyph?: ✓\|⚠\|✗`, `outcome?: str`, `transition_to?: str` (the step key it led to, or `end`), `results: [uuid]`, `flagged_for_recheck: [uuid]`, `after` | `transitionStep`, `system` |
| `step.checkpointed` | step or activity | `cause: note\|result\|claim\|resume_note\|session_ended`, `results: [uuid]`, `claims: [uuid]` (the note in `texts`) | `postCheckpoint`, `postActivityCheckpoint`, `system` |
| `step.unverified` | step | `session: uuid` (the session that ended), `checkpoint: uuid`, `after` | `system` (session end, ADR 0037) |
| `step.resumed` | step | `session: uuid`, `checkpoint: uuid`, `after` | `resumeStep` |
| `step.reassigned` | step | `from_member?: uuid`, `from_agent?: uuid`, `to_member?: uuid`, `to_agent?: uuid`, `to_team?: uuid`, `checkpoint?: uuid`, `after` (the reason in `texts`) | `reassignStep` |
| `decision.opened` | decision | `run?: uuid`, `options: int`, `recommended: A-D`, `mode: str`, `addressee?: uuid` | `createDecision` |
| `decision.taken` | decision | `chosen: A-D`, `automatic: bool`, `by?: uuid` | `createDecision` (auto), `decide` |
| `decision.changed` | decision | `from: A-D`, `to: A-D` | `decide` |
| `decision.withdrawn` | decision | — | `withdrawDecision` |
| `message.sent`, `message.acknowledged` | message | `run: uuid`, `kind: question\|answer\|notice`, `to_lane?: uuid`, `to_member?: uuid` | `sendRunMessage`, `ackRunMessage` |

### Coordination

| Type | Subject | Payload | Emitted by |
| --- | --- | --- | --- |
| `claim.granted` | claim | `resource_key: str` (first pattern's key, [claims.md](../docs/architecture/claims.md#resource-kinds-and-the-key-grammar)), `kind: str`, `patterns: [pattern]`, `branch_scope: str`, `mode: str`, `fencing_token: int`, `lease_class: session\|member\|connector`, `enforcement: enforced\|advisory`, `part?: {scheme, value}`, `dataset?: {namespace, name, partition}`, `hold_until?: time`, `lease_end?: time`, `via: request\|queue\|handoff\|return\|advise_intent\|adoption` (`adoption`: a session took a parked claim, [claims.md](../docs/architecture/claims.md#p16-adopt-parked-claims-d65)), `auto: bool`, `listed: [uuid]` (compatible others shown) | `createClaim`, hook `edit.intent`, `system` (P8), handoff acceptance |
| `claim.parked` | claim | `resource_key: str`, `kind: str`, `patterns: [pattern]`, `branch_scope: str`, `mode: str`, `fencing_token: int`, `for_member: uuid` (the receiver), `handoff: uuid`, `lease_end: time` (the lapse) | `acceptHandoff` when the receiver has no eligible session (claims.md P10, D65) |
| `claim.queued` | claim | `position: int`, `blocked_by: [uuid]`, `wait_until: time` | `createClaim` |
| `claim.conflict_observed` | claim | `path: path` (a watched save), `device: uuid`, `signal: str`, `observer_member: uuid` | `postWatchEvents` (ADR 0039) |
| `claim.denied` | claim | `reason: conflict\|queue_full\|policy`, `conflicts: [uuid]` | `createClaim`, hook `edit.intent` |
| `claim.renewed` | claim | `lease_end: time`, `via: request\|lock_work\|connector_call` (explicit renewals, lock renewals, and connector claims renewed by a call at half-life, ADR 0040), `lock_cause?: activity\|step\|claim\|branch\|action\|watch` (with `lock_work`: what renewed a work item lock, D149 as changed), `after` | `renewClaim`, `renewItemLock`, `system`, any call of a connector session |
| `claim.upgraded` | claim | `from: shared`, `to: exclusive`, `fencing_token: int` | `createClaim` |
| `claim.extended` | claim | `added_pattern: pattern`, `from: path` | hook `edit.done` with moves |
| `claim.released` | claim | `reason: released\|session_end\|item_closed\|returned` | `releaseClaim`, `system` |
| `claim.withdrawn` | claim | — | `withdrawClaim` |
| `claim.expired` | claim | `reason: lease\|max_hold\|handoff_window\|wait_time\|session_stale` (`handoff_window` also ends a parked claim that lapsed unadopted) | `system` |
| `claim.transferred` | claim | `to_claim: uuid`, `handoff: uuid`, `reason?: accepted\|adopted\|member_removed` (`null` reads as accepted) | `acceptHandoff`, `deactivateMember`, session start and return from stale (adoption, P16) |
| `claim.broken` | claim | `by: uuid`, `holder_was_active: bool` (reason in `texts`) | `breakClaim` |
| `claim.token_rejected` | claim | `presented_token: int`, `current_state: str`, `operation: str` | any claim-scoped call (R4.8) |
| `claim.met` | claim | `by_session: uuid`, `path?: path`, `option?: wait\|request_handoff\|pick_other_work` (contention; next release notifies, R6.5) | checks |

### Ledger

| Type | Subject | Payload | Emitted by |
| --- | --- | --- | --- |
| `result.recorded` | result | `kind: str`, `kind_ref: str`, `natural_key: str`, `source: observed\|reported`, `activity?: uuid`, `step?: uuid`, `item?: uuid`, `details: {…}` (the `ResultDetails` of [openapi.yaml](openapi.yaml), no contents; a commit's `author` is a member id or `null`, never an email or its hash, G-3) | `recordResult`, hook `commit.done`, `push.intent` |
| `result.superseded` | result | `by: uuid`, `reason: rewritten\|newer` | `recordResult` |
| `check.recorded` | check | `result: uuid`, `kind: str`, `kind_ref: str`, `command: str` (safe words, or the kind key), `outcome: passed\|partial\|failed`, `output_sha256?: str`, `independent: bool`, `citations?: [{citation: uuid, outcome: unchanged\|changed\|gone\|unreachable, observed_sha256?: str}]` (fact checks; the observed passage is never stored) | `recordCheck`, `baton_citation_check` |
| `finding.recorded` | result | `confidence?: str`, `topic?: str`, `citations: [{citation: uuid, ordinal: int, target_key: str, quote_sha256: str, retrieved_at: time (client), archive_url?: str}]` (statement and quotes in `texts`, D89; the hash only here) | `recordFinding`, `baton_finding_record` |
| `result.verification_changed` | result | `from: str`, `to: str`, `check?: uuid` | `recordCheck` |
| `approval.recorded` | approval | `target_kind: str`, `target: uuid`, `verdict: approved\|rejected`, `covers_version?: int`, `evidence: [uuid]`, `evidence_kind?: check\|result` (`null` reads as `check`; `result` for a step that requires no check, approved against the results it produced, D124), `self_approved_single_member: bool` | `approveResult`, `rejectResult`, `approveStep`, `approvePlan` |
| `trace.linked` | the edge's from-node | `relation: str`, `to_type: str`, `to_id: str` (only for explicit links; implicit edges ride on the fact's own entry) | `createTraceLink` |
| `accounting.interval_closed` | session | not journaled: intervals are derived state (listed here so nobody adds it) | — |

### Handoffs and inbox

| Type | Subject | Payload | Emitted by |
| --- | --- | --- | --- |
| `handoff.proposed` | handoff | `receiver_kind: str`, `receiver: uuid`, `claims: [uuid]`, `items: [uuid]`, `runs: [uuid]`, `expires_at: time` (context in `texts`) | `createHandoff` |
| `handoff.acknowledged` | handoff | `by: uuid` | `acknowledgeHandoff`, briefing shown |
| `handoff.accepted` | handoff | `by: uuid`, `session?: uuid` (the session that got the session-bound claims; `null` when every claim parked, set with `parked_claims` when a split accept parked the git path claims), `new_claims: [uuid]`, `parked_claims?: [uuid]`, `parked_until?: time` | `acceptHandoff` |
| `handoff.claims_adopted` | handoff | `session: uuid`, `claims: [uuid]` (the parked claims), `new_claims: [uuid]` | session start and return from stale (P16) |
| `handoff.declined`, `handoff.withdrawn`, `handoff.expired` | handoff | `returned_claims: [uuid]`, `released_claims: [uuid]` | `declineHandoff`, `withdrawHandoff`, `system` |
| `request.sent` | request | `kind: question\|review\|approval\|handoff\|take`, `unit?: str` (a take: `item:<id>` or `step:<stp_ id>`), `for?: person\|agent`, `decider_basis?: accountable\|plan_owner\|maintainer`, `to_kind: member\|team\|agent`, `to: uuid`, `subject_ref?: str`, `due_at: time` | `createRequest`, `baton_ask`, `system` (step approval requests, D115) |
| `request.answered`, `request.declined`, `request.withdrawn`, `request.expired` | request | `by?: uuid`, `accepted?: bool` (a take request), `reason?: step_approved\|step_left_running\|approver_ineligible\|taken_by_other\|unit_closed\|project_archived\|plan_superseded\|requester_ineligible` (the last five: `system` withdraws a take request, R56.5, R56.8) (set only when `system` withdraws a step approval request: the step has its approvals or left running, or the approver no longer holds the role; step approval requests never expire while the step runs, D123) | `answerRequest`, `declineRequest`, `withdrawRequest`, `system` |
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
| `lesson.recalled` | lesson | `session: uuid`, `anchor_kind: file\|command\|error\|activity\|stack`, `anchor: str` (the matched file pattern, command word or the index of the error anchor), `surface: briefing\|hook\|mcp` (OQ-25 answer) | briefing, hook answers, `recallLessons` |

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
  `claim.parked` and `handoff.claims_adopted` go to the project's readers, with the `handoff` member removed for a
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
