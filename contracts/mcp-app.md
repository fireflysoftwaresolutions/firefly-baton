# The MCP App live board

The interactive panel baton renders inside Claude (chat, Desktop, Cowork) and ChatGPT (R38.9 to R38.15, D25, D29).
Decisions: [ADR 0010](../docs/adr/0010-mcp-server-sessions-and-mcp-app.md), [ADR 0018](../docs/adr/0018-console-and-mcp-app-build.md).
Implementers: Frontend engineer (Trinity) builds it (`mcp-app` step); AI engineer (Rama-Kandra) serves it.

## Resource

| Field | Value |
| --- | --- |
| URI | `ui://baton/board` |
| MIME | `text/html;profile=mcp-app` (MCP Apps 2026-01-26) |
| Linked from | `baton_status` (`_meta.ui.resourceUri`, and `openai/outputTemplate` for ChatGPT) |
| Data tools | `baton_board` (app-only: `_meta.ui.visibility: ["app"]`); `baton_inbox` (visible to the model and the app) for the reader's open step approvals |
| Content security policy | `_meta.ui.csp`: no `connectDomains`, no `resourceDomains`: the file is self-contained and talks only through the host bridge |
| Size | one HTML file with inlined JavaScript, CSS and fonts, at most 250 KB gzipped (CI check) |

## What it shows (R38.9)

1. The project's live board: people, their agents and sessions (state, device or connector, place: a source
   and its part, current activity, latest status block), and the claims they hold (mode with text and icon, never
   color alone; lease end as a time and "in 8 min").
2. The reader's own conflicts: each with the holder, reason (as plain text with its author), lease end, queue length
   and the options.
3. Handoffs waiting for the reader, with their context sections.
4. Step approvals waiting for the reader (D115, D117): one line each in Needs you, linking to the console's inbox;
   the board has no Approve button, and a chat agent approves with `baton_step_approve`, which the host confirms
   (ADR 0043).
5. The time of the last update; "paused" while the host hides the frame (D29).

## Data flow

```text
host renders ui://baton/board ──▶ app: ui/initialize (host context: theme, locale, display mode)
app ──▶ host: tools/call baton_board {project, since: <cursor>}  every 10 s while visible, and after each action
host ──▶ baton /mcp (the user's OAuth token) ──▶ BoardSnapshot {cursor, changed, sessions, claims, my_conflicts, my_pending_handoffs}
app ──▶ host: tools/call baton_inbox {kind: approval, done: false}  on first load and every 60 s while visible
app ──▶ host: tools/call baton_handoff_respond | baton_release | baton_request_handoff   (the host asks the user to confirm)
```

- The app never calls the network itself and holds no token: every read and action is a host-mediated tool call,
  authorized as the signed-in member, recorded with agent `mcp:<host>` and device `connector` (R38.11).
- Visibility: the app stops its timer on `visibilitychange` to hidden and on the host's display-mode change to
  hidden; it resumes with one immediate call.
- `changed: false` answers keep the rendered state; the app re-renders only what changed.

## Actions (R38.11)

| Action | Tool | Confirmation |
| --- | --- | --- |
| Accept or decline a handoff (decline asks for a reason of 10+ characters); accept offers "Give the claims to" with the reader's live sessions in the project, the latest coding session first, and says when none is live that the claims wait for the next one and when they lapse | `baton_handoff_respond` (`claims_session`) | host confirmation (write) |
| Release one's own claim | `baton_release` | host confirmation |
| Ask a holder for a handoff | `baton_request_handoff` | host confirmation |

Each follows the API's rules (R7, R35); errors come back as tool errors with the problem, shown in place.

## Text and safety (R38.14)

- Other people's text (reasons, notes, status blocks, handoff context) is rendered as text nodes, never as markup;
  bidirectional text is isolated (`dir="auto"`, `<bdi>`); control characters are removed by the server.
- Text the app passes back to the model (`ui/message` or follow-up prompts) is framed as R6.3 requires.
- No `eval`, no inline event handlers, no external origins; the inlined script carries the host-required nonce.

## Accessibility and theme (R38.15)

WCAG 2.2 AA inside the frame: keyboard reachable actions with visible focus, 24 by 24 px targets, contrast 4.5:1,
states by text and icon, a polite live region that announces at most once every 10 seconds ("3 claims changed"),
reduced motion respected. Light or dark from the host context, with the Firefly tokens of `baton-ui`.

## Hosts without MCP Apps (R38.12)

`baton_status` always returns the same content as text within the limits of R6.2 and R29.4, so a host that does not
render the app loses nothing but the interactivity.

## Tests

Component tests in the Angular workspace; a bridge test harness that plays the host side (initialize, tool calls,
visibility changes); an axe scan of the rendered states; a size check; and the real-surface release check in Claude
and ChatGPT (R38.16).

## Changelog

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
