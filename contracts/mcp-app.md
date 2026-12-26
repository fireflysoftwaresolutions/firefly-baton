# The MCP App live board

The interactive panel baton renders inside Claude (chat, Desktop, Cowork) and ChatGPT (R38.9 to R38.15, D25, D29).
Decisions: [ADR 0010](../docs/adr/0010-mcp-server-sessions-and-mcp-app.md), [ADR 0018](../docs/adr/0018-console-and-mcp-app-build.md).
Implementers: Frontend engineer (Trinity) builds it (`mcp-app` step); AI engineer (Rama-Kandra) serves it.

The live board is not the work board: `baton_work_board` and the REST `Board` and `BoardLimits` schemas are the
work board of items (R57); the definitions this page adds carry the `LiveBoard` prefix so the two never share a
name.

## Resource

| Field | Value |
| --- | --- |
| URI | `ui://baton/board` |
| MIME | `text/html;profile=mcp-app` (MCP Apps 2026-01-26) |
| Linked from | `baton_status` (`_meta.ui.resourceUri`, and `openai/outputTemplate` for ChatGPT) |
| Data tools | `baton_board` (app-only: `_meta.ui.visibility: ["app"]`); `baton_inbox` (visible to the model and the app) for the reader's open step approvals |
| Content security policy | `_meta.ui.csp`: no `connectDomains`, no `resourceDomains`: the file is self-contained and talks only through the host bridge. The host builds the policy (`script-src 'self' 'unsafe-inline'`, `font-src 'self'` plus declared domains); MCP Apps 2026-01-26 defines no nonce |
| Size | one HTML file with inlined JavaScript, CSS and fonts, at most 250 KB gzipped (CI check) |

## What it shows (R38.9)

1. The project's live board: people, their agents and sessions (state, device or connector, place: a source
   and its part, current activity, latest status block), and the claims they hold (mode with text and icon, never
   color alone; lease end as a time and "in 8 min").
2. The reader's own conflicts: each with the holder, reason (as plain text with its author), lease end, queue length
   and the options.
3. Who waits on the reader: the reader's claims someone waits for, with the open handoff request about each when
   there is one.
4. Handoffs waiting for the reader, with their context sections and the titles of the work items they carry.
5. Step approvals waiting for the reader (D115, D117): one line each in Needs you, with the marks of the step's
   results as chips, linking to the console's inbox; the board has no Approve button, and a chat agent approves with
   `baton_step_approve`, which the host confirms (ADR 0043).
6. The time of the last update; "paused" while the host hides the frame (D29).

## Data flow

```text
host renders ui://baton/board ──▶ app: ui/initialize (host context: theme, locale, display mode)
host ──▶ app: the baton_status answer that rendered the board (StatusResult, with this chat's session and notices)
app ──▶ host: tools/call baton_board {project, since: <cursor>}  every 10 s while visible, and after each action
host ──▶ baton /mcp (the user's OAuth token) ──▶ BoardSnapshot (below)
app ──▶ host: tools/call baton_inbox {kind: approval, done: false}  on first load and every 60 s while visible
app ──▶ host: tools/call baton_handoff_respond | baton_handoff | baton_answer | baton_release | baton_request_handoff
              (the host asks the user to confirm)
```

- The app never calls the network itself and holds no token: every read and action is a host-mediated tool call,
  authorized as the signed-in member, recorded with agent `mcp:<host>` and device `connector` (R38.11).
- `baton_board` renews no session: it never runs `TouchSession`, also when a `session` argument is given. The board's
  timer is not the member using the chat, so an open board never keeps a chat's claims alive (R38.7, ADR 0040).
  Actions do carry this chat's session and renew it, as every tool call a member makes does.
- Visibility: the app stops its timer on `visibilitychange` to hidden and on the host's display-mode change to
  hidden; it resumes with one immediate call.
- `changed: false` answers keep the rendered state; the app re-renders only what changed.

## The snapshot

`baton_board`'s structured content is `BoardSnapshot` (`contracts/mcp-tools.json`), with every authored text in its
frame, and its `_meta` gives those texts as written ([Text and safety](#text-and-safety-r3814)). It is the only source
of what the board shows besides the `baton_status` answer that rendered it and `baton_inbox`; the board parses no
text part and assumes no default.

| Field | Type | Server rule (what fills it) |
| --- | --- | --- |
| `project` | `{id, key, name}` or null | The project the call names or the caller's session is in (`getProject`); null when there is none |
| `reader` | `LiveBoardReader` | Who is looking, from the call's principal (`getMe`), never from a session: `member` (null for a service account), `organization` `{id, name}`, `time_zone` (the member's IANA zone, else `UTC`) and `first_time` (below) |
| `console_url` | string, `format: uri` | The deployment's public URL without a trailing slash, the address the text fallback's last line gives; the only address the board opens, through the host's open-link request |
| `limits` | `LiveBoardHoldLimits` | From the project's effective policy (`getProjectPolicy`), or the organization's defaults (`getPolicyDefaults`) when `project` is null: `lease_minutes` (a session's lease; a chat's git-path claims), `connector_claim_lease_minutes` (a chat's claims that are not git paths, ADR 0040) and `max_hold_minutes` (how long parked claims wait, R35.13) |
| `generated_at`, `cursor`, `changed`, `refresh_seconds` | as before | `cursor` is the journal head the snapshot includes at least; `changed` is false when it equals `since` |
| `sessions`, `claims` | `Session[]`, `Claim[]` | The project's live sessions, a direct session only by the rule of `getPresence` (D726), and its granted and waiting claims |
| `run_steps` | map of session id to `RunStepRef` | The step a row names (R16.24, D547), by the rule of `WhoReport.sessions[].run_step`: a running step of a run of this project that the session runs and that is given to its agent, one of its lanes or its person, the lowest-numbered when it runs more than one, and only when the reader may see the run. A session with no such step has no key. `run.goal` is `AuthoredText`, in its frame like every authored text of the snapshot; the board shows it as written, from `_meta` ([Text and safety](#text-and-safety-r3814)). Optional until the server fills it |
| `my_conflicts` | `Conflict[]` | The granted claims of others that a waiting claim of the reader's member conflicts with, once each, across all of the reader's sessions in the project |
| `my_waits` | `LiveBoardWait[]` | One per waiting claim of the reader's member in the project: `claim` (in `claims`) and `blocked_by`, the ids of the `my_conflicts` claims it conflicts with (the same `conflicts_with` test, so the board never matches patterns itself) |
| `waiting_for_me` | `LiveBoardWaiter[]` | One per granted claim of the reader's member in the project that a waiting claim conflicts with or that an eligible handoff request is about: `claim`; `first_waiter`, the conflicting waiting claim with the lowest `queue_position`, then the earliest `requested_at` (in `claims`), or null; `request`, the newest request of kind `handoff` received by the reader with subject `claim:<claim>`, created at or after the claim's `granted_at`, in state `open` or `answered`, or null; `since`, the earlier of the waiter's `requested_at` and the request's creation. Oldest `since` first, at most 20 |
| `my_pending_handoffs` | `Handoff[]` | The handoffs waiting for the reader in the project |
| `handoff_items` | `LiveBoardItemTitle[]` | The work items the pending handoffs name, each once: at most 5 per handoff and 50 in all, in handoff order, read in one batch; an item the reader may not read, or that no longer exists, is left out entirely, and the board shows its id |

`first_time` is true while the reader's member has never held or waited for a claim in the organization, in any
state and any project, and has no session on a device other than a connector. It reads only the caller's own
records, so it says nothing about other projects or members. It is false for a service account.

Size: the structured content stays within 64 KiB (ADR 0038). The fixed fields (`project`, `reader`, `console_url`,
`limits` and the four scalars) take under 2 KiB; the lists are cut from their ends by the status tool's `fit`, the
longest first: `sessions`, `claims`, `my_conflicts`, `my_waits`, `waiting_for_me`, `my_pending_handoffs` and
`handoff_items`. Cutting a session from `sessions` removes its key from `run_steps`. `fit` measures the structured
content as it is sent, each authored text in its frame in `text` and in `framed`, which a note of many lines makes
longer than the note as written. The texts as written in `_meta` are not structured content and are not counted.

Text part: `baton_board`'s text stays the counts line it is ("Board at position …: N live sessions, M claims") plus
"N things wait for you" when `my_conflicts`, `waiting_for_me` or `my_pending_handoffs` hold any; it names no person,
title or path and quotes no note, so nothing in it needs a frame (ADR 0026).

### What the board reads from elsewhere

| What the board shows | Where it comes from |
| --- | --- |
| This chat (**You · this chat**) | `StatusResult.session` of the `baton_status` answer that rendered the board |
| "You got `src/a.py` at 10:12 while this chat was quiet." | `StatusResult.notices` of kind `granted_from_queue` in that answer: `ref` is the claim (`clm_`), `created_at` the grant. Shown once, before Who works here; `baton_board` takes no notice, so the agent's next tool answer still hears of later grants (R38.7) |
| Approval cards and their mark chips | `baton_inbox` `{kind: approval, done: false}`: `InboxItem.marks` of an approval item whose ref is a run step, computed at read time as `Step.marks` (R37.9, R44.4, R44.5) |
| "Claude connectors are off for Acme. Ask an admin of Acme; the console lists them." (or the admins' names, or Acme's own text) | The `surface-disabled` problem: `organization` `{id, name}` and `contact` `{setting, admins, text}`, as the organization's `surface_contact` says (D521): `nobody` (the default), `admins` (at most 3 active admins' display names, by name), or `text`; only once the token resolves to an active member of that organization whom the sign-in window does not suspend; never a member id or an email; a refused, unknown or service token's problem keeps its shape without them |

## Actions (R38.11)

| Action | Tool | Confirmation |
| --- | --- | --- |
| Accept or decline a handoff (decline asks for a reason of 10+ characters); accept offers "Give the claims to" with the reader's live sessions in the project, the latest coding session first, and says when none is live that the claims wait for the next one and when they lapse (`limits.max_hold_minutes`) | `baton_handoff_respond` `accept` (`claims_session`) or `decline` | host confirmation (write) |
| Hand it over (someone waits for the reader's claim) | `baton_handoff` with `receiver` the waiter's member and `claims` that claim | host confirmation |
| Not yet (only on a waiter card with an open `request`) | `baton_answer` with `request` and `text` (1 to 2,000 characters, the board's field prefilled with the reader's own words) | host confirmation; the request becomes `answered`, the waiter keeps their place in the queue, and the card folds to one line while the same `request` is answered |
| Wait (on a conflict card) | none: the reader's waiting claim (`my_waits`) already is the wait; the card says the reader's place in line and folds | none |
| Release one's own claim | `baton_release` | host confirmation |
| Ask a holder for a handoff | `baton_request_handoff` | host confirmation |
| Open a handoff's context (Show all) | none: it expands in place. The board never calls `baton_handoff_respond` `acknowledge`; Seen comes from the console, the CLI or the reader's agent | none |

A waiter card without a `request` has no Not yet: nothing in baton waits for an answer, and the board never says it
told anyone. Each action follows the API's rules (R7, R35); errors come back as tool errors with the problem, shown
in place.

## Text and safety (R38.14)

- Other people's text (reasons, notes, status blocks, handoff context, request notes, work item titles) is rendered
  as text nodes, never as markup; bidirectional text is isolated (`dir="auto"`, `<bdi>`); control characters are
  removed by the server.
- A request's note in `waiting_for_me` is `AuthoredText` with its author and its `frame()` form, at most 2,000
  characters as `baton_request_handoff` accepts it.
- `baton_board` is the board's own tool (`_meta.ui.visibility: ["app"]`), but a host without MCP Apps can call it
  too and hand its structured content and text part to the model. Its structured content therefore frames every
  `AuthoredText` of the snapshot (a request's note and its answer, a claim's reason, a handoff's context, a run's
  goal) as every MCP answer does, its `text` and `framed` alike ([mcp.md](mcp.md#answers)), and its text part
  names nobody and quotes no note (the preceding Text part). The texts as written are only in the answer's `_meta`,
  which hosts do not give the model: `io.firefly.baton/as_written` maps the JSON Pointer (RFC 6901) of each such
  `text` in the structured content (`/waiting_for_me/0/request/text/text`) to the text as written, and is `{}` when
  the snapshot has none. Before it shows the snapshot, the board puts each text back where its pointer names a
  string of the structured content, and ignores a pointer that names nothing else; it shows people the `text`, as
  text nodes like every other, and never a frame (D1073).
- Text the app passes back to the model (`ui/message` or follow-up prompts) is framed as R6.3 requires.
- No `eval`, no inline event handlers, no external origins. The inlined script needs no nonce: the host's policy
  allows inline script (MCP Apps 2026-01-26).
- Fonts: the host's `font-src` is `'self'` plus declared domains, with no `data:`, so an inlined `data:` font may be
  refused; the board reads well in its fallback font stack, and the release check (R38.16) records whether Manrope
  loads in each host.

## Accessibility and theme (R38.15)

WCAG 2.2 AA inside the frame: keyboard reachable actions with visible focus, 24 by 24 px targets, contrast 4.5:1,
states by text and icon, a polite live region that announces at most once every 10 seconds ("3 claims changed"),
reduced motion respected. Light or dark from the host context, with the Firefly tokens of `baton-ui`. Times are in
`reader.time_zone`.

## Hosts without MCP Apps (R38.12)

`baton_status` always returns the same content as text within the limits of R6.2 and R29.4, so a host that does not
render the app loses nothing but the interactivity.

## Tests

Component tests in the Angular workspace; a bridge test harness that plays the host side (initialize, tool calls,
visibility changes); an axe scan of the rendered states; a size check; and the real-surface release check in Claude
and ChatGPT (R38.16). On the server, the MCP tests of `baton_board` prove each rule of [The snapshot](#the-snapshot):
the fields and their sources, the 64 KiB fit of the content as sent with long notes, that it renews no session,
that titles of items the reader may not read are left out, that `first_time` ignores other members' records, that
every `AuthoredText.text` carries its frame and no text as written reaches the structured content or the text part,
that `_meta` gives each text as written by its pointer, and that `surface-disabled` carries `contact` only for an
active member, as the organization's setting says. Component tests prove the board shows each text as written from
`_meta`, never its frame, and puts nothing where a pointer names no string of the answer.

## Changelog

### 2026-12-25: the snapshot's texts as written in `_meta`

- **Changed:** a host without MCP Apps can call `baton_board` and hand its answer to the model, so its structured
  content frames every `AuthoredText` again, and the texts as written move to the answer's `_meta`
  (`io.firefly.baton/as_written`, by JSON Pointer), which hosts do not give the model. The board puts them back
  before it shows the snapshot, and the 64 KiB fit measures the content as sent (D1073).

### 2026-12-25: the snapshot's authored text as written

- **Fixed:** this page said the snapshot carries each `AuthoredText.text` in its frame and the board strips it;
  the server keeps each text as written, with its frame in `framed`, and the board shows the `text` as it is.
  It now says so, and that the model reads the board's text part, which quotes no note, and `baton_status`,
  which frames every authored text (D1071).

### 2026-12-24: the snapshot's authored text framed

- **Changed:** `baton_board`'s snapshot carries each `AuthoredText.text` in its frame, like every other MCP answer,
  and the board shows people the text without the frame (D945). Before this, the snapshot kept each `text` as
  written for the board, and hosts that show structured content to the model passed it on raw.

### 2026-12-24: when a direct session is someone working

- **Changed:** `sessions` lists a direct session (the person herself) only by `getPresence`'s rule: while it holds a
  claim, runs a step, or has written in the organization's idle window; a console that only reads, or a lock alone,
  does not list it (D726).

### 2026-12-23: the run step on a row

- **Added:** `BoardSnapshot.run_steps`, a map from session id to `RunStepRef`, optional for now, so a row reads
  **Fact check, step 6 of 8** as the console's Live view does (R16.24, D547). `Session` stays unchanged: a session's
  step depends on the project and on what the reader may see, so it belongs to the board's answer, not to the session.

### 2026-12-23: whom a switched-off surface names

- **Changed:** the `surface-disabled` problem's `admins` (member references) becomes `contact`
  `{setting, admins: [{display_name}], text}`, as the organization's `surface_contact` setting says, nobody by
  default (D521). The board says "Ask an admin of Acme; the console lists them." unless the organization names
  admins or sets a text, and reads no member id.

### 2026-12-22: what the snapshot carries

- **Added:** `project.name`, `reader`, `console_url`, `limits`, `my_waits`, `waiting_for_me` and `handoff_items` to
  `BoardSnapshot`; `InboxItem.marks` for step approvals; `organization` and `admins` on the `surface-disabled`
  problem. The board stops reading the project's name and the console's address from `baton_status`'s text and
  assuming the default hold limits.
- **Added:** Hand it over (`baton_handoff`) and Not yet (`baton_answer` on the open handoff request) to the actions.
- **Changed:** Wait calls nothing, because the waiting claim is the wait; opening a handoff's context calls nothing,
  so the host shows no prompt for reading.
- **Changed:** `baton_board` renews no session.
- **Removed:** the host nonce: MCP Apps 2026-01-26 has none.

### 2026-12-21: approvals through a confirmed tool

- **Changed:** a chat agent approves a step with `baton_step_approve`, not `baton_answer` (ADR 0043).

### 2026-12-21: step approvals on the board

- **Added:** `baton_inbox` as the board's second read, every 60 seconds while visible, for the reader's open step
  approvals in Needs you (D115, D117,
  [ADR 0042](../docs/adr/0042-role-scoped-writes-self-service-and-version-usage.md)).

### 2026-12-21: where accepted claims go

- **Changed:** accepting a handoff on the board names the session that gets the claims (`claims_session`) and says
  when they would wait for the reader's next session and lapse (D63, D65, D66,
  [ADR 0029](../docs/adr/0029-parked-claims-after-an-accepted-handoff.md)).
