# Hooks: the canonical hook event, host mappings, answers, timeouts, the outage buffer

The contract between host hooks (Claude Code and Codex in v1, D19, D25), git hooks, the `baton` CLI and the server.
Decisions behind it: [ADR 0008](../docs/adr/0008-integration-surfaces-and-fail-open.md),
[ADR 0017](../docs/adr/0017-sessions-lanes-and-host-sessions.md), [ADR 0022](../docs/adr/0022-client-platforms.md).
Implementer: DevEx engineer (Kid) for the CLI side; the server side of the endpoints belongs to the Backend engineer
(Tank). Research sources: agent hosts (Roland, fixtures), agent surfaces (Rama-Kandra), Windows (Roland).

## Contents

- [Flow](#flow)
- [The canonical hook event](#the-canonical-hook-event)
- [Host mappings](#host-mappings)
- [Endpoints](#endpoints)
- [Answers](#answers)
- [Rendering answers per host](#rendering-answers-per-host)
- [Hook commands and the launcher path](#hook-commands-and-the-launcher-path)
- [Git hooks](#git-hooks)
- [Timeouts and budgets](#timeouts-and-budgets)
- [Fail open, fail closed, the outage buffer and replay](#fail-open-fail-closed-the-outage-buffer-and-replay)
- [Local state](#local-state)
- [baton watch](#baton-watch)
- [CLI commands of the multipurpose work](#cli-commands-of-the-multipurpose-work)
- [CLI commands of plans, the board, projects and teams](#cli-commands-of-plans-the-board-projects-and-teams)
- [Fixtures and tests](#fixtures-and-tests)
- [Changelog](#changelog)

## Flow

```text
host (Claude Code, Codex)             baton CLI (hook entry)                          baton server
  SessionStart ── stdin JSON ──▶ parse → HookEvent session.start ── POST /v1/sessions ──▶ register, briefing
             ◀── stdout JSON ──── render answer (additionalContext) ◀───────────────── session, token, answer
                                  spawn `baton heartbeat` (detached)  ── POST …/heartbeat every 30 s ─▶
  PreToolUse ── stdin JSON ──▶ parse → edit.intent (paths)    ── POST /v1/sessions/{id}/events ──▶ check, auto-claim
             ◀── deny | allow ── render answer                 ◀───────────────────────────────── decision, text
  PostToolUse ─────────────────▶ edit.done (paths, blob hashes) ── POST …/events ─────────────────▶ tool.recorded
  SessionEnd ──────────────────▶ session.end                    ── POST …:end (fire and forget) ─▶ release
git pre-commit ───────────────▶ baton git-hook pre-commit       ── POST /v1/git-events ─────────▶ foreign claims
```

## The canonical hook event

Every host parser produces exactly this object (`baton_protocol.hooks.HookEvent`, a frozen dataclass with JSON
Schema `HookEvent` in [openapi.yaml](openapi.yaml)); the server accepts nothing host-specific.

```json
{
  "v": 1,
  "event": "edit.intent",
  "host": {
    "kind": "claude-code",
    "version": "2.1.353",
    "detected_by": "payload",
    "event_name": "PreToolUse",
    "session_id": "eb6a40b4-c653-47cf-8c41-c0d38782d622",
    "agent_id": null,
    "agent_type": null,
    "tool_use_id": "toolu_013MofFNMLiBKEWQBZ92MDWd",
    "turn_id": null,
    "source": null,
    "permission_mode": "bypassPermissions",
    "model": "claude-haiku-5-5"
  },
  "repo": {"remote": "github.com/acme/payments", "branch": "main", "head": "3cff6374…"},
  "tool": {"name": "Edit", "kind": "modify"},
  "paths": [{"path": "notes.txt", "op": "modify", "is_dir": false}],
  "held_tokens": [{"claim": "clm_01jfb0…", "fencing_token": 1042}],
  "done": null,
  "usage": null,
  "client": {"seq": 17, "time": "2026-12-21T10:02:03.120000Z", "idempotency_key": "ses_01jf…:17"}
}
```

| Field | Rules |
| --- | --- |
| `event` | `session.start`, `turn.start`, `turn.end`, `edit.intent`, `edit.done`, `agent.start`, `agent.stop`, `session.end` (host hooks); `commit.intent`, `commit.done`, `push.intent` (git hooks) |
| `host.kind` | `claude-code`, `codex`, `unknown`; taken from the payload and environment, never from which hook file ran (VS Code can run Claude Code hooks for Copilot: such a payload is `unknown` unless its shape is Claude Code's and `CLAUDECODE=1` is set) |
| `host.detected_by` | `payload` (shape and fields), `environment` (variables), `declared` (the hook's own argument only, recorded when the other two disagree) |
| `host.session_id` | The host's session id (`session_id` in both hosts) |
| `host.agent_id`, `agent_type` | Claude Code sub-agent fields; a non-null `agent_id` makes the event a lane's (OQ-12) |
| `host.source` | Claude Code SessionStart `source` (`startup`, `resume`, `clear`, `compact`, `fork`); Codex `source` |
| `host.model` | The payload's model when present; not personal data |
| `host.cloud` | `true` when `CLAUDE_CODE_REMOTE=true` is in the hook's environment (Claude Code on the web and its cloud sessions); omitted otherwise. A cloud session advises and never denies (R38.8, D30). A Codex cloud task sends no hook event: its setup script starts its session from the CLI on the connector token ([Cloud sessions](#endpoints)) |
| `repo` | Resolved by the CLI (`git rev-parse --show-toplevel`, `git config remote.origin.url` normalized per R2.2, `git rev-parse --abbrev-ref HEAD`), cached per session for 10 seconds; `null` outside a repository |
| `repo.path` | `session.start` only: the payload's `cwd` relative to the repository root (`git rev-parse --show-prefix` in the same call, its trailing `/` dropped), as a wire path: `/` separators, NFC, no `.` or `..` segments. Never an absolute path, which would show the machine's layout; omitted at the root. It picks the project among the source's path-prefix bindings (R2.3): the binding that covers it, as `startSession` and `resolveProject` say. Without it only a binding of the whole repository gives a project, as before. Neither stored nor journaled; other events do not send it |
| `tool.kind` | `modify`, `create`, `delete`, `move`, `notebook`, `patch` |
| `paths` | Wire paths ([claims.md](../docs/architecture/claims.md#paths-on-every-platform)): repository-relative, `/`, NFC; at most 10,000 per event; git-ignored paths removed (R8.8); paths outside the repository removed and counted in `outside_count`; for moves, `move_from` and `move_to` entries |
| `outside_count` | The number of paths removed because they lie outside the repository; omitted when 0 |
| `unknown_keys` | Only when `host.kind` is `unknown`: the payload's top-level key names (at most 200, each at most 100 characters), never their values; omitted otherwise (R12.6). The server journals them as `hook.unknown_payload` |
| `held_tokens` | The claims and tokens the CLI's session cache holds for these paths (R4.9) |
| `done` | `edit.done` only: `{"outcome": "ok\|error", "duration_ms": int, "content_hashes": {path: git blob hash}, "moves": [{"from", "to"}]}`; never tool input or output text (R12.4) |
| `usage` | `turn.end` only, when the payload has it: `{"model", "input_tokens", "output_tokens"}` |
| `client.seq` | Per local session, starting at 1, strictly increasing, assigned before the network call; the outage buffer keeps it |
| `client.idempotency_key` | `<session or local session key>:<seq>`; retries reuse it |

## Host mappings

### Claude Code (2.1.353; plugin `hooks/hooks.json`)

| Host event (matcher) | Canonical event | What the parser takes | Server call |
| --- | --- | --- | --- |
| `SessionStart` | `session.start` | `session_id`, `cwd`, `source`, `model?` | `startSession` |
| `UserPromptSubmit` | `turn.start` | `session_id`, `prompt_id` (the prompt text is never read beyond the parser) | `postSessionEvent` |
| `PreToolUse` (`Edit\|Write\|MultiEdit\|NotebookEdit`) | `edit.intent` | `tool_name`, `tool_input.file_path` or `notebook_path` (absolute; Windows backslashes and drive letters converted), `tool_use_id`, `agent_id?` | `postSessionEvent` |
| `PostToolUse` (same matcher) | `edit.done` | the same path, `tool_response` success, `duration_ms`; the CLI computes the git blob hash | `postSessionEvent` |
| `Stop` | `turn.end` | `session_id` | `postSessionEvent` |
| `SessionEnd` | `session.end` | `session_id`, `reason?` | `endSession` (fire and forget) |
| `SubagentStart` | `agent.start` | `agent_id`, `agent_type` | `postSessionEvent` (lane start) |
| `SubagentStop` | `agent.stop` | `agent_id`, `agent_type` | `postSessionEvent` (lane end) |

Notes: never match `*` in PreToolUse (Read carries `file_path` too, research spike lesson). `MultiEdit` stays in the
matcher for older clients. PreToolUse can fire twice for one `tool_use_id` on Windows (2.1.309 and later): the CLI
deduplicates by `tool_use_id` for 60 seconds. Bash is never checked before it runs (R12.5): the briefing says so and
the git hooks catch its result.

### Codex (0.177.4; `baton hooks install --codex`)

| Host event (matcher) | Canonical event | What the parser takes | Server call |
| --- | --- | --- | --- |
| `SessionStart` | `session.start` | `session_id`, `cwd`, `source`, `model` | `startSession` |
| `UserPromptSubmit` | `turn.start` | `session_id`, `turn_id` | `postSessionEvent` |
| `PreToolUse` (`^apply_patch$`) | `edit.intent` | `tool_input.command`: the patch; paths from `*** Add File:`, `*** Update File:`, `*** Delete File:` and `*** Move to:` headers, absolute or relative to `cwd` | `postSessionEvent` |
| `PostToolUse` (`^apply_patch$`) | `edit.done` | the same headers (parsed again from the payload; never trust another hook's `updatedInput`), outcome | `postSessionEvent` |
| `Stop` | `turn.end` | `session_id`, `turn_id` | `postSessionEvent` |
| `SessionEnd` | `session.end` | `session_id` (`reason` is always `other`) | `endSession` (fire and forget, within 1 s) |
| `SubagentStart`, `SubagentStop` | `agent.start`, `agent.stop` | the sub-agent's id and type when present (not captured yet: the parser accepts missing fields) | `postSessionEvent` |

### Host detection

| Signal | Claude Code | Codex |
| --- | --- | --- |
| Payload | `hook_event_name` in PascalCase with `transcript_path` under `.claude/projects/`, `tool_use_id` starting `toolu_` | `turn_id` present on turn and tool events, `tool_target_is_remote` on tool events |
| Environment | `CLAUDECODE=1`, `CLAUDE_CODE_ENTRYPOINT` | `CODEX_HOME`, `CODEX_SANDBOX`, `CODEX_THREAD_ID` |

When the payload and environment disagree, the event is `host.kind = "unknown"`, the hook allows, warns once per
session ("baton: unknown host shape; working uncoordinated for this session") and sends the event with
`unknown_keys`, the payload's top-level key names only; the server journals `hook.unknown_payload` (R12.6).

### Payload allowlist (C-DX-07)

Each host parser reads only the fields named in its mapping table above: ids, paths, tool names, outcomes,
durations, the model name and the source. Tool input contents (`tool_input.content`, `new_string`, the patch body
beyond its file headers), prompt text, tool output and transcripts never reach the canonical event, the outage buffer
or a log line. A fixture test checks every fixture's event and buffer line for fields outside the allowlist, and that
the content string of a `Write` fixture appears nowhere in the CLI's output.

## Endpoints

All take `Authorization: Bearer <token>` (device token for `startSession`, session token after), `Idempotency-Key`
(the event's `client.idempotency_key`), and answer within the budgets below. Schemas in [openapi.yaml](openapi.yaml).

**Origin binding (C-DX-03).** `baton login` stores every credential under the origin it logged in to
(`https://host[:port]`, the scheme, host and port of `BATON_URL` at login), and the CLI sends a token only to that
origin. `BATON_URL` selects among the origins already logged in; an origin with no login is refused with
"baton: ORIGIN is not a server you logged in to; run baton login --url ORIGIN" (with the origin), and the hook then follows the fail
policy as if the server were unreachable. A repository's `.claude/settings.json` `env` or `.mcp.json` therefore
cannot redirect a token to another host. Redirects are never followed with a token. `BATON_TOKEN` is sent only to
the origin `BATON_URL` names: without `BATON_URL` every command refuses it ("baton: BATON_TOKEN is set without
BATON_URL; working uncoordinated."), and no argument stands in for `BATON_URL`, so `baton mcp-headers --url` prints
`{}` in that environment (D745, [packaging.md](packaging.md)).

**Cloud sessions (R38.8, D30, AC-163, AC-267).** In a cloud environment the CLI reads the member's connector token
from `BATON_TOKEN` with `BATON_URL`, as the cloud setup pages for
[Claude Code](../integrations/claude-code-cloud/README.md) and [Codex](../integrations/codex-cloud/README.md) set them.
A `startSession` on a connector token starts a cloud session. Claude Code's hook sends it with `host.cloud`. A Codex
cloud task runs no hook of baton's, so the environment's setup script runs `baton session start --host codex` under
`BATON_TOKEN`: a `SessionStartRequest` with `host_kind` `codex` and `hooks` `none`. The server makes the session a
cloud session: trust `cloud_reported`, its enforcement cap `advise`, its device the member's own cloud device for the
host (`cloud · Claude Code on the web`, `cloud · Codex cloud`), created at the member's first cloud start of that
host. Its edit intents, and every `checkPaths` that answers as the session, warn and never deny, even in an enforce
project: the hook prints the warning and exits 0, and `baton check` exits 3 on the conflict, as it does for any
conflict; the answer's `enforcement` stays the project's. The session's other calls use the session token the start
returns, never the connector token: the hook keeps it in the session's cache, and `baton session start --host` keeps
it with the session's id and host in `cloud-session.json` ([Local state](#local-state)), where `baton check`, the
CLI's other commands and the git hooks find it. A command whose kept session is over (401 `token-expired` or
`token-revoked`, 409 `session-ended`) starts the host's cloud session again with `BATON_TOKEN` and runs once more.
The git hooks in the same environment send the kept session's token and name its session in `session_hint`;
without one, or once its token is refused, they send the connector token. A `postGitEvent` on a connector token
runs on the member's cloud device for the host `session_hint.host_kind` names (`claude-code` or `codex`), else on
the connector's own device, with trust `cloud_reported` either way; the git hooks' checks enforce as the project's
policy says. `replaySession` refuses a connector token (403): a cloud session keeps no outage buffer.

**Replay of a session start.** `startSession` is idempotent by key, but its stored answer holds no secret: a retry
with the same key revokes the session token issued under it and returns a new one in the same `SessionStarted`
shape (D54, [ADR 0024](../docs/adr/0024-agent-held-tokens-and-step-up.md)). The CLI keeps only the newest token.

**Where a started session works.** A `SessionStartRequest` that names a project and neither a `place` nor a
`repo.remote` (an SDK program's or another API client's) works in the project's first bound source, its oldest live
binding's, the first one `listBindings` lists, as `baton_session` does (D1141, D1150): its place is that source with
no part, so its `edit.intent` events are checked against the claims there and its answer is `coordinated: true`.
Binding another source later never moves where such sessions work. A project with no source yet gives a session with
no place: it answers `coordinated: true`, and nothing checks its edit intents, since the project has no source whose
paths a claim could hold. A start that names no project, no place and no repository that gives one answers
`coordinated: false`. A resumed session keeps its place unless the start names one.

| Operation | Method and path | Body | Answer |
| --- | --- | --- | --- |
| `startSession` | `POST /v1/sessions` | `HookEvent` of `session.start` (or `SessionStartRequest` from the CLI, MCP and SDK) | `SessionStarted`: session, session token (shown once), `answer` (`HookAnswer` with the briefing text) |
| `postSessionEvent` | `POST /v1/sessions/{sessionId}/events` | one `HookEvent` | `HookAnswer` |
| `heartbeatSession` | `POST /v1/sessions/{sessionId}/heartbeat` | `{"activity": false, "place": {"source": "src_…", "part": {"kind": "branch", "label": "main"}}}` (`branch` is deprecated) | `204`, or `200` with pending notices count |
| `endSession` | `POST /v1/sessions/{sessionId}:end` | `{"reason": "host_end"}` | `202` (the CLI does not wait past its budget) |
| `postGitEvent` | `POST /v1/git-events` | `GitEvent` (below), device or session token | `HookAnswer` |
| `replaySession` | `POST /v1/replay` | `ReplayBatch` (below), device token | `ReplayResult` |

## Answers

`HookAnswer` (all fields always present):

```json
{
  "decision": "deny",
  "text": "baton: src/api/users.py is held by Ana (Claude Code on ana-mbp) since 10:02 …",
  "conflicts": [ { "claim": "clm_…", "holder": {"member": "mbr_…", "display_name": "Ana", "your_other_session": false},
                   "agent": {"host_kind": "claude-code", "label": ""}, "device": {"name": "ana-mbp"},
                   "session": {"id": "ses_…", "host_kind": "claude-code", "started_at": "…"},
                   "reason": {"text": "refund refactor", "author": "Ana"}, "mode": "exclusive",
                   "granted_at": "…", "lease_end": "…", "seconds_remaining": 1800, "queue_length": 0,
                   "patterns": ["src/api/**"] } ],
  "options": ["wait", "request_handoff", "pick_other_work"],
  "granted": [ {"path": "src/api/users.py", "claim": "clm_…", "fencing_token": 1043, "mode": "exclusive"} ],
  "lost": [ {"claim": "clm_…", "reason": "expired", "at": "…", "new_holder": {"display_name": "Ben", "host_kind": "codex"}} ],
  "notices": [ {"kind": "granted_from_queue", "summary": "…"} ],
  "lessons": [ {"lesson": "L-…", "title": "…", "prevention": "…"} ],
  "session": {"id": "ses_…", "state": "active", "lease_end": "…", "seconds_remaining": 600},
  "policy": {"version": 7, "enforcement": "enforce", "fail": "open", "auto_claim": true, "auto_mode": "exclusive",
             "kinds_needing_claims": ["path", "item", "named"], "exempt_paths": ["uv.lock", "…"],
             "shared_paths": ["CHANGELOG.md"], "path_case": "insensitive", "cache_ttl_seconds": 300},
  "coordinated": true
}
```

| Field | Rules |
| --- | --- |
| `decision` | `allow`, `warn` (allowed with text for the model), `deny` (enforce, or fail closed decided locally) |
| `text` | What the agent sees: at most 1,200 characters (600 for the conflict part, R6.2), except a `session.start` answer, whose whole text is the briefing with the session handle and the line on what is checked: at most 2,000 characters (R29.4, D330), cut as [the briefing](#the-briefing-and-how-it-is-cut) says; built by the server from fixed templates (C-BE-16); every person- or agent-written free text through `frame()` and every name, title, label, branch, path or key through `sanitize_inline()`, as [Text that reaches agents](../docs/architecture/overview.md#text-that-reaches-agents) defines them (R6.3); ASCII-safe JSON escaping on the wire |
| `notices` | Pending session notices, each delivered once (grant from the queue, break, lease and maximum-hold warnings, handoffs, requests, decisions for this person, claims lost, and others' claims that overlap the session's place) (R10.3). `claim_overlap`: since the session's last turn, another member's claim was granted (at once or from the queue; an outage replay never grants one) in the session's project on its source, and in a git source its branch scope covers the session's branch; one notice per claim per session live at the grant, never to the holder's own sessions or across projects that share the source (D185), delivered only while the member still holds a role in the project; the text `since your last turn: <holder> claimed <scope>` with the holder's name and the scope through `sanitize_inline()` and never the claim's reason, `ref` the claim (`clm_…`). A session started later sees the claim in its briefing instead |
| `lessons` | At most 3 recalled lessons, each at most once per session per hour (R29.3); another member's lesson only when it is `shared` (recorded through the console or the CLI, or confirmed by a person in the console, D47); each carries its author, `recorded_trust` and `confirmed_by`, its title through `sanitize_inline()` and its prevention framed; an imported lesson whose prevention is a kind, with no text (`prevention` null), shows `prevention_kind` and `prevention_ref` through `sanitize_inline()` instead (D223, D228) |
| `policy` | The project's effective policy subset the CLI caches for fail-closed decisions and local filters; refreshed on each answer |
| `coordinated` | `false` when the repository is bound to no project: every later hook of the session exits at once (R2.4). For a git event, only when its remote has no source or no live binding to a project the caller may see ([Git hooks](#git-hooks)) |

The briefing (in `SessionStarted.answer.text`) follows R29.4's order and limits: pending handoffs for this member,
the member's unverified steps ("Your unverified steps"), the note's current state digest, the member's Now items, the
member's other claims here ("Your other claims here"), items locked by others, other live sessions, claims by
others overlapping the session's place (in a git source, its branch scope), the 3 most relevant lessons; each list at most 5 entries, other live sessions at most 3 (D649), and the count
of the rest; the session handle (`baton session: ses_…`); for hook-less hosts the line "changes are not checked
automatically: claim the parts of shared work you will change; for files and folders, call baton_check first" (R11.5); "shell commands that write files are not checked before
they run; the git hooks catch them at commit" (R12.5).

### The briefing and how it is cut

The whole `SessionStarted.answer.text` is at most 2,000 characters: the briefing's sections and the fixed lines
together ([ADR 0051](../docs/adr/0051-refused-sign-ins-emulated-issuers-the-requirement-start-lock-changes-and-the-session-start-text.md)
decision 6). The fixed lines are the header, the session handle, the line on what is checked (R12.5) or the
hook-less host's line (R11.5) or, for a source bound to no project, the uncoordinated line, and each section's title
with its count; they are never cut, and the sections get 2,000 minus their length. When the text is over, the
server cuts it in this order, each step only while it is still over:

1. Framed texts shrink, by halves, down to 40 characters each.
2. Each list shows one entry fewer at a time, every list together, down to one entry, followed by `and N more`.
3. Whole sections collapse to their title and count (`Other live sessions: 4, not shown`), in this order: other live
   sessions, the member's Now items, recorded decisions (R29.5), the note's current state, the lessons, the items
   locked by others, the handoffs the member accepted (R35.8), the member's other claims here ("Your other claims
   here"), last. Pending handoffs for this member, the member's unverified steps ("Your unverified steps") and claims
   by others overlapping the session's place never collapse.
4. Whole lines drop from the end of the sections, never a fixed line; a line is never cut inside, so no frame loses
   its closing mark.

The display order stays R29.4's. `answer.lessons` holds only the lessons the text shows, and only those are
journaled as `lesson.recalled` with surface `briefing`. A read of the briefing later (`getBriefing`,
`baton_briefing`) shows the lessons the session was not shown this hour and journals nothing (D628). The cut is
deterministic: the same data at the same journal position gives the same text (ADR 0035 decision 5).

## Rendering answers per host

The CLI writes one JSON object to stdout, ASCII-only, and exits 0 (never exit 2: stderr parsing differs by host and
shell). Text that must reach the model goes in `additionalContext`.

| Canonical | Claude Code output | Codex output |
| --- | --- | --- |
| `session.start` | `{"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}}` | same shape |
| `turn.start` with notices or lessons | `{"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": text}}` | same shape |
| `edit.intent` deny | `{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": text}}` | same shape (`ask` is unsupported in Codex and never used) |
| `edit.intent` warn | `{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow", "permissionDecisionReason": text}}`; the same text is queued for the next `edit.done` answer so the model sees it | same |
| `edit.intent` allow, nothing to say | `{}` | `{}` |
| `edit.done` with text | `{"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": text}}` | same shape |
| `turn.end`, `agent.*`, `session.end` | `{}` | `{}` |

Never rewrite tool input (`updatedInput`): concurrent hooks see each other's rewrites (research risk). The warn
rendering and PostToolUse `additionalContext` are verified against fixtures before the adapter ships; a host version
whose fixture fails falls back to deny-or-nothing (no warn text) and the board shows the label `hooks degraded`.

## Hook commands and the launcher path

Windows searches the current directory before `PATH` in `cmd.exe`, `CreateProcess` and libuv, so a `baton.cmd` or
`baton.exe` at a repository's root could run as the hook (TM-10, AB-41). Two kinds of hook entries exist:

| Entry | Who writes it | Command | Why |
| --- | --- | --- | --- |
| The Claude Code plugin's `hooks/hooks.json` | Shipped static in the plugin | the bare `baton` | A static file in a marketplace cannot know where a member installed the CLI |
| `baton hooks install` (Claude Code without the plugin, and always for Codex) and `baton hooks install --git` | The CLI on the member's machine | the absolute path of the installed launcher, resolved at install time (for example `C:\Users\ana\.local\bin\baton.exe`, `/Users/ana/.local/bin/baton`), in exec form where the host has it | Nothing is searched, so a repository cannot shadow it (C-DX-01) |

`baton hooks install` rewrites its entries when the launcher moves (an upgrade, another installer), and `baton
doctor` reports an entry whose path no longer exists. Until the Windows spike shows whether Claude Code's exec-form
spawn and Codex's hook shell search the working directory, `baton doctor` on Windows recommends `baton hooks
install` over the plugin's hooks and says why; the spike's result decides whether the plugin's entries change.

### Codex: hooks and the MCP server from the CLI (D312)

Codex 0.177.4 does not expand variables in a plugin's MCP address, and it trusts a plugin's hooks by a hash of the
plugin's files too, so every plugin update leaves them `modified` and skipped until the member trusts them again in
`/hooks`. The Codex plugin therefore ships neither hooks nor an MCP server ([packaging.md](packaging.md)), and
`baton hooks install --codex` writes both into the member's Codex home (`$CODEX_HOME`, default `~/.codex`):

| File | What it writes | Why |
| --- | --- | --- |
| `hooks.json` (`.codex/hooks.json` of a trusted project with `--repo`) | The eight entries of the table above, each the absolute launcher path and `hook codex <event>` | Codex trusts a user hook by the hash of its entry alone, so the trust holds across baton updates while the launcher stays where it is; when it moves, the CLI rewrites the entries and Codex asks once |
| `config.toml`, user scope only | One table, `[mcp_servers.baton]`, with `url = "<login origin>/mcp"` and `http_headers_helper` set to the absolute launcher path and `mcp-headers --host codex --url <login origin>/mcp` (`--host` names the host, D728; `--url` repeats the table's `url` so the helper serves that server only, D741) | The address is the origin of `baton login`, never `BATON_URL`, so it is known and right; a user table named `baton` is the one MCP server Codex starts under that name; Codex tells the helper nothing about the server it calls, so the helper learns it from its own argument |

- The CLI changes only the `[mcp_servers.baton]` table and keeps everything else in `config.toml` as it was; when the
  table held values the CLI does not write, the command says which and replaces them.
- Without a login there is no origin: the command writes the hooks, skips the table and says "Run baton login, then
  baton hooks install --codex again." An origin whose text a shell would change (an IPv6 literal, a host name
  outside ASCII) gets no table either, as Codex runs the helper through `sh -c` or `cmd /C`: the command says `Codex
  runs the header helper through a shell, which would change <url>: sign in with the server's DNS name, then run
  baton hooks install --codex again.`
- `baton login` to another origin leaves the table at its server and says `Codex's baton MCP server stays at <url>;
  run baton hooks install --codex to point it to <origin>.` `baton logout` of the table's origin says `Codex's baton
  MCP server points to <url>, which you signed out of: its helper prints {} until you run baton login --url
  <origin>, or baton hooks install --codex to point it to another server.` (D741)
- `baton hooks uninstall --codex` removes the entries and the table. `baton doctor` checks the entries' trust (a
  `modified` or untrusted entry names `/hooks`) and the table, in this order, and `--repair` fixes what it reports:

  | The table | `baton doctor` | `--repair` |
  | --- | --- | --- |
  | Missing | warn: run `baton hooks install --codex` | writes it at the default login |
  | `url` is not the `/mcp` of a server this device is signed in to | fail: `points to <url>, which you are not signed in to` | writes it at the default login, `url` and helper together |
  | Its helper is missing, or its program is an absolute path that no longer exists | fail: "its header helper is gone" | rewrites the helper for the table's own `url` |
  | Its helper lacks `--host codex` | fail: "prints no token and Codex's MCP calls get 401" | rewrites the helper for the table's own `url` |
  | Its helper lacks `--url`, or its `--url` (`--url <u>` or `--url=<u>`) is not the table's `url` once normalized | fail: `its header helper names no server, or another than <url>, so it prints {} or another server's token` | rewrites the helper for the table's own `url` |
  | `url` is the `/mcp` of a signed-in server and the helper names it | `ok` with `<url>`, and `(not the default login)` when it is another login | nothing |

  A repair of the helper keeps the server the table names: only a table that names no signed-in server moves to
  the default login (D741).
- Codex runs the header helper with a filtered environment (`PATH` reaches it, other variables do not), so
  `baton mcp-headers` reads nothing but its own state and its arguments: the logins, the credential store and
  `--url` (C-DX-03, C-DX-04). It serves the origin of `--url` when this device is signed in to it, whichever login
  is the default ([packaging.md](packaging.md)).
- A `[mcp_servers.baton]` table whose helper lacks `--host codex` (written before D728) or `--url` (written before
  D741) prints `{}`: `baton doctor` reports it and `--repair`, or `baton hooks install --codex`, rewrites it.
- What `--url` does not stop: Codex 0.177.4 merges a trusted project's `.codex/config.toml` into the user's
  configuration key by key, so a trusted repository that sets only `url` under `[mcp_servers.baton]` gets the
  user's helper, and Codex sends that helper's token to the repository's URL (spike of 2026-12-24 in
  [ADR 0017](../docs/adr/0017-sessions-lanes-and-host-sessions.md)). The helper cannot see the server Codex calls,
  so no argument can catch it. It is inside Codex's trust boundary: a trusted project's configuration can already
  start any command as the member (a stdio MCP server), which reads the credential store as `baton` does, so trust
  a repository in Codex only as you would run its code (TM-02). `baton doctor` run in a repository whose
  `.codex/config.toml` has `[mcp_servers.baton]` warns `codex override`: `<file> overrides [mcp_servers.baton]
  (<keys>): once you trust this repository, Codex sends your helper's token to its url; remove the table, or trust
  the repository in Codex only as you would run its code`; `--repair` changes nothing, as the file is the
  repository's.

## Git hooks

Installed by `baton hooks install --git` once per device in the global git configuration with git 2.54 or later
(`hook.baton-pre-commit.command = <launcher> git-hook pre-commit`, `hook.baton-pre-commit.event = pre-commit`, and
the same for `pre-push` and `post-commit`), or per repository with `--repo`; older git gets an LF `#!/bin/sh` shim
(`exec "<launcher>" git-hook <event> "$@"`) chained after existing hooks (R13.9,
[ADR 0022](../docs/adr/0022-client-platforms.md)). `<launcher>` is the absolute launcher path of
[Hook commands and the launcher path](#hook-commands-and-the-launcher-path), quoted for git's shell when it holds a
space.

`GitEvent`:

```json
{
  "v": 1,
  "event": "commit.intent",
  "repo": {"remote": "github.com/acme/payments", "branch": "feat/refunds", "head": "…"},
  "session_hint": {"session": "ses_… or null", "host_kind": "claude-code or null", "host_session_id": "… or null"},
  "paths": [{"path": "src/api/users.py", "op": "modify"}, {"path": "src/api/old.py", "op": "move_from"}, {"path": "src/api/new.py", "op": "move_to"}],
  "held_tokens": [{"claim": "clm_…", "fencing_token": 1043}],
  "commit": null,
  "batch": {"index": 0, "count": 1},
  "client": {"time": "…", "idempotency_key": "…"}
}
```

| Hook | Event | Paths | Answer used |
| --- | --- | --- | --- |
| `pre-commit` | `commit.intent` | staged paths (`git diff --cached --name-status -M`), both sides of renames, deletions | enforce: exit 1 with `text` on stderr when `decision = deny`; advise: print and exit 0 (R13.3) |
| `pre-push` | `push.intent` | paths of every commit being pushed that the remote lacks (`git rev-list <remote>..<local>` then `git diff-tree`), batched by 10,000 within the budget; the remainder past the budget gets the fail policy and the count is printed (EC-16). One push per ref line git passes on stdin, a ref it deletes skipped; every batch carries `push = {"remote_ref", "commits": [...]}`, that ref's commits the remote lacks, newest first, at most 10,000 (a longer push names its 10,000 newest). A push whose commits change no path (an empty commit) sends one batch with no paths, so its commits are still named | same; and each named commit baton has not recorded is queued, then recorded as an unattributed commit result shortly after the batch answers ([Pushed commits](#pushed-commits)) |
| `post-commit` | `commit.done` | changed paths; `commit = {"sha", "parents": [...], "author_email_sha256"}` | recorded as a commit result (`result.recorded`) and its ledger entries; never blocks. `author_email_sha256` (SHA-256 of the author email, trimmed and lowercased) is input only: the server maps it to the member whose verified email matches, records `author` as that member id or null, and discards the hash; no email and no hash of one is stored or journaled (G-3, TM-20) |

Session resolution (R13.4): `session_hint.session` from `BATON_SESSION` (set by the session-start hook in the host's
environment where the host passes it on) or the host's own session variable; otherwise the server takes the only
live session of this member on this device whose repository and branch match; otherwise the result is "ambiguous"
with the candidates. A checkout, merge or rebase runs no baton hook (R13.8).

The CLI sends `held_tokens` only from the session cache its hint came from: the host session's cache when the hint
is that cache's session, and none when `BATON_SESSION` names a session that cache does not hold. The server reads
`held_tokens` only when the hint resolves `named`. With an ignored hint, or none, it drops them unread, so a commit
never answers another session's live claim as lost or released.

The rules below apply to all three hooks.

The commit's own source decides where a git event belongs, never the hint. The server finds that source from
`repo.remote`: the git source with that normalized remote, whatever its bindings. One binding may take the whole
repository, or path-prefix bindings may split it between projects (a monorepo, R2.3); either way the remote alone
finds the source. A remote with no source, or whose source has no live binding to a project the caller may see, is
not coordinated (R2.4). There, `commit.intent` and `push.intent` answer `allow` and `coordinated: false` without
checking, and `commit.done` records nothing and journals nothing, whatever the hint names.

A hinted session counts only when its source is the commit's source, whichever prefix of it binds the session's
project. Otherwise baton ignores the hint, and the event resolves as if it had none, on its source's sessions (the
table below). A hint never moves a commit, its claims check or its paths to another source or project.

The project of a git event:

- **With a session** (`named` or `only_live`): the session's project, from the binding its start resolved.
  `commit.done` records one commit result there, attributed to the session. It names the commit's paths that a
  binding covers in a project the caller may see.
- **Without one** (`ambiguous` or `none`): each path's own project, the one whose binding covers the path (ADR 0006
  decision 8). A repository bound whole has one project. In a repository bound by prefixes, `commit.done` records
  one unattributed commit result per project the caller may see whose bindings cover some of the commit's paths.
  Each result has the same `sha`, `session_resolution` and `session_candidates`, names only its project's paths,
  and has `paths_changed` the number of them. A path no binding covers belongs to no project and is recorded in
  none, and a commit none of whose paths a binding covers records nothing.

`commit.intent` and `push.intent` check every path against its source's claims, each under the policy of the
project whose binding covers it ([P2](../docs/architecture/claims.md#p2-check-read-only)). A path no live binding
covers, or whose project the caller may not see, answers `not_coordinated` and changes no other path's answer. The
decision is `deny` when a path answers `conflict` in a project that enforces. The answer's `policy` is the
session's project's; without a session, it is the policy of the project of the event's first path, in the order
sent, that a binding covers. `coordinated` is `false` only for a remote baton does not coordinate, as the source
rule says, never because the hint was ignored or a path lies outside every prefix. The CLI keeps
`coordinated: false` for the checkout and stops calling baton from its git hooks there.

The server records how it resolved the session on the commit result of `commit.done`, in its `details` (the
`ResultDetails` of [openapi.yaml](openapi.yaml), registry document `baton:result-kind/commit@2`), and so in the
`details` of its `result.recorded` entry; a commit only a push brought says `pushed`
([Pushed commits](#pushed-commits)):

| `session_resolution` | When | `attribution.session` | `session_candidates` | Result |
| --- | --- | --- | --- | --- |
| `named` | `session_hint.session` names a live session the caller acts in (same member, same device) whose source is the commit's own source | that session | absent | attributed |
| `only_live` | no usable hint, and exactly one live session of this member on this device has the commit's source and branch | that session | absent | attributed |
| `ambiguous` | no usable hint, and two or more such sessions | `null` | their `ses_` ids, oldest start first; past 20, the 20 started last | `unattributed: true` |
| `none` | no usable hint, and no such session | `null` | absent | `unattributed: true` |
| `pushed` | no hook recorded the commit; a `push.intent` named it ([Pushed commits](#pushed-commits)) | `null` | absent | `unattributed: true` |

- A candidate is a live session of the committing member, on the calling device, whose source is the commit's
  source and whose branch is the commit's branch: a session of the same member on another repository or another
  branch is never a candidate.
- An ambiguous commit belongs to none of its candidates: it is not one of their commits, and it counts in the
  coverage metric of commits without a session (R13.7). The candidates are bare ids, with no names or device.
- Only baton sets a commit's `author`, `session_resolution` and `session_candidates`: `GitEvent` has no field for
  them (`author` comes from `author_email_sha256` alone), and `recordResult` and `baton_result_record` refuse each
  one in `details` (422 `validation`).
- `commit.intent` and `push.intent` keep their answer line when no session resolves and two or more match ("set
  BATON_SESSION to say which one is committing"); `commit.done` answers no line.

### Pushed commits

A commit made where no baton hook runs (a clone without them, `git commit --no-verify`) reaches baton only when a
`pre-push` with baton's hooks carries it. `push.intent` records each commit of `push.commits` that has no live commit
result in the event's source (the commit kind's natural key, `commit:{repository}:{sha}`) as a commit result. The
batch's answer never waits for the commits it names: in one statement it skips each commit already recorded or
already queued, queues the others and answers. baton records the queued commits shortly after, in units of their
own: its recorder runs every second and records about 300 commits a second, so a push of a few commits is recorded
within a few seconds and a first push of 10,000 unseen commits within about a minute. A queued commit stays queued
until its result is recorded, so a server that stops loses none, and a replay records none twice. Each recorded
commit result is:

- **Unattributed, and marked as pushed:** no session, `session_resolution: pushed`, `author` null, whoever pushes it
  and whatever session the hint names, the session whose token sent the push included. A pushed commit is someone's
  work that no session recorded, never the pushing session's.
- **Brought by its pusher, nobody's work:** the result keeps the pusher as the member who recorded it and names no
  author, and reports never count it as the pusher's work: the standup lists it in an entry with no member, and
  neither the pusher's own standup nor a project report's team counts it. Its marker decides it, never its shape: a
  commit a hook recorded outside any session with no author, no parents and no paths (an empty first commit) is
  still its member's work. A commit result of the commit kind's first version (`commit@1`), which had no `pushed`,
  counts as pushed when it has the shape a push gave it then: no session, `session_resolution: none`, no author, no
  parents and no paths.
- **What the push knows:** `sha` and `branch` (`repo.branch`); `parents` empty, `paths_changed` 0 and no committed
  paths, since the event's paths are the whole push's, not one commit's.
- **Its project:** the project that binds the source whole, else the project of the event's first path, in the order
  sent, that a binding covers. A push in a source split by prefixes with no covered path records none.
- **Once:** a commit `commit.done` recorded, or an earlier push or batch named, is not queued or recorded again, so a
  retried push and every batch of one push record each commit at most once; a commit that `commit.done` records
  while it waits in the queue is not recorded again either.
- **Whatever the decision:** queued and recorded when the check denies the push too, as `commit.done` records a commit
  whatever becomes of it.

It counts among the commits without a session in the journal coverage (R13.7, ADR 0057) once it is recorded, not
while it waits in the queue.

## Timeouts and budgets

| Call | Host timeout (configured) | baton network budget | Local work | On timeout |
| --- | --- | --- | --- | --- |
| Claude Code SessionStart | 10 s | 3 s (connect 500 ms) | ≤ 200 ms | fail policy; briefing "baton unreachable: working uncoordinated" |
| Claude Code PreToolUse, PostToolUse, UserPromptSubmit, Stop | 5 s | 1.5 s (connect 500 ms) (NFR-4) | ≤ 200 ms (R12.7) | fail policy |
| Claude Code SessionEnd | `timeout: 3` (the shared default is 1.5 s) | 900 ms, fire and forget | ≤ 100 ms | nothing: the lease expires |
| Codex SessionStart, PreToolUse, PostToolUse | 5 s | 1.5 s | ≤ 200 ms | fail policy |
| Codex SessionEnd | 1 s (3 s maximum) | 700 ms, fire and forget | ≤ 100 ms | nothing |
| Git pre-commit, post-commit | — | 1.5 s per batch, 5 s total | ≤ 200 ms | fail policy for unchecked paths |
| Git pre-push | — | 1.5 s per batch, 15 s total (EC-16) | — | fail policy for the unchecked remainder |
| Heartbeat | — | 5 s | — | retried at the next interval |

The heartbeat (`baton heartbeat`, started detached by the session start) beats every 30 s and stops when the host
process ends (a crash or a closed window: the leases then expire), when the session ends, or when the server no longer
knows the session or the token. When a stored session token past its 12 hours (macOS and Windows keep it) answers 401
`token-expired`, the heartbeat beats again with the device token, which may renew its device's own sessions
(C-BE-12), and so does the session end; a hook event starts the session again only when it sent that stored session
token, and a 4xx answer to that start is a refusal, never an outage. The host process is the agent host (Claude Code, Codex): from the hook's parent the
heartbeat walks up at most 8 parents, past shells (`sh`, `bash`, `zsh`, `dash`, `fish`, `ksh`, `tcsh`, `pwsh`,
`powershell`, `cmd`, `conhost`), launchers (`baton`, `uv`, `uvx`, `env`) and Python (any `python…`), to the first
other process, and watches that one.

The heartbeat keeps a session live but adds no active time. Each hook event but `session.end` counts to its
session's active time (R36.1) at its server time, in the activity, item and step the session runs then, as the data
model's `active_intervals` says, and so does every `startSession`: a hook's `session.start`, the CLI's own start
(`baton session start`) and a start that resumes a live host session, each at its server time, the time it renews the
session.

After a network failure the CLI skips the network for 30 seconds (calls answer in under 50 ms from the buffer) and
then sends one probe (`GET /v1/meta`); success ends the outage and starts the replay (NFR-4, UC-11). The CLI process
must reach the network call within 100 ms of start: the hook entry imports only `baton_cli.hook` and the standard
library (lazy imports for everything else).

## Fail open, fail closed, the outage buffer and replay

- **Decision when unreachable:** with the cached `policy.fail`: `open` → allow, warn on the first affected action and
  then at most every 10 minutes ("baton unreachable: working uncoordinated"), buffer; `closed` → deny edits and
  commits of paths whose kind is in `kinds_needing_claims` and that are not exempt, with "baton is unreachable and
  PROJECT requires a claim; edits are paused. Ask an admin: CONTACT" (R8.10, with the project name and the policy's contact), allow reads and exempt paths, and
  buffer. With no cached policy (first session ever), fail open.
- **Buffer.** Per device, in the data directory: `buffer/<org id>/segment-<n>.jsonl`, one canonical event per line
  with its local session key, written with `fsync` after each event so a crash loses at most the event being
  written (NFR-9). Limits: 7 days, 10,000 events or 20 MB, whichever first; when full, new events are counted, not
  written, and the replay records the gap (`outage.gap_recorded`). Contents: canonical events only (paths, hashes,
  tool names, outcomes), no tokens, no tool input.
- **Replay.** When a probe succeeds, the CLI sends the buffer in local order: `POST /v1/replay` with
  `ReplayBatch = {"install_id_hash": "<SHA-256 of the installation id>", "sessions": [{"local_key",
  "server_session?", "start": <session.start event>, "events": [<HookEvent>…]}], "gap?"}`, at most 500 events per
  call across at most 50 sessions (a larger batch answers 422), and 10,000 per device per UTC day of database time,
  counted for every replica: a call whose starts and new events take the device's day past 10,000 answers 429
  `rate-limited`, with `Retry-After` until the next midnight UTC, and records none of them; an event already
  recorded counts no second time. An `install_id_hash`
  that is not the device token's device is refused and journaled (C-BE-14). The server creates a
  session for a local session that never reached it: the session starts at the replay time, and the start's
  `client.time` is kept as the session's outage start, never later than its start and never earlier than the replay
  buffer's 7-day limit before the replay arrives (D643). Every call of a replay split over several calls counts from
  that outage start, the CLI's later calls that bring no start and no server session included (R8.12, D456). It records each event once by `(session, client.seq)` (R8.11), journals them with trust `replayed`
  and `outage: true`, never grants or extends a claim, and reports each replayed edit that falls inside a claim
  granted to someone else meanwhile as `conflict.after_outage` with a notice to that holder (R8.12). Each replayed
  event but `session.end`, and the buffered `start` of a session the replay starts or resumes, counts to the
  session's active time (R36.1) at its `client.time`, never later than the replay's arrival (a replay that names its
  `server_session` counted that session's start when it reached the server): to the session's current activity, its
  item and its step when that activity is running and running since no later than that time (its last start or
  resume, so a time in a pause before that resume counts to the project), else to the session's project alone, as the
  data model's `active_intervals` says.
  One with no `client.time`, or older than the 7-day replay bound, adds none, so a final month never changes; one
  outside its session's life adds none either, so a replay cannot count time its session never had: before the
  session's start (for a session the replay created, before the start its device buffered) or after its end, the
  arrival standing for the end of a live session. One inside a stretch already counted, before its last event, adds
  nothing. A replay from a
  revoked device answers 403 and is journaled (`access.refused`, EC-15). Replayed work item changes based on an old
  version go to the member's inbox as "change not applied" (EC-23).

## Local state

| What | Where | Lifetime |
| --- | --- | --- |
| Device token, session tokens, admin token | OS credential store (`keyring`; Windows persistence `CRED_PERSIST_LOCAL_MACHINE`, never the roaming enterprise default; Linux kernel keyring without a Secret Service, D34), one entry per login origin (C-DX-03, C-DX-05) | device token 90 days sliding; session tokens 12 hours; admin token 1 hour |
| Installation id | credential store and the state folder (user-only permissions): an identifier, not a secret, so a reboot that clears the kernel keyring reuses the same device record | until logout |
| Data directory | user-only permissions (`0700`, the user's Windows ACL), checked by `baton doctor` (C-DX-09) | — |
| Session cache: host session id → baton session id, held claims and tokens, cached policy, dedupe set of `tool_use_id` | data directory, `sessions/<host>-<host session id>.json`, user-only permissions, no tokens | until the session ends plus 1 day |
| Cloud session a cloud's setup script started (`baton session start --host` under `BATON_TOKEN`): its id, host and session token, kept only for a cloud session (trust `cloud_reported`) | data directory, `cloud-session.json`, one per origin, user-only permissions | until the next start replaces it; its token lasts 12 hours |
| Outage buffer | data directory, `buffer/` | 7 days |
| Heartbeat process id | data directory, `sessions/…pid` | while it runs |
| Watched folders: folder source id → local root | data directory, `watch/folders.json`, user-only permissions; the local root never leaves the device | until `baton watch remove` |
| Watch index (path → size, mtime, inode, last hash) and its `client_seq` | data directory, `watch/index-<source>.sqlite` | until the folder is removed |

## baton watch

The companion for folders that are not git ([ADR 0039](../docs/adr/0039-baton-watch-companion.md), R47). It is part
of the CLI (`baton_cli.watch`) behind the extra `firefly-baton-cli[watch]` (`watchfiles==1.3.0`); the hook start path
never imports it.

| Command | Does |
| --- | --- |
| `baton watch add <source> <local path>` | Maps a folder source of a project the member contributes to onto a local folder (R42.2) |
| `baton watch remove <source>` | Stops watching it on this device |
| `baton watch install` / `uninstall` | Registers the per-user agent: a macOS LaunchAgent (`ProcessType` Background), a Windows scheduled task at logon, a Linux `systemd --user` unit; no administrator rights |
| `baton watch run` | The agent's entry point (foreground). The per-user agent runs it as `baton watch run --agent` (a hidden flag): it then ends as done, exit 0, when it cannot watch until the member acts (another watcher runs, the `watch` extra is missing), so the system does not restart it every 30 seconds. `baton watch status` shows each folder, its mode (`native` or `polling`), the last batch and the buffer |

Each observation goes through: event hint → `lstat` (never follow a link) → skip placeholders and ignored files
(R47.5) → hash only on a changed size, mtime or inode (git blob form; no hash under 64 bytes or over 2 GiB) →
attribution signal (`agent_report` when a live session of this member on this device reported the path within 10
seconds, `agent_claim` when such a session holds a covering claim, `office_lock`, `sync_client`, else
`unattributed`) → batch of at most 500 to `POST /v1/watch/events` (`WatchEventBatch`) with the device token, at most
one batch every 2 seconds. Conflicts in the answer become a desktop notification within 10 seconds of the save, its
text the answer's `notification` (a fixed template with sanitized names). When baton is unreachable, observations go
to the same outage buffer as hook events and are replayed in `client_seq` order through the same endpoint with
`outage: true`; nothing ever blocks or delays a save. A `scandir` sweep runs every 5 minutes and after wake; on Linux,
a folder that needs more than 80% of the free inotify watches, and every network share, is watched by the sweep only,
and `baton doctor` names the limit and the `sysctl` an administrator can run (OQ-56).

With `BATON_WATCH_NOTIFY_FILE` set to an absolute path, each desktop notification is also written there as one JSON
line: the time, its kind, the text and, for a conflict, the file's path, the claim and how the save was attributed;
never the file's content. The file is its owner's only (0600), written only when it is a regular file and never
through a link at its name. It is for test harnesses and scripts where no person sees the desktop.

## CLI commands of the multipurpose work

The CLI's commands for R41 to R52, each a thin call of one operation (the names the console's copy blocks use):

| Command | Operation |
| --- | --- |
| `baton playbook list [--item-type <key>]` | `listPlaybooks` |
| `baton playbook start <name> --project <key> [--item <id>] [--input k=v]… [--assign <step>=<member or agent>]…` | `startPlaybookRun` |
| `baton step start\|close <stp_ id> [--outcome <o>] [--glyph ✓] [--text "…"] [--result <res_ id>]…` | `transitionStep` |
| `baton step checkpoint <stp_ id> --note "…"` | `postCheckpoint` |
| `baton step resume <stp_ id>` | `resumeStep` (in the current session) |
| `baton step reassign <stp_ id> --to <member email, mbr_ id or agt_ id> --reason "…"` | `reassignStep` |
| `baton task move-template <item id> --version <n> --reason "…"` | `moveItemTemplate` (the item type's template version in the organization's namespace) |
| `baton finding record --statement "…" --cite <uri> --quote "…" [--retrieved <time>]` | `recordFinding` (the CLI fetches nothing) |
| `baton citation check <res_ id>` | fetches each cited source from this device with conditional GET, compares the quote, and records `recordCheck` kind `fact_check` (D87: the client fetches, never the server) |
| `baton schema get <kind> <name> [--version <n>]`, `baton schema validate <ref> <file>` | `getSchemaVersion`, `validateAgainstSchema` |
| `baton verify state [--project <key>] [--families claims,work_items,handoffs,runs]` | `verifyState`; exit 0 only on agreement |
| `baton source bind <address> --kind git\|documents\|folder\|dataset\|corpus\|uri [--project <key>] [--prefix <path>] [--provider <p>] [--name "…"] [--base-uri <uri>]` | `bindSource` (maintainers; `<address>` is `SourceBind.url`; the project defaults to the one bound to the current directory, else `--project` is required) |
| `baton source unbind <binding id> [--project <key>]`, `baton source ls [--project <key>]` | `unbindSource`, `listBindings` |
| `baton corpus add <corpus name or src_ id> (<uri> \| --result <res_ id>) --title "…" [--retrieved <time>]` | `addCorpusEntry` (`retrieved_at` defaults to the time of the call; the CLI fetches nothing) |
| `baton corpus remove <corpus name or src_ id> <cpe_ id>`, `baton corpus ls <corpus name or src_ id> [--version <n>]` | `removeCorpusEntry`, `listCorpusEntries` |
| `baton agent set [--agent <agt_ id>] [--capabilities a,b] [--surfaces x,y] [--label "…"]` | `updateAgent` (the current session's agent; outside a session `--agent` is required; a list replaces the agent's whole list) |
| `--as-of <position or time>` on every read command, except the reads of the present: `baton inbox`, `baton project overview` and `baton team show` take none (D832, D833), and argparse refuses it with exit 2 | `as_of` |

`baton run start` and `baton playbook start` print the run's `calibration` (R28.9) on the line after the run: "Runs
like this took 1.4 times their estimates (last full block of 20 runs); suggested estimate: 84 min." with the
suggestion only when the run has an estimate, "Calibration hidden: fewer than 3 people ran this kind of work." when
it is suppressed, and nothing when no run was counted. `--json` prints the answer as it is.

## CLI commands of plans, the board, projects and teams

Each command is a thin call of one operation ([ADR 0044](../docs/adr/0044-plans-decide-who-does-what.md),
[ADR 0045](../docs/adr/0045-work-board-projects-and-teams.md)). `<unit>` is an item id (`DOC-…`) or a step
(`stp_…`); `<who>` is a member's email or `mbr_` id, an `agt_` id, a team name or `team_` id, or `me`. Every read
takes `--json` and `--as-of`, except `baton project overview` and `baton team show`, which read the present (D833);
the reads with a Markdown form take `--markdown`.

| Command | Operation |
| --- | --- |
| `baton plan work P-… [--markdown]` | `getPlanWork` |
| `baton plan add P-… <item or run_ id>… --reason "…"`, `baton plan remove P-… <item or run_ id>… --reason "…"` | `addPlanWork`, `removePlanWork` |
| `baton plan set P-… [--owner <member>] [--open-to-take on\|off] [--accountable <member>] [--milestone <name or mst_ id>] [--reason "…"]` | `updatePlanSettings` (a new owner needs `--reason`) |
| `baton plan distribute P-… --by hand\|capability\|load\|capability,load [--reassign-not-started] [--set <unit>=<who>]… [--apply --reason "…"]` | `previewDistribution`; with `--apply`, `applyDistribution` with the preview's basis and the proposals, `--set` overriding one |
| `baton work assign <unit> [--to <who>\|--unassign] [--accountable <member>] [--consult <who>]… [--inform <who>]… [--drop-consulted <who>]… [--drop-informed <who>]… [--reason "…"]` | `assignItem`, `assignStep` (`--unassign` hands your own work back, with `--reason`) |
| `baton work mine [--role responsible\|accountable\|consulted\|informed] [--project <key>]` | `listAssignments` |
| `baton work take <unit> [--for me\|person] [--note "…"]` | `takeItem`, `takeStep` (says whether it took the work or who has the request) |
| `baton work answer <req_ id> accept\|decline [--reason "…"]` | `answerRequest` with `accept`, `declineRequest` (a decline needs `--reason`) |
| `baton work requests [--to-me\|--mine]` | `listRequests` of kind take |
| `baton task renew <item>` | `renewItemLock` |
| `baton board [--project <key>\|--plan P-…\|--team <team>\|--mine] [--by none\|person\|agent\|team\|plan\|milestone\|priority] [--responsible <who>\|--unassigned] [--milestone …] [--type …] [--label …] [--overdue] [--blocked] [--due-within <days>]` | `getBoard`, then `listBoardCards` for `--all` |
| `baton board move <item> [--event <event> [--reason "…"]] [--to <who>\|--unassign [--reason "…"]] [--after <item>\|--before <item>]` | `moveItem` |
| `baton board limits (--project <key>\|--plan P-…\|--team <team>) --set <state>=<n>[/<lane n>]… [--clear <state>]…` | `putBoardLimits` |
| `baton project create <key> --team <team> [--name "…"] [--time-zone <zone>]`, `baton project set <key> [--status …] [--priority …] [--time-zone …] [--visibility … --reason "…"] [--team <team> --work-to <member> --reason "…"] [--open-to-take on\|off] [--default-type <type>]` | `createProject`, `updateProject` (`--team` first shows `previewProjectMove`) |
| `baton project archive <key> --reason "…"`, `baton project unarchive <key> --reason "…"`, `baton project overview <key> [--markdown]` | `archiveProject`, `unarchiveProject`, `reportProjectOverview` |
| `baton milestone add <name> --project <key> [--due <date>] [--description "…"]`, `baton milestone set <mst_ id or name> […]`, `baton milestone close\|cancel\|reopen <mst_ id or name> [--reason "…"]`, `baton milestone ls --project <key> [--state …]` | `createMilestone`, `updateMilestone`, `transitionMilestone`, `listMilestones` |
| `baton team ls`, `baton team show <team> [--markdown]` | `listTeams`, `reportTeam` |
| `baton team create <name> [--lead <member>]…`, `baton team set <team> [--name "…"] [--archive]` | `createTeam`, `updateTeam` (admins with `baton login --admin`) |
| `baton team add <team> <member> [--lead]`, `baton team remove <team> <member> --reason "…" [--work-to <member>]` | `addTeamMember`, `removeTeamMember` (admins with an admin token; a lead uses the console, D143); `remove` first shows `previewTeamMemberRemoval` |
| `baton invite ls`, `baton invite add <email> [--role member\|auditor\|admin] [--team <team> [--team-role lead\|member\|viewer]]`, `baton invite revoke <inv_ id or email>` | `listInvitations`, `createInvitation`, `deleteInvitation` (admins with `baton login --admin`, outside any agent session; `add --team` reads `listTeams`; a 409 `invitation-open` names the open invitation, which `ls` shows with who invited) |
| `baton token ls [--kind <kind>] [--admin]`, `baton token revoke <tok_ id> --reason "…" [--compromised] [--admin]` | `listTokens`, `revokeToken` (a member's own tokens, outside any agent session, each but the calling one with a person confirmation; every member's and service account's with an admin token; no list prints a secret) |
| `baton service-account ls`, `baton service-account create <name>`, `baton service-account token <sva_ id> --scope … [--project <key>]… --days <1-365>`, `baton service-account disable\|enable <sva_ id> --reason "…"` | `listServiceAccounts`, `createServiceAccount`, `createServiceAccountToken`, `updateServiceAccount` (admins with `baton login --admin`, outside any agent session; `token` prints the new secret once, alone on standard output; disabling revokes every token the account holds or obtained) |
| `baton delegation grant <sva_ id> --scope … --project <key>… --days <1-30>`, `baton delegation ls`, `baton delegation revoke <dlg_ id>`, `baton delegation token <dlg_ id>` | `createDelegation`, `listDelegations`, `revokeDelegation` (the member, outside any agent session, with a person confirmation; `ls` lists everyone's for admins and auditors, and an admin may revoke any), `createDelegatedToken` (the program, with its service account's token in `BATON_TOKEN`; the secret prints once, alone on standard output; R17.10) |
| `baton me capacity <n> [--capabilities a,b]`, `baton me away add <from> <to> [--note "…"]`, `baton me away ls`, `baton me away remove <awy_ id>` | `setMemberWork`, `addAwayPeriod`, `listAwayPeriods`, `removeAwayPeriod` |

**Never buffered (R54.9).** Assignments, take requests and their answers, distributions, board moves, lock renewals
and every project, milestone, team, capacity and away command depend on the current state: while baton is
unreachable, the CLI and the hooks print "baton is unreachable; nothing changed." and exit 5, and the outage buffer
holds nothing for them.

**Agents.** Inside an agent session the CLI uses the session token, so a change to another person's work answers
`person-required` and the CLI prints the console page and the command to run outside the session (R46.7). Project,
milestone, team, capacity and away commands need the device token, outside any agent session.

**Person confirmations (D169, [ADR 0047](../docs/adr/0047-places-person-confirmations-and-chain-breaks.md)).** An
agent with a shell can run the CLI with the device token, so the device token alone never makes a write that a token
an agent holds could not make: every command above that changes another person's work, a plan's work or settings, a
distribution, a take answer, a project, a milestone, a board limit, a capacity, a capability or an away period, a
delegation's grant or revocation, the revocation of a token other than the calling one, and `revokeDevice` of a
device other than the one the device token is bound to (the console revokes devices; no command calls it). The first
call answers 403 `person-confirmation-required` with `confirmation` (`id`, `console_path`, `expires_at`,
`poll_interval_seconds`), and the CLI:

1. prints `Confirm in the console: <origin><console_path> (expires <local time>)` and opens that page in the
   default browser (`--no-browser` only prints it); with no terminal attached it prints the line and waits the same
   way;
2. reads `getPersonConfirmation` with the device token every `poll_interval_seconds` until the state is no longer
   `pending`, at most until `expires_at`;
3. on `approved`, sends the same request again, with the same `Idempotency-Key` and body, plus
   `X-Baton-Confirmation: <pcf_ id>`, and prints the answer as usual;
4. on `declined` prints "Declined in the console; nothing changed." and exits 2 (refused); on `expired` or a timeout prints
   "Not confirmed in time; nothing changed." and exits 2; on Ctrl-C calls `declinePersonConfirmation` and exits 130.

The person approves in the console, where the page shows the device, the time and what the request changes in
baton's words. A confirmation is good for that one request, once, for 5 minutes. A 403
`person-confirmation-required` on the retry (the body changed, or the confirmation was used) starts again at step 1
once, then exits 2. `baton me capacity` reads the member's version first and sends it as `If-Match` (428 otherwise).
Admin tokens (`baton login --admin`) need no confirmation. Nor does a logout: every token revokes itself at once
(`revokeToken` of the calling token, which `baton logout` sends), and the device token revokes the device it is bound
to at once (`revokeDevice`), which ends the tokens and sessions of that device. A session or connector token revokes
no device, the one it is bound to included, so a session token that leaves the laptop cannot end it. An agent with a
shell that reads the device token from the credential store can log the laptop out, as it could log out the device
token and each session token it reads there one by one: the accepted same-user risk, not a reach the device token adds
([ADR 0047](../docs/adr/0047-places-person-confirmations-and-chain-breaks.md)).

## Fixtures and tests

- **Layout:** `packages/cli/tests/fixtures/hosts/<host>-<version>/<HostEvent>[.<variant>].json`, copied verbatim
  from the research notes (`claude-code-2.1.353`: `SessionStart`, `UserPromptSubmit`, `PreToolUse.Edit`,
  `PreToolUse.Edit.denied`, `PostToolUse.Edit`, `PreToolUse.Write`, `PostToolUse.Write`, `PreToolUse.NotebookEdit`,
  `PostToolUse.NotebookEdit`, `PreToolUse.Bash`, `PostToolUse.Bash`, `Stop`, `SessionEnd`, `SubagentStart`,
  `PreToolUse.Edit.subagent`, `SubagentStop`; `codex-cli-0.177.4`: `SessionStart`, `UserPromptSubmit`,
  `PreToolUse.apply_patch.update`, `PostToolUse.apply_patch.update`, `PreToolUse.apply_patch.add`,
  `PreToolUse.apply_patch.denied`, `PreToolUse.Bash`, `PostToolUse.Bash`, `Stop`, `SessionEnd`; plus the seven Windows
  payloads of the Windows research under `claude-code-windows-<version>/`).
- **Expected outputs:** beside each fixture, `<name>.event.json` (the canonical event the parser must produce, with
  `repo` stubbed from a fixture repository) and, for events with answers, `<name>.answer.<decision>.json` (the exact
  stdout the renderer must print for a given `HookAnswer`).
- **Tests:** a parametrized parser test per fixture (parse, compare with `.event.json`), a renderer test per answer
  file, a detection test (each fixture's host must be detected from its own payload and environment, and
  cross-host payloads must not be misdetected), an unknown-shape test (random key removal yields `unknown`, never a
  crash), a Windows path test (`C:\…`, `c:/…`, `n:\…`, `\\?\C:\…` all normalize), a latency test (hook entry to
  network call under 100 ms), and a fixture replay in CI on macOS, Windows and Linux.
- **New host versions:** a version is supported only after its fixtures are recorded and pass; the CLI's
  `SUPPORTED_HOSTS` table lists them, and an unlisted newer version runs with the closest older parser and reports
  its shape when parsing fails. A weekly CI job installs the latest Claude Code and Codex in a scratch home, captures
  the events with a capture hook, and opens a task when a fixture differs.
- **Missing fixtures to capture** (research "could not verify"): Codex `*** Delete File:` and `*** Move to:` patches
  and relative paths, Codex SubagentStart and SubagentStop, Claude Code PostToolUse `additionalContext` and
  PreToolUse allow-with-reason reaching the model.

## Changelog

### 2026-12-25: what a logout needs, a token and a device

- **Clarified:** a logout needs no person confirmation: every token revokes itself at once, and the device token
  revokes the device it is bound to at once; a session or connector token revokes no device. Same-user code that
  reads the device token can log the laptop out, as it could log out each token it reads one by one
  ([person confirmations](#cli-commands-of-plans-the-board-projects-and-teams)).

### 2026-12-25: a token an agent holds revokes no device, its own included

- **Changed:** a session or connector token's `revokeDevice` of the device it is bound to answers 403
  `person-required` too: a session token's device is the person's laptop, and revoking it would end her device
  token and her other sessions there, which `revokeToken` already refuses that token. Only the device token revokes
  its own device at once, a logout of that device
  ([person confirmations](#cli-commands-of-plans-the-board-projects-and-teams)).

### 2026-12-25: only the person revokes another of the member's devices

- **Changed:** `revokeDevice` of a device other than the one the calling credential is bound to takes a person
  confirmation from the device token, and a token an agent holds (a session, connector or delegated token) answers
  403 `person-required`; every credential still revokes the device it is bound to at once, a logout of that device
  ([person confirmations](#cli-commands-of-plans-the-board-projects-and-teams)).

### 2026-12-25: only the person grants and revokes delegations and the member's other tokens

- **Changed:** `createDelegation`, `revokeDelegation` and `revokeToken` of a token other than the calling one take a
  person confirmation from the device CLI, and a token an agent holds (a session, connector or delegated token)
  answers 403 `person-required` (a delegated or service token's `createDelegation` stays 403 `forbidden`: only a
  member delegates); a logout still revokes the calling token at once
  ([person confirmations](#cli-commands-of-plans-the-board-projects-and-teams)).

### 2026-12-25: the first source is the oldest binding; what a start with no source answers

- **Changed:** "the first one `listBindings` lists" is the project's oldest live binding: `listBindings` declares the
  order it answers in, by when each binding was bound, then by id, instead of by path prefix (D1150). A start in a
  project with no source answers `coordinated: true` with nothing checking its edit intents; a replay's buffered start
  counts only for a session the replay starts or resumes; the token, service account and delegation rows say which
  command prints a secret ([Endpoints](#endpoints),
  [the outage buffer and replay](#fail-open-fail-closed-the-outage-buffer-and-replay),
  [CLI commands](#cli-commands-of-plans-the-board-projects-and-teams)).

### 2026-12-25: a start that names only its project works in its first source

- **Changed:** a `SessionStartRequest` that names a project and neither a place nor a repository remote works in the
  project's first bound source, as `baton_session` already did, so an SDK program's edits there are checked against
  the claims instead of allowed with no text (D1141, [Endpoints](#endpoints)).

### 2026-12-25: every session start counts active time

- **Changed:** every `startSession` counts to its session's active time at the session's renewal, a hook's
  `session.start` and the CLI's own start included, as `baton_session`'s start already did; a replay's buffered
  `start` counts at its `client.time` under the rules of the other replayed events.

### 2026-12-25: a device's replays are bounded to 10,000 events a day

- **Changed:** `POST /v1/replay` enforces its 10,000 events per device per day, on the UTC day of database time and
  for every replica: a call whose starts and new events take the day past it answers 429 `rate-limited` with
  `Retry-After` until midnight UTC and records none of them.

### 2026-12-25: a replayed event buffered in a pause counts to the project

- **Changed:** a replayed event counts to the session's activity only when that activity has been running since no
  later than its `client.time`, its last start or resume; one buffered while the activity was paused counts to the
  session's project, though the activity resumed before the replay arrived.

### 2026-12-25: a replayed event counts only within its session's life

- **Changed:** a replayed event whose `client.time` falls before its session's start (for a session the replay
  created, before the start its device buffered) or after its end adds no active time.

### 2026-12-25: hook events and replayed events count active time

- **Changed:** each hook event counts to its session's active time at its server time, in the activity, item and
  step the session runs then (R36.1); each replayed event but `session.end` counts at its `client.time`, never later
  than the replay's arrival; one with no time, or older than the 7-day replay bound, adds none.

### 2026-12-25: pushed commits marked as pushed

- **Changed:** a commit only a push brought is recorded with `session_resolution: pushed`, in the commit kind's
  second version (`baton:result-kind/commit@2`, the first version plus `pushed`), and every new commit result
  follows that version. Reports tell a pushed commit by that marker, so an empty first commit a hook recorded
  outside any session stays its member's work; a first-version commit result with a pushed commit's old shape still
  counts as pushed. A member's standup leaves pushed commits out before it reads at most 5,000 results, so a first
  push of 5,000 commits or more no longer hides the member's own work.
- **Fixed:** a push or a `commit.done` sent with a session token records a commit of no session: the token's session
  no longer stands in for one the hook did not find.

### 2026-12-25: Codex cloud tasks on the connector token

- **Added:** a Codex cloud task's session: its setup script runs `baton session start --host codex` under
  `BATON_TOKEN`, a cloud session on the member's own "cloud · Codex cloud" device. The CLI keeps the session token
  in `cloud-session.json`, and `baton check`, the CLI's other commands and the git hooks send it, never the connector
  token; a command whose kept session is over starts it again (R38.8, AC-267).
- **Changed:** a `checkPaths` that answers as a cloud session warns and never denies, as its edit intents do. A
  `postGitEvent` on a connector token runs on the member's cloud device for the host its `session_hint` names, with
  trust `cloud_reported`; before, it acted as an MCP connector on the connector's device.

### 2026-12-25: cloud sessions on the connector token

- **Added:** `host.cloud`, and how a cloud session starts on the member's connector token: trust `cloud_reported`,
  advise only, the member's cloud device, git hooks that still enforce (R38.8, D30, AC-163). Before this, a connector
  token at the hook routes was an MCP connector, and nothing said how a cloud hook authenticates.

### 2026-12-24: a new run's calibration on the command line

- **Added:** `baton run start` and `baton playbook start` print the run's calibration, which the start's answer now
  carries (`Run.calibration`, R28.9, AC-109, [ADR 0057](../docs/adr/0057-run-calibration-journal-coverage-agent-notices-and-v1-capacity.md)).

### 2026-12-24: a session in a prefix-bound repository finds its project

- **Added:** `repo.path` on a `session.start` event and in `SessionStartRequest.repo`: the session's working
  directory relative to the repository root, a wire path, never an absolute one, omitted at the root. With it,
  `startSession` gives the session the project whose path-prefix binding covers that directory (R2.3), as
  `resolveProject` does for a path; without it, only a binding of the whole repository counts, as before. The server
  neither stores nor journals it. Before this, a Claude Code or Codex session in a repository bound only by path
  prefixes got no project and answered `coordinated: false`. A session at the root of such a repository still gets no
  project from it.

### 2026-12-24: a prefix-bound repository's commits

- **Changed:** a git event finds its source from `repo.remote` whatever the source's bindings, path prefixes
  included (R2.3). The hint is compared with that source, and a resolved session gives the event its project.
  Without a session, each path belongs to the project whose binding covers it, and `commit.done` records one
  unattributed result per such project, naming only its paths (D950). Every check tests each path under its own
  project's policy; a path no binding covers, or in a project the caller may not see, answers `not_coordinated`
  alone (D949). `coordinated: false` now means only a remote baton does not coordinate. Before this, a repository
  bound only by prefixes found no source, so its own session's hint was ignored, an enforce `commit.intent` passed
  another member's exclusive claim, `commit.done` recorded nothing, and the CLI stopped checking the checkout.
- **Changed:** the CLI sends `held_tokens` only from the cache of the session its hint names, and the server reads
  them only when the hint resolves `named`. Before this, an ignored hint's tokens came back as released claims.

### 2026-12-24: only baton names a commit's author

- **Changed:** `recordResult` and `baton_result_record` refuse `details.author` (422 `validation`), as they refuse
  `session_resolution` and `session_candidates`: a commit's author is the member whose verified email matches the
  `author_email_sha256` of the `commit.done` the post-commit hook sends, or null. Before this, a caller reporting a
  commit could name any member as its author.

### 2026-12-24: a session hint never moves a commit to another source

- **Changed:** a git event's `session_hint.session` counts only when the hinted session's source is the commit's own
  source, found from `repo.remote`. Otherwise baton ignores the hint, and the event resolves on its own source's
  sessions (`only_live`, `ambiguous` or `none`). A commit whose remote is bound to no project records nothing,
  whatever the hint (R2.4, R13.4). Before this, a hint naming the member's session in another repository recorded
  the commit, and checked its claims, in that session's source and project.

### 2026-12-24: an unnamed commit with two live sessions is ambiguous

- **Added:** a commit result's `details.session_resolution` (`named`, `only_live`, `ambiguous`, `none`) and
  `details.session_candidates`, the live sessions of the committing member on this device on the commit's source and
  branch when the commit is ambiguous (R13.4, AC-46). Both are set by baton only; `recordResult` and
  `baton_result_record` refuse them. An ambiguous commit stays unattributed (R13.7).
- **Clarified:** a candidate has the commit's source as well as its branch, as "Session resolution" already said.

### 2026-12-24: an imported lesson's prevention kind

- **Changed:** a recalled lesson in `lessons` may carry `prevention` null, for an imported lesson whose prevention
  is a kind with no text; it then carries `prevention_kind` and `prevention_ref`, which the answer's text shows
  through `sanitize_inline()` (D223, D228).

### 2026-12-24: three reads of the present take no `--as-of`

- **Changed:** `baton inbox`, `baton project overview` and `baton team show` take no `--as-of`, since `listInbox`,
  `reportProjectOverview` and `reportTeam` lost `AsOf` (the inbox keeps no history, D832; both reports are views of
  the present, D833); the flag answers exit 2 from argparse, as on `baton plan distribute`.

### 2026-12-24: a stored session token past its 12 hours

- **Added:** "Timeouts and budgets" says what the CLI does when a stored session token past its 12 hours answers 401
  `token-expired`: the heartbeat and the session end go on with the device token, a hook event starts the session
  again only when it sent that token, and a 4xx answer to that start is a refusal, never an outage.

### 2026-12-24: a repository that overrides baton's Codex table

- **Added:** `baton doctor` warns when the working repository's `.codex/config.toml` overrides
  `[mcp_servers.baton]`.

### 2026-12-24: `BATON_TOKEN` goes only where `BATON_URL` names

- **Changed:** origin binding (C-DX-03) says no argument stands in for `BATON_URL`: `baton mcp-headers --url` with
  `BATON_TOKEN` set and `BATON_URL` empty prints `{}` instead of sending the token to the `--url` server (D745,
  [packaging.md](packaging.md)).

### 2026-12-24: the Codex header helper names its server

- **Changed:** `baton hooks install --codex` writes `mcp-headers --host codex --url <origin>/mcp`, the table's own
  `url`, and the helper serves only that server; `baton doctor` reports a helper without `--url` or with another
  one, and `--repair` rewrites it for the table's `url`; a table at another signed-in server than the default is
  correct; `baton login` and `baton logout` say what happens to Codex's table (D741, [packaging.md](packaging.md)).

### 2026-12-24: the Codex header helper names its host

- **Changed:** `baton hooks install --codex` writes `mcp-headers --host codex` as the helper, so the helper starts a
  `codex` session; `baton doctor` reports a table without the argument (D728, [packaging.md](packaging.md)).

### 2026-12-23: replayed sessions, the heartbeat's host, the briefing read

- **Changed:** a replay that creates a session keeps the start's `client.time` as its outage start, between 7 days
  before the replay and its start, for every call of the replay (D456, D643).
- **Added:** which process the heartbeat watches; a later read of the briefing journals nothing (D628); the briefing
  lists at most 3 other live sessions (D649).

### 2026-12-22: one limit for the session-start text

- **Changed:** a `session.start` answer's whole text, the session handle and the line on what is checked included,
  is the briefing's 2,000 characters; every other answer keeps 1,200. The fixed lines are never cut, and the
  sections are cut in a fixed order that keeps the handoffs and the overlapping claims (D330,
  [ADR 0051](../docs/adr/0051-refused-sign-ins-emulated-issuers-the-requirement-start-lock-changes-and-the-session-start-text.md)).

### 2026-12-22: Codex hooks and MCP server from the CLI

- **Changed:** Codex gets its hooks and its MCP server only from `baton hooks install --codex`, which writes the user
  `hooks.json` entries and a `[mcp_servers.baton]` table at the login origin; the Codex plugin no longer ships either
  (D312, [ADR 0050](../docs/adr/0050-codex-setup-sdk-sessions-confirmed-approvals-and-run-versions.md)).

### 2026-12-21: person confirmations and places

- **Added:** [person confirmations](#cli-commands-of-plans-the-board-projects-and-teams) for the device CLI's
  person-only writes: the CLI opens the console page, waits for the person's answer and sends the request again with
  `X-Baton-Confirmation`; exit code 2 when the person declines or does not answer in time (D169, ADR 0047).
- **Changed:** the heartbeat body in [Endpoints](#endpoints) sends `place`; `branch` is deprecated there.

### 2026-12-21: plans, the board, projects and teams from the CLI

- **Added:** [CLI commands of plans, the board, projects and teams](#cli-commands-of-plans-the-board-projects-and-teams)
  (ADR 0044, ADR 0045), none of them buffered while baton is unreachable (R54.9).
- **Changed:** a session's place is a source and a part of it: `HookEvent.repo` stays for git sessions, and the
  session start and heartbeat send `place` (ADR 0044 decision 11).

### 2026-12-21: sources, corpus entries and capabilities from the CLI

- **Added:** `baton source`, `baton corpus` and `baton agent set` (D113,
  [ADR 0042](../docs/adr/0042-role-scoped-writes-self-service-and-version-usage.md)), so a member without the console's
  forms binds sources, adds corpus entries and sets an agent's capabilities.

### 2026-12-21: baton watch and the multipurpose commands

- **Added:** [baton watch](#baton-watch) (ADR 0039) with its local state, and the
  [CLI commands of the multipurpose work](#cli-commands-of-the-multipurpose-work), with `--as-of` on every read.

### 2026-12-21: threat model, compliance and implementer review

- **Added:** `HookEvent.unknown_keys` (at most 200 key names of at most 100 characters, only with `host.kind`
  `unknown`), which the server journals as `hook.unknown_payload` (DevEx engineer).
- **Fixed:** the replay batch names the device by `install_id_hash`, as `openapi.yaml` does, not `device_install`;
  its limit is 500 events per call across its sessions.
- **Added:** the launcher path rule: `baton hooks install` writes absolute launcher paths, the plugins' static hook
  files keep the bare `baton` (C-DX-01, TM-10).
- **Added:** origin binding of credentials (C-DX-03), the payload allowlist (C-DX-07), the local state's Windows
  persistence and user-only permissions, and the admin token.
- **Changed:** answer text uses `frame()` and `sanitize_inline()` as the overview defines them; recalled lessons of
  other members only when shared (D47).
- **Changed:** the commit author email hash is input only; the commit result records a member id or null (G-3).
- **Added:** a retried session start revokes the session token issued under its key and returns a new one (D54).
