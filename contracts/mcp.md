# MCP: tools, resources, prompts

The contract of baton's MCP server at `/mcp`. The machine-readable list, with every input and output JSON Schema and
annotation, is [mcp-tools.json](mcp-tools.json); this document gives the rules around it. Decisions:
[ADR 0010](../docs/adr/0010-mcp-server-sessions-and-mcp-app.md) (server, sessions, board),
[ADR 0009](../docs/adr/0009-identity-tokens-and-authentication.md) (identity). Authorization:
[mcp-auth.md](mcp-auth.md). The board: [mcp-app.md](mcp-app.md). Implementer: AI engineer (Rama-Kandra).

## Transport and protocol

- Streamable HTTP at `/mcp` through pyfly's `McpTransport.from_server` over a `pyfly.mcp.McpServer` registry: JSON
  responses only, no server push, no `subscriptions/listen`, no `resources/subscribe`.
- Both protocol versions side by side (R11.6): **2025-11-25** clients with the `initialize` handshake and a protocol
  session in the shared SQL session store (`pyfly_mcp_sessions`), and **2026-07-28** clients with per-request
  metadata and `server/discover`. The same tools and answers on both; conformance tests for both in CI.
- Explicit allowed hosts and origins from configuration; request bodies up to 64 KiB; the public origin of the
  deployment is the canonical resource URI (`https://<baton>/mcp`).
- List results carry `ttlMs` (tools and prompts 3,600,000; resources 30,000) and `cacheScope` `private` (MCP
  2026-07-28 defines `public` and `private`; every baton list depends on the member's scopes and surfaces, so no
  shared cache may keep it).
- Trace context in `_meta` (`traceparent`) is honored for the server's own spans.

## Sessions

The baton session is an explicit handle (R11.7): `session` (a `ses_…` id) is an argument of every tool that acts in
a session.

| How the handle is obtained | Surface |
| --- | --- |
| The session-start hook's briefing ("baton session: ses_…") | Claude Code and Codex with the plugin |
| `baton_session` (R38.5) | claude.ai, Claude Desktop chat and Cowork, ChatGPT, API and SDK clients, hosts whose hooks are inactive |

A `session` argument resolves only to a session of the caller's principal: the session token's own session, a
session of the device token's device, or a session of the member's connector device for this client; any other id,
including a colleague's real session id, answers exactly like an unknown id (problem `not-found`, "No such session.") (C-AI-02, TM-12).

When `session` is omitted: a session token's own session is used; otherwise the only live session of the caller's
device in the given project (and, for a git session, branch); otherwise the tool answers with `isError: true`, problem type
`session-required` and the text "Start a baton session first: call baton_session." `Mcp-Session-Id` (2025-11-25)
never stands for a baton session.

Liveness: sessions from connectors and SDKs use call liveness (R38.7, D28): each tool call renews their leases;
they go stale only after the lease time without a call; their queued requests stay while stale, and a grant that
arrives goes to the member's inbox and to the next tool answer's `notices`.

## Tools

`baton_` prefix on every tool (hosts that merge several servers' tools cannot confuse them). The requirement names
map one to one: R11.1's `status`, `check`, `claim`, `renew`, `release`, `handoff`, `request_handoff`, `tasks`,
`activities`, `results`, `trace`, `who`, `ask`, `inbox` and R38.5's `session`.

| Tool | Read-only | Destructive | REST operation | Notes |
| --- | --- | --- | --- | --- |
| `baton_session` | no | no | `startSession` | Opens or resumes; `place` says where it works (a source and a part), `repo` only for a coding session; returns the handle, the briefing, the lost claims |
| `baton_briefing` | yes | no | `getBriefing` | The briefing as a tool (surfaces research correction) |
| `baton_status` | yes | no | composed | Linked to `ui://baton/board` (R38.9); hosts without MCP Apps get the text form (R38.12) |
| `baton_board` | yes | no | composed | App-only (`_meta.ui.visibility: ["app"]`): the board's data, every 10 s while visible |
| `baton_check` | yes | no | `checkPaths` (no auto claim) | Call before editing in hook-less hosts (R11.5) |
| `baton_claim` | no | no | `createClaim` | Idempotent by key; a repeated request renews the claim (UC-4) |
| `baton_renew` | no | no | `renewClaim` | Needs the fencing token |
| `baton_release` | no | yes | `releaseClaim` | Needs the fencing token; the next waiter gets the claim (C-AI-04) |
| `baton_who` | yes | no | `reportWho`, `checkPaths` | — |
| `baton_handoff` | no | yes | `createHandoff` | `accept_now` for one's own next session (R35.10); claims move to someone else (C-AI-04) |
| `baton_handoff_respond` | no | yes | `acknowledgeHandoff`, `acceptHandoff`, `declineHandoff`, `withdrawHandoff` | Board action (R38.11); accepting moves claims and tokens (C-AI-04) to `claims_session`, else the latest coding session, else reserves them for the next one (D63, D65, D66) |
| `baton_request_handoff` | no | no | `createRequest` (kind handoff) | Board action (R38.11) |
| `baton_tasks` | yes | no | `listItems` | Default: the caller's Now items |
| `baton_task_add` | no | no | `createItem` | — |
| `baton_task_start` | no | no | `transitionItem` (start) | Takes the lock; linked to the session's branch only when the work is code |
| `baton_task_update` | no | no | `transitionItem`, `updateItem` | Reasons for changes of scope (R23.3) |
| `baton_activity_start`, `baton_activity_record`, `baton_activity_end` | no | no | `startActivity`, `recordResult`, `transitionActivity` | — |
| `baton_result_record`, `baton_result_check` | no | no | `recordResult`, `recordCheck` | Never contents (R9.7) |
| `baton_trace` | yes | no | `walkTrace` | — |
| `baton_ask` | no | no | `createRequest`, `createDecision` | — |
| `baton_answer` | no | no | `answerRequest`, `declineRequest`, `decide` | A guided decision or approval only by its person (R37.7); a run step's approval request (`step:<stp_ id>`) answers `confirmation-required`: it goes through `baton_step_approve` (ADR 0043) |
| `baton_step_approve` | no | yes | `answerRequest` (a step approval request) | Approves or rejects a run step against `evidence` (checks, or the step's results when it requires no check, D124); destructive so the host confirms it, since an injected chat agent could call it by itself; counts as the approver's own answer only from their chat or Cowork session, a coding session answers `session-not-eligible` (D115, D122, ADR 0043) |
| `baton_inbox` | yes | no | `listInbox` | — |
| `baton_plans`, `baton_plan_get` | yes | no | `listPlans`, `getPlan` | `baton_plan_get` returns plan bodies, which are content: through connectors only while that surface is on (D44) |
| `baton_plan_new` | no | no | `createPlan` | Saves a new draft (version 1) owned by the caller, or by the agent's person (R26.8); it names no other owner, so it needs no person; a viewer's call answers `forbidden`; like every tool it answers `surface-disabled` while the connector's surface family is off (D31, D44, D241). Revising stays in the console and the CLI |
| `baton_lessons_recall` | yes | no | `recallLessons` | Records the recall fact (OQ-25); changes no work state; another member's lesson only when shared (D47) |
| `baton_lesson_record` | no | no | `createLesson`, `recurLesson` | — |
| `baton_status_post` | no | no | `postStatusBlock` | — |
| `baton_session_end` | no | yes | `endSession` | Releases the session's claims |
| `baton_delivery_policy` | yes | no | `getDeliveryPolicy` | AC-136 |
| `baton_search` | yes | no | `search` | Returns matching text (titles, notes, plans, comments): through connectors only while that surface is on (D44) |
| `baton_finding_record` | no | no | `recordFinding` | A statement with at least one citation; the quote (at most 500 characters) is stored as erasable text and hashed by baton; baton never fetches the source (D87, D89, ADR 0032) |
| `baton_citation_check` | no | no | `recordCheck` (kind `fact_check`) | The caller re-read each cited source: `unchanged`, `changed`, `gone`, `unreachable`; counts only when the caller did not record the finding |
| `baton_playbook_start` | no | no | `startPlaybookRun` | Pins one playbook version; routes steps by capability (R45.2, R46.3) |
| `baton_playbooks` | yes | no | `listPlaybooks` | — |
| `baton_run` | yes | no | `getRun` | Steps with what each still needs, evidence, approvals and last checkpoint |
| `baton_step` | no | no | `transitionStep`, `postCheckpoint`, `resumeStep` | Start (entry criteria), close with an outcome (exit criteria), checkpoint, resume (R49.3, R49.4, R52.7, R52.8) |
| `baton_schema` | yes | no | `listSchemas`, `getSchemaVersion` | Templates, playbooks and kinds from the registry (R48.3) |
| `baton_corpus_add` | no | no | `addCorpusEntry` | A URI or a recorded document version with its title and retrieval time; baton fetches nothing (R42.4, D113) |
| `baton_agent_set` | no | no | `updateAgent` | The calling agent's own capabilities and surfaces only (R46.1, D113) |
| `baton_plan_work` | yes | no | `getPlanWork` | A plan's Who does what: every item and step with its roles, the person first on every agent, and the totals (R26.10) |
| `baton_assignments` | yes | no | `listAssignments` | What the caller, or their person and that person's agents, hold a role on (R57.1) |
| `baton_take` | no | no | `takeItem`, `takeStep` | Takes free work at once or opens a take request for itself or its person; another person's work needs the person (R56, R46.7) |
| `baton_take_answer` | no | yes | `answerRequest`, `declineRequest` (a take request) | Accepts or declines a take request; counts as the person's only from their own chat or Cowork session, which the host confirms (H6, ADR 0044) |
| `baton_assign` | no | yes | `assignItem`, `assignStep` | Changes a responsible, an accountable, the consulted or the informed; another person's work only from that person's own chat or Cowork session, confirmed (R46.7, ADR 0044) |
| `baton_distribute` | yes | no | `previewDistribution` | A distribution preview with its basis; changes nothing (R55.2) |
| `baton_distribute_apply` | no | yes | `applyDistribution` | Applies a preview as previewed; 412 with a fresh preview when an input changed; the person's own chat or Cowork session, confirmed (R55.4, H6) |
| `baton_work_board` | yes | no | `getBoard`, `listBoardCards` | The work board as text and JSON within the budget; `baton_board` stays the live board (R57.11) |
| `baton_board_move` | no | no | `moveItem` | A card's state, responsible or place; cards of the agent's own, its person's, their agents', their team's or nobody's work only (R57.7, R46.7) |
| `baton_task_renew` | no | no | `renewItemLock` | Renews the caller's lock of an item, as any action on it does (R24.2) |
| `baton_team_view` | yes | no | `reportTeam` | A team's people with their agents, availability, capacity and load, in name order (R31.6) |
| `baton_project_overview` | yes | no | `reportProjectOverview` | The overview a lead reads (R31.7) |
| `search` | yes | no | `search`, `listFindings` | OpenAI's search shape (exact name, `query` in, `results` of `id`, `title`, `url` out) for ChatGPT deep research and Claude Research; the records the caller may read, under the same surface switches |
| `fetch` | yes | no | `getFinding`, `getResult`, `getItem`, `getPlan`, `getDecision` | OpenAI's fetch shape; person-written text framed |

Every read-only tool takes `as_of` (a journal position or an RFC 3339 time, R51), except `baton_check`,
`baton_lessons_recall`, `search` and `fetch`, which serve the work now and say so in `x-baton.as_of`. Every answer's
`_meta` carries `io.firefly.baton/journal_position` (and `io.firefly.baton/as_of` when the call named one), so the
structured content stays equal to the REST body (R11.3) while the position travels as the REST header does. Each
tool's text budget is in `x-baton.budget.text_chars` (ADR 0038). The server inlines the `$defs` a schema reaches;
in output schemas it leaves out their `description` and `examples` (about a third of `tools/list`), in input schemas
it keeps them, since models read those. `ResourceRef` takes the kinds `doc_part` and
`dataset`, so a chat agent claims a section, a slide, a sheet range or a dataset partition with `baton_claim`
(R46.3); their answers say `enforcement: advisory`. 58 tools in all; the descriptions stay short so models pick well
(research note, recommendation 8).

Every tool also has a `title` and `openWorldHint: false` (R11.8). Claude asks for confirmation on destructive tools;
ChatGPT asks on every non-read-only tool by default. A tool is destructive when it gives up or moves what someone
holds, or gives a person's approval: releasing a claim, handing work off, answering a handoff, ending a session,
approving or rejecting a run step, and changing who does another person's work: applying a distribution, answering a
take request, assigning (C-AI-04, TM-23, ADR 0043, ADR 0044). An agent's call that changes another person's work
through any other tool answers 403 `person-required` with `how` the person does it (R46.7). Every
`outputSchema` has `type: "object"` at its top, as MCP requires, also where the content is one of two records
(`baton_ask`, `baton_answer`: `anyOf` of `Request` and `Decision` under `type: "object"`).

### Answers

- `structuredContent` conforms to the tool's `outputSchema` and has the same content as the REST answer of its
  operation (R11.3); a contract test compares them for every tool.
- One `text` content part: a short answer for the model, at most 6,000 characters (about 1,500 tokens), the
  conflict part at most 600 characters (R6.2), the briefing at most 2,000 (R29.4). The text part is built from fixed
  templates; every free text written by a person or agent goes through `frame()`, and every name, title, label,
  branch, path, key or option label through `sanitize_inline()`, exactly as
  [Text that reaches agents](../docs/architecture/overview.md#text-that-reaches-agents) defines them (R6.3, OQ-6,
  C-AI-03). The renderer never concatenates person-written text itself. The structured content carries texts as
  `AuthoredText` (`text`, `author`, `framed`), where `framed` is the output of `frame()`.
- `notices` for the session (grants from the queue, breaks, lease warnings, handoffs, requests) are added to the text
  part's first line and to `structuredContent.notices` when the tool's schema has it; each notice is delivered once.
- Errors that are about the call's content (a conflict, a stale token, a forbidden action) are tool results with
  `isError: true` and a `problem` object in `structuredContent` (the REST problem details), never protocol errors;
  protocol errors are reserved for malformed requests.
- Idempotency: mutating tools take `idempotency_key` (and the server derives one from the MCP request id when it is
  absent and the transport retries).
- Optimistic concurrency: tools that change versioned records take `base_version` instead of `If-Match`.
- Surface switches (D31): a call through a surface family that is off answers 403 `surface-disabled` naming the
  surface and the organization, as a tool error with the problem.
- Content: tool results never hold file contents, diffs, prompts or transcripts (R9.7, R38.13). They do hold
  people's display names and project text (reasons, status blocks, handoff context, note digests, lessons, and,
  from `baton_plan_get` and `baton_search`, plan bodies and comments), and the host sends all of it to its vendor
  under the member's own account terms (R40). What each surface receives is the table in
  [What vendors receive](../docs/architecture/overview.md#what-vendors-receive); the processing notice repeats it
  (D44).

## Tool profiles

`tools/list` gives each host the tools its people need on every turn; `tools/call` runs every served tool for any
host, with the same scopes and checks, so a profile only shortens the list (D173).

- **Chat hosts** get the core set: claude.ai and Claude Desktop through the Claude connector, and ChatGPT through
  its app. A host is a chat host when its client introduces itself as one (`clientInfo.name`: claude.ai, Claude,
  ChatGPT, OpenAI), or when the credential is an OAuth grant to a chat connector, whatever the client calls itself.
- **The core set** is the jobs a person does in chat: status and who (`baton_session`, `baton_status`,
  `baton_who`), the boards (`baton_board`, `baton_work_board`), the inbox and its answers (`baton_inbox`,
  `baton_answer`, `baton_step_approve`), handoffs (`baton_handoff`, `baton_handoff_respond`,
  `baton_request_handoff`), claim and release (`baton_claim`, `baton_release`), take and answer (`baton_take`,
  `baton_take_answer`), a new plan (`baton_plan_new`, so a person who works only in chat can save the plan an empty
  Plans page asks for, D241), findings and citations (`baton_finding_record`, `baton_citation_check`), and search
  (`baton_search`, `search`, `fetch`): 21 of the 58 tools, in this contract's order.
- **Agent hosts** (Claude Code, Codex, IDEs, SDKs, and any client baton does not know) get every tool.
- **Every tool on a chat host:** a connector at `/mcp/all` (`https://baton.example/mcp/all`) lists every tool
  (D209); its protected resource metadata is in [mcp-auth.md](mcp-auth.md). The console's connector panel can offer
  that URL.

What each profile costs the model (names, descriptions and input schemas as listed): the core set about 34,500
characters, every tool about 99,800 (35%), about 8,500 to 11,500 tokens instead of 25,000 to 33,000 on every turn of
a chat. Output schemas are not counted: hosts use them to validate.

## Resources

| URI | MIME | Content | Cache |
| --- | --- | --- | --- |
| `baton://sessions/{session}/briefing` | `text/markdown` | The briefing's text form (R11.2, R29.4) | `ttlMs: 30000`, `cacheScope: private` |
| `baton://projects/{project}/note` | `text/markdown` | The handoff note (sections and generated part) | `ttlMs: 60000`, `cacheScope: private` |
| `baton://projects/{project}/policy` | `application/json` | The effective `PolicyDocument` | `ttlMs: 300000`, `cacheScope: private` |
| `ui://baton/board` | `text/html;profile=mcp-app` | The MCP App ([mcp-app.md](mcp-app.md)) | `ttlMs: 3600000` |

`{project}` accepts a `prj_` id or a project key (URL-encoded). Resources are filtered by the caller's rights; a
resource the caller may not see answers the MCP resource-not-found error.

## Prompts

| Prompt | Arguments | What it produces |
| --- | --- | --- |
| `baton_start_work` | `project?` | Instructions to call `baton_session`, read the briefing, and check before editing |
| `baton_handoff_draft` | `session`, `receiver?` | A draft of the five handoff context sections from the session's records, for the member to edit before `baton_handoff` |
| `baton_resolve_conflict` | `claim` | The conflict answer and the three options with the tool call for each |

Prompts never include other people's text unframed, and never a name or title outside `sanitize_inline()`.

## Briefing for hosts without hooks

A session started through `baton_session`, or whose hooks are inactive, gets these lines in its briefing (R11.5,
R12.5): "Changes are not checked automatically in this host: before you change shared work (a document, a sheet, a
dataset or a file), claim the parts you will change with baton_claim; for files and folders, call baton_check
first." and, for cloud sessions without a runner identity (D30), "This cloud session has no runner
identity: baton warns but cannot stop edits; the git hooks check commits."

## Compatibility tests

- MCP conformance suites for 2025-11-25 and 2026-07-28 against the running server.
- One test per tool: input examples validate against `inputSchema`; the answer validates against `outputSchema`;
  the structured content equals the REST answer of the mapped operation; the text part stays under its limits and
  frames every authored text.
- Annotations: a test fails when a tool lacks a title, `readOnlyHint` or `destructiveHint` (R11.8).
- 401 without a token carries `WWW-Authenticate` with `resource_metadata` and `scope` (AC-54, [mcp-auth.md](mcp-auth.md)).

## Changelog

### 2026-12-22: plans from chat, a claim's source, the inbox's order

- **Added:** `baton_plan_new` over `createPlan`, in the chat core set (21 of 58 tools), so a person who works only
  in chat can save a plan (D241).
- **Added:** `$defs` follow openapi.yaml: `Claim.source` (`id`, `kind`, `name`, as `BoardCard.source`), so a text
  part can name a lapsing claim's source; `InboxItem.waiting_since` and `ends_at`, and `baton_inbox` answers in
  `listInbox`'s new order (D196); `ItemDescription` takes the section names of the item's template, such as
  `sources_to_use`.

### 2026-12-22: tool profiles and the full set

- Chat hosts list a core set of 20 tools; agent hosts list every tool; `/mcp/all` lists every tool for a chat host
  (D173, D209).

### 2026-12-22: board fields, step numbers, viewers

- **Fixed:** the `$defs` `Board`, `BoardColumn` and `BoardCard` lacked `limits_version`, `lane_limit` and `source`,
  which the REST answers carry, so `baton_work_board` and `baton_board_move` could not send them; added as
  openapi.yaml defines them. `WorkUnit` gains `number` (a step's number in its run).
- **Changed:** a viewer's tools read only: every write tool answers `forbidden` for a member who views the project,
  as its REST operation's `x-baton-authorization.viewer` says
  ([ADR 0048](../docs/adr/0048-viewers-and-revoking-a-grant.md)).

### 2026-12-21: places, person confirmations

- **Added:** `baton_session.place`, a source and a part of it, for every session; `repo` is for coding sessions
  only, and `baton_task_start.branch` and `baton_who.branch` say they are git only
  ([ADR 0047](../docs/adr/0047-places-person-confirmations-and-chain-breaks.md)).
- **Changed:** a device token used at `/mcp` never counts as the person for a write a token an agent holds could
  not make: such a tool answers `person-required` (ADR 0047, D169); the person confirmation is the CLI's path.

### 2026-12-21: plans decide who does what, the work board, teams

- **Added:** `baton_plan_work`, `baton_assignments`, `baton_take`, `baton_take_answer`, `baton_assign`,
  `baton_distribute`, `baton_distribute_apply`, `baton_work_board`, `baton_board_move`, `baton_task_renew`,
  `baton_team_view` and `baton_project_overview`; the three that change another person's work are destructive and
  count only from that person's own chat or Cowork session (H6,
  [ADR 0044](../docs/adr/0044-plans-decide-who-does-what.md), [ADR 0045](../docs/adr/0045-work-board-projects-and-teams.md)).
- **Changed:** `$defs` follow `AgentRef.member`, `SessionRef.surface`, `Attribution.surface`, the RACI roles of
  `WorkItem` and `Step`, `Session.place`, `Request.take` and the new kinds of `InboxItem` and `Notice`.

### 2026-12-21: step approvals the host confirms

- **Added:** `baton_step_approve`, destructive, the one MCP path that approves or rejects a run step; `baton_answer`
  answers a step approval request with `confirmation-required` (the Security engineer's review, D122,
  [ADR 0043](../docs/adr/0043-approvals-from-a-chat-maintainer-writes-and-view-marks.md)).
- **Changed:** approval `evidence` takes result ids for a step that requires no check (D124); `baton_answer.text`
  is optional when approving; `$defs` follow `Request.from`, `Approval.evidence` and `Step.marks`.

### 2026-12-21: contract gaps from the builders

- **Added:** `baton_corpus_add` and `baton_agent_set` (D113); `evidence` on `baton_answer`, which approves a run step's
  approval request (D115); [ADR 0042](../docs/adr/0042-role-scoped-writes-self-service-and-version-usage.md).
- **Fixed:** `baton_result_record`'s description names every result kind its `kind` accepts, not only the code kinds.
- **Changed:** `cacheScope` is `private` everywhere (MCP 2026-07-28 has `public` and `private` only, mcp 2.3.0); an
  unknown or foreign session handle answers `not-found`; inlined output schemas leave out the `description` and
  `examples` of the definitions they carry.

### 2026-12-21: multipurpose tools, past moments

- **Added:** `baton_finding_record`, `baton_citation_check`, `baton_playbook_start`, `baton_playbooks`, `baton_run`,
  `baton_step`, `baton_schema`, and OpenAI's `search` and `fetch`; `as_of` on the read tools; the journal position in
  `_meta`; text budgets per tool; `ResourceRef` kinds `doc_part` and `dataset`; scopes in mcp-auth.md.

### 2026-12-21: where accepted claims go

- **Added:** `baton_handoff_respond.claims_session`, the session that receives the claims of an accepted handoff
  (D63, D66); without it they go to the latest coding session in the project or park for the next one (D65,
  [ADR 0029](../docs/adr/0029-parked-claims-after-an-accepted-handoff.md)). `$defs` follow the OpenAPI changes to
  `Claim`, `Handoff`, `Briefing`, `Lesson`, `SearchHit`, `TraceNode` and `WorkItem`.

### 2026-12-21: threat model review

- **Changed:** `baton_release`, `baton_handoff` and `baton_handoff_respond` are destructive (C-AI-04, TM-23).
- **Fixed:** every output schema has `type: "object"` at its top; `baton_ask` and `baton_answer` were a bare
  `anyOf` (Release engineer).
- **Added:** session handles resolve only within the caller's principal (C-AI-02).
- **Changed:** text parts follow the overview's `frame()` and `sanitize_inline()` rules; the content rule now says
  what tool results do carry to vendors (D44); recalled lessons of others only when shared (D47).
