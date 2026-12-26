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
| The session of the header helper's token: `baton mcp-headers` starts the host's own session (host_kind `claude-code` or `codex`) when the hooks gave it no session token (D728) | Claude Code and Codex whose hooks are inactive or gave no session token |

A session token at `/mcp` is always an agent's own session. The person's direct session (her console sign-in or her
CLI in a terminal, ADR 0017 decision 4) never acts at `/mcp`: its token answers HTTP 403 `forbidden` there
([mcp-auth.md](mcp-auth.md#challenges)), so every MCP call is journaled with the agent that made it (R46.9).

A `session` argument resolves only to a live session the caller acts in (D613):

| Caller | The sessions it acts in |
| --- | --- |
| A session token | Its own session |
| A device token, a connector's included | A session of its device, at `/mcp` never the person's direct session: a connector's sessions run on its connector device |
| A delegated token (no session, no device) | A deviceless session its own service account started with `baton_session`, which issues no session token |

Any other id answers exactly like an unknown id (problem `not-found`, "No such session."): a colleague's real
session id, and also a session of the caller's own member on another device, such as her laptop's coding session
(C-AI-02, TM-12, D613). The direct session (host_kind `direct`) is the person's own, so at `/mcp` a device token
never acts in it (D731): a tool call that names it answers with `isError: true`, problem `forbidden` (403) and the
detail of the direct session's token at `/mcp` (**A direct session is the person's own, not an agent's: update the
baton CLI and restart the agent, so it starts its own session.**, [mcp-auth.md](mcp-auth.md#challenges)), not
`not-found`, since the device already knows that session; nothing changes and nothing is journaled. Over REST a
device token still acts in its direct session, which is the person's CLI in a terminal. A service token acting for
nobody opens no session: `baton_session` answers 403 `forbidden` "A baton session belongs to a person: a service
token acting for nobody opens none." (D614).

A call that names its session acts in it: the journal names the session and its agent for every entry the call
writes (D562). A call whose session is resolved as below is bound the same way.

When `session` is omitted: a session token's own session is used; otherwise the only live session in the given project
(and, for a git session, branch) that the caller acts in by the table above, so a delegated token counts only the
sessions its own service account started; otherwise the tool answers with `isError: true`, problem type
`session-required` and the text "Start a baton session first: call baton_session." A live session of the member's
that the caller does not act in never counts. `Mcp-Session-Id` (2025-11-25) never stands for a baton session.

REST follows the same rule (D613): every command that acts in or for a named session reads it through this rule, and
any other session of the member's answers 404 `not-found`. Only the member-scoped reads (her own sessions, any device)
and three writes the person asks for in the console keep the member's reach: ending a session, carrying a run into
one (`carryRun`, D615), and accepting a handoff into one (`acceptHandoff`'s `session`).

- **A delegated token, whatever its member's role, binds for those three as well** (D617, D622).
  `baton_session_end`, `carryRun` and `baton_handoff_respond`'s `claims_session` answer `not-found` ("No such
  session.") for a session of its member's that it does not act in, before any other check, and nothing changes. It
  carries only an orphaned run or a run of a session it acts in: a run live in its member's laptop session stays
  there (D625).
- **An admin's forced stop is the person's alone** (`endSession` with `reason: admin`, D623, D636): a member with no
  service account, signed in to the console or holding an admin token. A session, device or delegated token an admin's
  agent holds reads the session as any other end does, so another member's session answers `not-found` and stays live.

Liveness: sessions from connectors and SDKs use call liveness (R38.7, D28): each tool call renews their leases, at most
once every 15 seconds on a replica, as a REST call with a session token does (D358); they go stale only after the lease
time without a call; their queued requests stay while stale, and a grant that arrives goes to the member's inbox and to
the next tool answer's `notices`. Each tool call that renews a session it resolves, and `baton_session`'s start of a
session or resume by handle, also counts to that session's active time at the call's server time, as a hook event and
every session start do (R36.1, [hooks.md](hooks.md)): a call inside the session's open interval extends it, and a
change of item, activity or step starts the next (D1097). A call within 15 seconds of its session's last renewal on that replica writes neither the session nor its
interval. A chat or Cowork session reports its activity only by its calls.

## Tools

`baton_` prefix on every tool (hosts that merge several servers' tools cannot confuse them). The requirement names
map one to one: R11.1's `status`, `check`, `claim`, `renew`, `release`, `handoff`, `request_handoff`, `tasks`,
`activities`, `results`, `trace`, `who`, `ask`, `inbox` and R38.5's `session`.

| Tool | Read-only | Destructive | REST operation | Notes |
| --- | --- | --- | --- | --- |
| `baton_session` | no | no | `startSession` | Opens or resumes; `place` says where it works (a source and a part), `repo` only for a coding session; a session in a project with no source opens with no place; a delegated token limited to one project opens there when it names none, with that project's place as a named project gets it; returns the handle, the briefing, the lost claims |
| `baton_briefing` | yes | no | `getBriefing` | The briefing as a tool (surfaces research correction); shows the lessons the session was not shown this hour without recording a recall: only `baton_session`, when it opens or resumes a session, records one (D628) |
| `baton_status` | yes | no | composed | Linked to `ui://baton/board` (R38.9); hosts without MCP Apps get the text form (R38.12) |
| `baton_board` | yes | no | composed | App-only (`_meta.ui.visibility: ["app"]`): the board's data, every 10 s while visible |
| `baton_check` | yes | no | `checkPaths` (no auto claim) | Call before editing in hook-less hosts (R11.5) |
| `baton_claim` | no | no | `createClaim` | Idempotent by key; a repeated request renews the claim (UC-4) |
| `baton_renew` | no | no | `renewClaim` | Needs the fencing token |
| `baton_release` | no | yes | `releaseClaim` | Needs the fencing token; the next waiter gets the claim (C-AI-04) |
| `baton_who` | yes | no | `reportWho`, `checkPaths` | Each session with the step it runs (`run_step`, as `WhoReport`, D547); the who report stops reading claims once the listed sessions alone pass the tool's 64 KiB structured ceiling, which the tool hands it (D610); that stop and the fit of sessions and holders measure the answer as sent, each authored text in its frame (ADR 0038) |
| `baton_handoff` | no | yes | `createHandoff` | `accept_now` for one's own next session (R35.10); claims move to someone else (C-AI-04) |
| `baton_handoff_respond` | no | yes | `acknowledgeHandoff`, `acceptHandoff`, `declineHandoff`, `withdrawHandoff` | Board action (R38.11); accepting moves claims and tokens (C-AI-04) to `claims_session`, else the latest coding session, else reserves them for the next one (D63, D65, D66); `park` reserves them all for the next one (ADR 0046) |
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
| `baton_step_approve` | no | yes | `answerRequest` (a step approval request) | Approves or rejects a run step against `evidence` (checks, or the step's results when it requires no check, D124); destructive so the host confirms it, since an injected chat agent could call it by itself; counts as the approver's own answer only from their chat or Cowork session, a coding session answers `session-not-eligible` (D115, D122, ADR 0043); an answer that would count toward none of the approvals still needed answers `forbidden` (403) with them in `missing` before anything is recorded, as `approveStep` does (D858, D861) |
| `baton_inbox` | yes | no | `listInbox` | — |
| `baton_plans`, `baton_plan_get` | yes | no | `listPlans`, `getPlan` | `baton_plan_get` returns plan bodies, which are content: through connectors only while that surface is on (D44) |
| `baton_plan_new` | no | no | `createPlan` | Saves a new draft (version 1) owned by the caller, or by the agent's person (R26.8); it names no other owner, so it needs no person; a viewer's call answers `forbidden`; like every tool it answers `surface-disabled` while the connector's surface family is off (D31, D44, D241). Revising stays in the console and the CLI |
| `baton_lessons_recall` | yes | no | `recallLessons` | Records the recall fact (OQ-25); changes no work state; another member's lesson only when shared (D47) |
| `baton_lesson_record` | no | no | `createLesson`, `recurLesson` | — |
| `baton_status_post` | no | no | `postStatusBlock` | — |
| `baton_session_end` | no | yes | `endSession` | Releases the session's claims; a delegated token ends only a session it acts in (D617) |
| `baton_delivery_policy` | yes | no | `getDeliveryPolicy` | AC-136 |
| `baton_search` | yes | no | `search` | Returns matching text (titles, notes, plans, comments): through connectors only while that surface is on (D44) |
| `baton_finding_record` | no | no | `recordFinding` | A statement with at least one citation; the quote (at most 500 characters) is stored as erasable text and hashed by baton; baton never fetches the source (D87, D89, ADR 0032) |
| `baton_citation_check` | no | no | `recordCheck` (kind `fact_check`) | The caller re-read each cited source: `unchanged`, `changed`, `gone`, `unreachable`; counts only when the caller did not record the finding |
| `baton_playbook_start` | no | no | `startPlaybookRun` | Pins one playbook version; routes steps by capability (R45.2, R46.3) |
| `baton_playbooks` | yes | no | `listPlaybooks` | — |
| `baton_run` | yes | no | `getRun` | Steps with what each still needs, evidence, approvals and last checkpoint |
| `baton_run_carry` | no | no | `carryRun` | Carries the person's orphaned run, or a run an accepted handoff left with no session, into a session of the run's project (D615, D759); the member's reach as REST has it, a delegated token's as Sessions says |
| `baton_step` | no | no | `transitionStep`, `postCheckpoint`, `resumeStep` | Start (entry criteria; `parts` names one instance per part of a step with instances many, D761), close with an outcome (exit criteria), checkpoint, resume (R49.3, R49.4, R52.7, R52.8) |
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
| `baton_team_view` | yes | no | `reportTeam` | A team's people with their agents, availability, capacity and load, in name order (R31.6); past 64 KiB as sent (ADR 0038), the first people that fit, and the text's second line counts the rest and names the team's console page (D1074) |
| `baton_project_overview` | yes | no | `reportProjectOverview` | The overview a lead reads (R31.7); past 64 KiB as sent (ADR 0038), its lists (milestones, open work by person, columns over their limit, take requests, step approvals, active runs, work that needs a new responsible) are cut from their ends, the longest first, and the text's second line counts what each lost and names the project's Overview in the console (D1074) |
| `baton_standup` | yes | no | `reportStandup` | What each person closed, started and blocked, recorded and handed over since a time, per project; narrowed to a project (its key or id), a person, or a team, in the reader's time zone; as of a past moment too (R31.2); past 64 KiB as sent (ADR 0038), the first entries that fit with the titles only they name, and the text's second line counts the rest and says to narrow it to a project, a person or a team, or a later `since` (D1074) |
| `search` | yes | no | `search`, `listFindings` | OpenAI's search shape (exact name, `query` in, `results` of `id`, `title`, `url` out) for ChatGPT deep research and Claude Research; the records the caller may read, under the same surface switches |
| `fetch` | yes | no | `getFinding`, `getResult`, `getItem`, `getPlan`, `getDecision` | OpenAI's fetch shape; person-written text framed |

Every read-only tool takes `as_of` (a journal position or an RFC 3339 time, R51), except `baton_check`,
`baton_lessons_recall`, `baton_briefing` (D645), `baton_inbox` (D832), `baton_team_view` and
`baton_project_overview` (D833), `search` and `fetch`, which serve the work now and say so in `x-baton.as_of`; a call
that sends it anyway answers `validation` (`/as_of`, not supported). Every answer's
`_meta` carries `io.firefly.baton/journal_position` (and `io.firefly.baton/as_of` when the call named one), so the
structured content stays equal to the REST body (R11.3) while the position travels as the REST header does;
`baton_board`'s also carries `io.firefly.baton/as_written` ([Answers](#answers)). Each
tool's text budget is in `x-baton.budget.text_chars` (ADR 0038). The server inlines the `$defs` a schema reaches;
in output schemas it leaves out their `description` and `examples` (about a third of `tools/list`), in input schemas
it keeps them, since models read those. `ResourceRef` takes the kinds `doc_part` and
`dataset`, so a chat agent claims a section, a slide, a sheet range or a dataset partition with `baton_claim`
(R46.3); their answers say `enforcement: advisory`. 60 tools in all; the descriptions stay short so models pick well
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

- `structuredContent` conforms to the tool's `outputSchema` and has the content of the REST answer of its operation
  (R11.3), with one difference: every `AuthoredText` that carries `framed` carries the same frame in `text`, in an
  answer and in a refusal's `problem` alike, and a session's run goal (`Session.run.goal`), a plain string in the
  REST answer, carries its frame in its place, by the session's member (the run's owner), cut so the whole frame
  fits the goal's 2,000 characters. Hosts show the structured content to the model too, so text a person or agent
  wrote reaches it cleaned and framed, as the text part has it, never as written; the shape is unchanged. A contract
  test compares, for every tool, the structured content with the REST answer in which each such
  `AuthoredText.text` is replaced by its `framed` and each session's run goal by its frame.
  `baton_board` is no exception: it is the MCP App's tool (`_meta.ui.visibility: ["app"]`), but a host without MCP
  Apps can call it too and hand its structured content and text part to the model. Its structured content frames
  every authored text like every answer's, and its text part names nobody and quotes no note. The texts as written,
  which the App shows people, are only in the answer's `_meta`, which hosts do not give the model:
  `io.firefly.baton/as_written` maps the JSON Pointer (RFC 6901) of each string the structured content carries in
  its frame (`/waiting_for_me/0/request/text/text`, `/run_steps/ses_…/run/goal/text`) to that string as written,
  and is `{}` when there is none ([mcp-app.md](mcp-app.md#text-and-safety-r3814), D1073).
- One `text` content part: a short answer for the model, at most 6,000 characters (about 1,500 tokens), the
  conflict part at most 600 characters (R6.2), the briefing at most 2,000 (R29.4). The text part is built from fixed
  templates; every free text written by a person or agent goes through `frame()`, and every name, title, label,
  branch, path, key or option label through `sanitize_inline()`, exactly as
  [Text that reaches agents](../docs/architecture/overview.md#text-that-reaches-agents) defines them (R6.3, OQ-6,
  C-AI-03). The renderer never concatenates person-written text itself. The structured content carries texts as
  `AuthoredText` (`text`, `author`, `framed`), where `framed` is the output of `frame()` and `text` holds the same
  frame (above).
- `notices` for the session (grants from the queue, breaks, lease warnings, handoffs, requests, and others' claims
  granted since its last call that overlap its place, `claim_overlap`, as `Notice.kind` defines it) are added to the
  text part's first line and to `structuredContent.notices` when the tool's schema has it; each notice is delivered
  once. MCP pushes none of them (R10.3).
- Errors that are about the call's content (a conflict, a stale token, a forbidden action) are tool results with
  `isError: true` and a `problem` object in `structuredContent` (the REST problem details), never protocol errors;
  protocol errors are reserved for malformed requests. The `problem` is the REST answer's `Problem`
  ([openapi.yaml](openapi.yaml) `components.schemas.Problem`) as it is, with every extension member the REST answer
  carries (`conflicts`, `allowed_transitions`, `chain` and `position` of `import-chain-broken`, `run_project`,
  `organization` and `contact`), so mcp-tools.json declares no problem schema of its own, and a tool's
  `outputSchema` describes its successful answer only. A refusal only the person can lift says in its text what the
  person does next: the console page and command of `how`, or the confirmation page and its end.
- Patterns: every `pattern` in mcp-tools.json and openapi.yaml is an ECMA-262 regular expression read with the `u`
  flag (code points, not UTF-16 units), as Ajv 8 compiles them by default; some hold literal code points beyond
  U+FFFF (`SurfaceContact.text`), which an engine without the `u` flag cannot compile. A client that cannot compile
  one leaves the check to the server.
- Viewers: a call is marked as its REST operation's request is (`x-baton-authorization.viewer: refused`), so a
  viewer's agent gets 403 `forbidden` from every write a viewer may not make; a tool of more than one operation is
  marked by the one its arguments pick (declining or withdrawing stays open to a viewer).
- Idempotency: mutating tools take `idempotency_key` (and the server derives one from the MCP request id when it is
  absent and the transport retries).
- Optimistic concurrency: tools that change versioned records take `base_version` instead of `If-Match`.
- Surface switches (D31): a call through a surface family that is off answers 403 `surface-disabled` naming the
  surface, as a tool error with the problem. To an active member's credential, its own or delegated, that the
  sign-in window does not suspend, the problem adds `organization` and `contact`: whom to ask, as the
  organization's `surface_contact` setting says (nobody by default; up to 3 active admins' display names; or the
  admins' text), never a member id or an email (D521). REST answers the same problem (D515).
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
  `baton_who`), what happened since a time (`baton_standup`), the boards (`baton_board`, `baton_work_board`), the
  inbox and its answers (`baton_inbox`, `baton_answer`, `baton_step_approve`), handoffs (`baton_handoff`,
  `baton_handoff_respond`, `baton_request_handoff`), claim and release (`baton_claim`, `baton_release`), take and
  answer (`baton_take`, `baton_take_answer`), a new plan (`baton_plan_new`, so a person who works only in chat can save
  the plan an empty Plans page asks for, D241), findings and citations (`baton_finding_record`,
  `baton_citation_check`), and search (`baton_search`, `search`, `fetch`): 22 of the 60 tools, in this contract's
  order.
- **Agent hosts** (Claude Code, Codex, IDEs, SDKs, and any client baton does not know) get every tool.
- **Every tool on a chat host:** a connector at `/mcp/all` (`https://baton.example/mcp/all`) lists every tool
  (D209); its protected resource metadata is in [mcp-auth.md](mcp-auth.md). The console's connector panel can offer
  that URL.

What each profile costs the model (names, descriptions and input schemas as listed): the core set about 37,900
characters, every tool about 108,000 (35%), about 9,500 to 12,500 tokens instead of 27,000 to 36,000 on every turn of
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
  the structured content equals the REST answer of the mapped operation with each `AuthoredText.text` replaced by
  its `framed` and each session's run goal by its frame, `baton_board` included, whose `_meta`
  `io.firefly.baton/as_written` gives each of those texts as written by its JSON Pointer (Answers); the text part
  stays under its limits and frames every authored text.
- Annotations: a test fails when a tool lacks a title, `readOnlyHint` or `destructiveHint` (R11.8).
- 401 without a token carries `WWW-Authenticate` with `resource_metadata` and `scope` (AC-54, [mcp-auth.md](mcp-auth.md)).

## Changelog

### 2026-12-25: a decision asked in an initiative

- **Added:** `$defs` follow openapi.yaml: `Decision.initiative`, and `InboxItem.initiative` (`id`, `slug`, `name`),
  set with `project` null when the item is about a decision asked in an initiative (AC-135); `baton_inbox`'s text
  part names the initiative where it names a project, its name through `sanitize_inline()`.

### 2026-12-25: every session start counts active time

- **Changed:** the liveness line says `baton_session`'s start counts as every session start does, a hook's
  `startSession` and the CLI's own start included; what `baton_session` counts does not change.

### 2026-12-25: tool calls renew a session at most once every 15 seconds

- **Changed:** a tool call renews the session it resolves, and counts to its active time, at most once every 15
  seconds on a replica, as a REST call with a session token does; a call within 15 seconds of the last renewal
  writes neither the session nor its interval.

### 2026-12-25: baton_session's start counts active time

- **Changed:** `baton_session`'s start of a session counts to that session's active time at the call's server
  time, as its resume and every tool call that resolves a session do.

### 2026-12-25: tool calls count active time

- **Changed:** each tool call that resolves a session, and `baton_session`'s resume by handle, counts to the
  session's active time at its server time, in the activity, item and step the session runs then, as a hook event
  does (R36.1, D1097); a chat or Cowork session reports its activity only by its calls.

### 2026-12-25: the report tools within 64 KiB

- **Changed:** `baton_team_view`, `baton_project_overview` and `baton_standup` keep their structured content within
  64 KiB as it is sent, as `baton_board` and `baton_who` do (ADR 0038): the team view lists its first people, the
  overview cuts its lists from their ends, the longest first, and the standup lists its first entries with the
  titles only they name. The text's second line says how many each left out and how to read the rest, and each
  tool's description says so (D1074). Below 64 KiB each answer is the REST answer as before.

### 2026-12-25: the live board's texts as written in `_meta`

- **Changed:** `baton_board`'s structured content frames every authored text, as every answer's does, since a
  host without MCP Apps can call it and hand that content to the model. The texts as written, which the MCP App
  shows people, move to the answer's `_meta` (`io.firefly.baton/as_written`, each by its JSON Pointer), which
  hosts do not give the model. The structured content stays within 64 KiB as it is sent, each text in its frame
  (D1073).

### 2026-12-25: the live board's two readers

- **Fixed:** the Answers section and the compatibility tests said `baton_board`'s structured content carries each
  `AuthoredText.text` in its frame; the server keeps it as written, and the MCP App shows it as it is. They now
  say which part goes to whom: the structured content is the App's data, each text as written with its frame in
  `framed`; the text part is the model's, and names nobody and quotes no note (D1071).

### 2026-12-25: the standup from chat

- **Added:** `baton_standup` over `reportStandup`, in the chat core set (22 of 60 tools), so a person who works only
  in chat reads what each person closed, started, blocked, recorded and handed over since a time, narrowed to a
  project, a person, or a team, as the CLI's `baton standup` and the console's Standup do. It takes `as_of` and
  answers it, as `reportStandup` does. Its text names people, projects and titles through `sanitize_inline()` and
  quotes each session note through `frame()`.
- **Added:** `$defs` `StandupReport`, `StandupTitle` and `SessionLogLine`, as openapi.yaml defines them.

### 2026-12-25: a session's run goal framed

- **Changed:** a session's run goal (`Session.run.goal`) reaches the model in its frame, by the session's member, in
  every tool's structured content that carries a session (`baton_status`, `baton_session`, `baton_who`,
  `baton_briefing`), cut so the whole frame fits the goal's 2,000 characters; before this, it was the plain string
  the REST answer keeps. The shape is unchanged.

### 2026-12-24: the live board's text framed too

- **Changed:** `baton_board`'s snapshot carries each `AuthoredText.text` in its frame, like every other tool's
  structured content, and the MCP App shows people the text without the frame (D945). The board's exception, which
  "authored text framed in structured content" below made, is gone.

### 2026-12-24: only baton names a commit's author

- **Changed:** `baton_result_record` refuses `details.author` (422 `validation`), as `recordResult` does: only the
  post-commit hook sets a commit's author, from the member whose verified email matches the commit's author email
  ([hooks.md](hooks.md#git-hooks)).

### 2026-12-24: authored text framed in structured content

- **Changed:** every `AuthoredText` in a tool's `structuredContent`, an answer's or a refusal's `problem`, carries
  its frame in `text` as well as in `framed`, with the shape unchanged; before this, `text` held what the person or
  agent wrote, unframed, beside the framed form, and hosts that show the structured content to the model passed it
  on raw. `baton_board`'s snapshot keeps the text as written for the MCP App. The structured content therefore equals
  the REST answer with each such text replaced by its frame, and the compatibility tests compare that.

### 2026-12-24: a lesson's prevention kind beside its text

- **Changed:** `$defs` `LessonRecall.prevention_kind` and `prevention_ref` are the kind and reference the lesson
  names, if any: an imported lesson may name a kind beside its prevention text, and the recall sends it then too;
  a text form shows them only when `prevention` is null (D223, D228).

### 2026-12-24: a step approval that cannot count is forbidden

- **Changed:** `baton_step_approve`, as `answerRequest` on a step approval request, answers `forbidden` (403) with
  the approvals the step still needs in `missing` when the answer, approve or reject, would count toward none of
  them (the caller holds none of their roles now, or their approval counts already), before anything is recorded,
  through `approveStep`'s own check; it answered `transition-not-allowed` (409) before. A step that no longer waits
  still answers `transition-not-allowed` (D858, D861).
- **Changed:** an approval by `lead` is given by a lead of the owning team of the run's project, counted before
  `maintainer`; a member granted maintainer who leads no owning team cannot give it (R2.11, R2.12, D881).
- **Changed:** `$defs` `LessonRecall.prevention` may be null, for an imported lesson whose prevention is a kind with
  no text, and `LessonRecall` gains the required `prevention_kind` and `prevention_ref`, as `Lesson` has them (D223,
  D228); `baton_lessons_recall` and the briefing show them through `sanitize_inline()`.
- **Changed:** `$defs` `WorkItem.lock` says it is the live lock, as it stood then when read `as_of` (D887), and
  `lock.last_renewed_at` is null until the lock's first renewal.

### 2026-12-24: the inbox and the two reports read the present

- **Removed:** `as_of` from `baton_inbox`, `baton_team_view` and `baton_project_overview`, with `x-baton.as_of`
  `supported: false`, as their REST operations (`listInbox`, `reportTeam`, `reportProjectOverview`) lost `AsOf`: the
  inbox keeps no history (`done_at`, `waiting_since` and `ends_at` change in place, D832), and both reports are views
  of the present (availability, away people, live sessions, waiting ages from now, D833). A call with `as_of`
  answers `validation`, as it already did.

### 2026-12-24: lesson anchors on resources wait for a later release

- **Removed:** `$defs` `LessonAnchors.resources`, as openapi.yaml: a lesson that sends a resource anchor answers 422
  validation in v1 (R29.1, D631, D808); a later release adds it back (F-iic6aey9h2wj).

### 2026-12-24: when a direct session is someone working

- **Changed:** `$defs` `Briefing.live_sessions` lists a direct session only by `getPresence`'s rule, as `baton_who`
  and the live board do: while it holds a claim, runs a step, or has written in the organization's idle window
  (`idle_after_minutes`); a console that only reads, or a work item lock alone, lists no direct session (D726).

### 2026-12-24: lesson anchors on resources return

- **Added:** `$defs` `LessonAnchors.resources`, as openapi.yaml: a lesson anchored on a document, a dataset or a named
  resource is recalled when a claim or a check names an overlapping one (D535). D748 reverses D631.

### 2026-12-24: the approver's inputs and a run's withdrawn version return

- **Added:** `$defs` `Request.approver_inputs`, `ApproverInputs`, `Approval.approver_wrote`, `ApproverWrote` and
  `Run.playbook_withdrawn_by`, as openapi.yaml. D748 brings back to v1 what D630 left out: the approver's own inputs
  on a step approval request and on the approval, and the version that fixes a run's withdrawn playbook version.

### 2026-12-24: a decision's deadline

- **Added:** `$defs` `Decision.due_at`, as openapi.yaml: when the asker needs the answer by, shown and never enforced
  (D748).

### 2026-12-24: an MCP host acts in its own session

- **Added:** the header helper's session is the host's own (host_kind `claude-code` or `codex`); a direct session's
  token answers 403 `forbidden` at `/mcp` (D728, ADR 0017).
- **Changed:** at `/mcp` a device token no longer acts in its device's direct session: naming it answers 403
  `forbidden` with the direct session token's detail, and an omitted `session` never resolves to it (D731).
- **Changed:** "Answers" says that a tool error's `problem` is the REST `Problem` as it is and that contract
  patterns are read with the ECMA-262 `u` flag.
- **Changed:** `baton_session` with a delegated token whose delegation names one project opens in that project when
  the call names none (REST `startSession` still names its project); resuming a session through `baton_session`
  records the recall of the lessons it shows, as opening one does (D628).
- **Added:** `$defs` `Conflict.carried_by`: a claim a pending handoff carries names the handoff and its receiver,
  so its text never asks "your other session" to hand it over.
- **Added:** `baton_run_carry`, `carryRun` as a tool, for agent hosts and `/mcp/all` (D759); `baton_step.parts`
  and `$defs` `Step.part`: a step with instances many starts one instance per named part (D761).
- **Added:** `baton_handoff_respond.park` (`HandoffAccept.park`, ADR 0046): accepting with it parks every
  session-bound claim for the next session of the accepting member; `park` with `claims_session` or with an action
  other than `accept` answers 422.

### 2026-12-23: sessions a call acts in, the briefing read, the step on the who report

- **Changed:** "Sessions" says which sessions a caller acts in (a session token, a device token, a delegated token's
  own deviceless sessions), that a call acts in the session it names or resolves, that a member-less service token
  opens none, and which writes keep the member's reach in the console (D562, D613 to D617, D622, D623, D625, D636).
- **Changed:** `baton_briefing` takes no `as_of` and records no recall (D628, D645).
- **Added:** `$defs` `WhoResult.sessions[].run_step` (D547); `WorkUnit.item`, `run_goal` and `waits_for` are
  required (D580); `Briefing.live_sessions` lists at most 3 (D649); `Run.session` may be null (D573);
  `Step.transitions` lands past skipped steps.
- **Removed:** `$defs` `LessonAnchors.resources`, which v1 does not answer (D631).
- **Removed:** `$defs` `Request.approver_inputs`, `Approval.approver_wrote` and `ApproverInputs`, which v1 does not
  answer: the approver's list of the inputs they wrote is later (D630, OQ-162); a producer's own approval stays
  refused with 409 `self-approval` (R33.6).

### 2026-12-23: My work's steps, the Run view, a session with no place

- **Changed:** `baton_assignments` orders steps by their item's due date, items before steps and one run's steps
  by number; each item names its type and each step its item, its run's goal and the open step it waits for;
  the first page counts team work nobody took (`$defs` `WorkUnit`, `WorkUnitCounts`, `WorkUnitPage`).
- **Added:** `$defs` `Run.started_by`, `Step.started_at`, `Step.ended_at` and `Step.transitions`; `Run.ended_by`,
  `Run.end_reason` and `Step.skip_reason` are required.
- **Added:** a session in a project with no source opens with no place.

### 2026-12-22: reasons framed, viewers refused at the tool, what the person does next

- **Added:** `$defs` follow openapi.yaml: `InboxItem.reason` (`AuthoredText`, D258), which `baton_inbox`'s text
  frames after baton's own summary, the `viewer` role of `TeamView`'s rows, and `WorkItem.description`'s own
  sections of the item's template (such as `sources_to_use`, at most 12). `tools/check_mcp_tools.py` now fails
  when a definition validates differently from the openapi.yaml component of its name.
- **Changed:** a call whose operation refuses viewers (`x-baton-authorization.viewer`) is marked so before its
  handler runs, as REST marks a request, so a viewer's agent is refused centrally (ADR 0048); `baton_handoff_respond`,
  `baton_answer` and `baton_take_answer` are marked by the operation their arguments pick.
- **Changed:** the text part of a `person-required` or `session-not-eligible` refusal names the console page and
  command the person uses, and of a `person-confirmation-required` refusal the console page where the person approves
  the request and until when; `baton_take` takes a run step (`takeStep`).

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
