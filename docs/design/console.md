# The baton console: screens, states, and copy

This is the design of the v1 console, screen by screen, for the Frontend engineer (Trinity) to build in
`console/projects/console` and `console/projects/baton-ui`. Each screen starts from the task of the person who opens
it, says what they see first, how it is laid out at desktop and phone widths, every state with its copy, and how it
works with a keyboard and a screen reader. The clickable prototypes in [`prototypes/`](prototypes/) show each
screen in its states; open [`prototypes/index.html`](prototypes/index.html).

The board inside Claude and ChatGPT has its own document: [mcp-app.md](mcp-app.md).

Sources: the requirements v3 (R16 narrowed to the v1 screens, R25, R37, R38, R40, NFR-11, NFR-12, NFR-13), the
Product owner's review, [ADR 0018](../adr/0018-console-and-mcp-app-build.md),
[`contracts/openapi.yaml`](../../contracts/openapi.yaml), [`contracts/events.md`](../../contracts/events.md) and the
identity in [`brand/`](../../brand/README.md). Fixture people throughout: the organization Acme, the project
Payments (`acme/payments`), Ana Ruiz and Ben Okafor (members), Lea Park (lead of the Payments team, and an
organization admin in the prototypes), Omar Haddad (admin), Ida Novak (auditor), Cara Lind (Ledger team), and
`ana@old-mac`, a placeholder the devkit import made for a name it could not match. Every screen shows the same moment,
10:42:05 on Monday, December 21, 2026, with one set of facts: 4 people and 6 live sessions in Payments, 7 claims,
and Ana Ruiz's pending handoff of Refunds API to Lea Park.

## Contents

- [Who opens the console, and for what](#who-opens-the-console-and-for-what)
- [Principles](#principles)
- [Information architecture](#information-architecture)
- [The shell](#the-shell)
- [Shared parts](#shared-parts)
- [Screens](#screens)
  - [Live board](#live-board)
  - [Session sheet and End a session](#session-sheet-and-end-a-session)
  - [Claims map and Break a claim](#claims-map-and-break-a-claim)
  - [Trace explorer](#trace-explorer)
  - [Project overview and handoff note](#project-overview-and-handoff-note)
  - [Work items](#work-items)
  - [Work item](#work-item)
  - [Plans](#plans)
  - [Lessons to confirm](#lessons-to-confirm)
  - [Inbox](#inbox)
  - [Project policy](#project-policy)
  - [Members and Remove a member](#members-and-remove-a-member)
  - [Devices, tokens, and connectors](#devices-tokens-and-connectors)
  - [Data requests](#data-requests)
  - [Sign in](#sign-in)
  - [Approve a device](#approve-a-device)
- [Errors: one sentence per problem type](#errors-one-sentence-per-problem-type)
- [Responsive rules](#responsive-rules)
- [Accessibility](#accessibility)
- [For the Frontend engineer](#for-the-frontend-engineer)
- [Decisions taken in this design](#decisions-taken-in-this-design)

## Who opens the console, and for what

The console is read-mostly in v1 (R16). People change their work through their agents, the CLI and MCP; they open
the console to see the whole picture and to do the few things only a person should do.

| Person | Opens it to | Screens |
| --- | --- | --- |
| Team lead (Lea) | See who and which agents work on what now; free a stuck resource; read a handoff; approve a result | Board, claims map, inbox, item, policy |
| Member (Ana, Ben) | Answer what waits for them; accept a handoff at the start of the day; see who holds a path before claiming it; read an item or a plan; revoke a lost laptop; connect Claude | Inbox, board, claims map, item, plans, devices |
| Organization admin (Omar) | End a stuck session; revoke a device or a token; remove a member; answer a data request | Board, devices, members, data requests |
| Auditor (Ida) | Trace a commit or a requirement to the people, agents and sessions behind it; change nothing | Trace, project, items, plans |

The one question each screen answers is written at the top of its section. If a screen cannot answer its question
in five seconds, its design is wrong.

## Principles

1. **The answer comes first.** Every screen opens with one sentence that answers its question, written by the
   console from the data: "4 people and 6 agent sessions work in Payments. Ben's agent waits for a path Ana holds."
   Every count in an answer is the count of what the screen lists under it.
   Details follow, and open in a sheet on the right instead of a new page.
2. **Amber is the baton.** Amber marks the current holder of an exclusive claim and the one primary action of a
   screen, nothing else (brand rule). A person scanning the board finds who holds what by finding amber.
3. **A state is a word, an icon, and a border.** Every state chip shows its label, its icon from
   [`brand/icons/`](../../brand/icons/) and its border style. Color helps; it never carries the meaning alone.
4. **Live, but calm.** Changes arrive within a second (NFR-2) and change in place, without moving the reader's
   focus or scroll. Screen readers hear one summary at most every 10 seconds ("3 claims changed").
5. **Every action says what it does.** Buttons are named by their result ("Break claim", "Accept handoff",
   never "Submit" or "OK"). Each consequential action shows, before it runs, who it affects and what changes for
   them, and asks for the reason the API needs.
6. **Metadata only, and never a ranking of people.** The console shows what sessions report: no keystrokes,
   contents or screens (R27.4). Time per person is shown only to that person, and a total over fewer than 3 people
   reads "fewer than 3 people" (R36.2). No screen sorts people by output.
7. **Other people's words are quoted, with their author.** Reasons, notes, status blocks, comments, and handoff
   context render as plain text with the author's name, never as markup (ADR 0018), with right-to-left text
   isolated.

## Information architecture

### Navigation

The sidebar has three groups, in the order of a working day. The project group follows the project switcher in the
header; everything else is organization-wide.

| Group | Item | Route | Icon (`tokens.icons.ui`) | Who sees it |
| --- | --- | --- | --- | --- |
| Now | Board | `/board` | `board` (radio) | everyone |
| Now | Inbox, with the count of open items | `/inbox` | `inbox` | everyone |
| Project | Overview | `/p/:project` | `project` | everyone who can see the project |
| Project | Claims map | `/p/:project/claims` | `claimsMap` | same |
| Project | Work items | `/p/:project/items`, an item at `/items/:id` | `items` | same |
| Project | Plans | `/p/:project/plans`, a plan at `/plans/:id` | `plans` | same |
| Project | Trace | `/trace?from=:ref` | `trace` | same; auditors everywhere |
| Project | Lessons | `/p/:project/lessons` | `lessons` (lightbulb) | same (read); contributors and maintainers confirm (R29.10) |
| Project | Policy | `/p/:project/policy` | `policy` | everyone (read); maintainers and admins change it |
| Organization | Members | `/members` | `members` | admins (others: their own team's list, read-only) |
| Organization | Devices and connectors | `/devices` | `devices` | everyone (their own); admins see all |
| Organization | Data requests | `/data-requests` | `dataRequests` | everyone (their own); admins see all |
| — | Sign in | `/sign-in` | — | signed out |
| — | Approve a device | `/device?code=:userCode` | — | signed in, from the CLI's link |

Project keys are part of the URL (`/p/acme/payments/claims`), so a link copied from the console or the CLI opens the
same view. Filters are query parameters (`/board?team=payments&person=me`), so a filtered board can be shared.

Not in the v1 console (R16.6, R16.4): editing items, board views with drag, report and accounting screens,
invitations, teams, retention, integrations, and turning surfaces on or off. Where a person would look for one, the
screen says how to do it today, with the command to copy: "To change this item, run `baton task edit T-ihu5cyodam75`
or ask your agent."

### Scope and the project switcher

The header's project switcher sets the project of the Project group and the default filter of the board. It lists
the projects the reader can see with their status chip, the reader's own projects first, and has a filter field.
"All projects" is the board's default for organization admins and auditors; everyone else opens on their team's
first active project, and the console remembers the last one per browser.

### What each role sees

The console hides actions the reader cannot take and says why where the absence would confuse: the claims map shows
"Only maintainers of Payments and admins can break claims" in the claim's sheet instead of a missing button. The
server decides; the console only follows `GET /v1/me` and the project role. A refused action (403) still shows the
error copy below, because rights can change while a page is open.

## The shell

```text
┌──────────────────────────────────────────────────────────────────────────────────────────┐
│ [firefly | baton]  [acme/payments ▾]      [ Search items, plans, notes   / ]  ● Live  [Inbox 3] [LP ▾] │  56 px
├───────────────┬──────────────────────────────────────────────────────────────────────────┤
│ Now           │                                                                          │
│  Board        │   page title                                       page actions          │
│  Inbox      3 │   one-sentence answer                                                    │
│ Payments      │   ──────────────────────────────────────────────────────────────────     │
│  Overview     │   content                                                     ┌─sheet─┐  │
│  Claims map   │                                                               │ detail│  │
│  Work items   │                                                               │       │  │
│  Plans        │                                                               └───────┘  │
│  Trace        │                                                                          │
│  Lessons      │                                                                          │
│  Policy       │                                                                          │
│ Acme          │                                                                          │
│  Members      │                                                                          │
│  Devices      │                                                                          │
│  Data requests│                                                                          │
└───────────────┴──────────────────────────────────────────────────────────────────────────┘
  248 px            content max 1600 px, gutter 32 px; sheet 440 px over the content
```

- **Header (56 px):** the compact lockup (`brand/logos/firefly-baton-compact-*.svg`) links to the board; the project
  switcher; search (opens with `/`, searches items, comments, notes, plans and lessons the reader may see, R25.7;
  its results panel is under [Search results](#search-results)); the live status; the inbox button with its open count; the
  person menu (name and organization role, theme Light, Dark or System, keyboard shortcuts, Sign out).
- **Live status** (one place for the whole console, `GET /v1/stream`):

  | State | Shows | Screen reader (polite, once) |
  | --- | --- | --- |
  | Live | `radio` icon, "Live" | — |
  | Reconnecting | `reconnecting` icon, "Reconnecting…", and the time of the last event under the page answer: "Showing what baton knew at 10:41:52." | "Live updates paused. Reconnecting." |
  | Reloading | "Catching up…" while the page reloads after more than 2 hours of missed events (`stream.reload`) | "Catching up with the latest changes." |
  | Offline | `offline` icon, "Offline", with a banner: "You are offline. The page shows what baton knew at 10:41:52 and updates when you are back." | "You are offline." |
  | Read-only | Banner: "baton is read-only right now. You can look around; claims, handoffs and breaks wait until it is back." (503 `unavailable` on a write) | Announced with the banner |

- **Sidebar (248 px, 64 px collapsed):** three groups with headings ("Now", the project's name, the organization's
  name). The current item has `aria-current="page"`, the `--selected` background and a semibold label; no side bar
  or amber (amber stays for holders). Collapsing keeps icons with tooltips and accessible names.
- **Phone (below 760 px):** the sidebar becomes a menu button in the header that opens it as a sheet from the left;
  the header keeps the mark, the project switcher (as an icon button with the project name as its label), search
  as an icon button, the inbox button and the person menu. The live status moves under the page answer as one line.
- **Sheets:** details open in a side sheet on the right (440 px; full screen below 760 px). From 1100 px up it is a
  non-modal `<dialog>` opened with `show()`, and the content area gives up the sheet's width while it is open
  (`margin-right: 440px`), so nothing focusable sits under it (WCAG 2.4.11). Below 1100 px there is no room beside
  the content, so the sheet opens with `showModal()` and the page behind is inert. Either way it has a visible
  close button and `Esc`. The URL gains the record (`/board?session=ses_…`) so a sheet can be
  linked and the browser's back closes it. Focus moves to the sheet's heading and returns to the row that opened it.
- **Dialogs:** consequential actions open a native modal `<dialog>` (`command="show-modal"` or `showModal()`, with
  no `role` or `aria-modal` added): a question as the `h1` title (`aria-labelledby`), the consequences as a short
  list, the reason field the API needs, then the action button named by its result and a "Keep …" or "Cancel"
  button. `autofocus` goes on the reason field, or on the safe button when there is no field. The page behind
  does not scroll (`overscroll-behavior: contain` on the dialog and its backdrop).
- **Toasts:** one at a time, bottom right (bottom center on phones), 6 seconds, paused on hover and focus, with an
  action when one makes sense ("Claim broken. Ben Okafor holds `src/api/users.py` now."). The person a toast names
  is computed from each waiter's own request, never from the claim that ended. Announced politely; errors are never only a toast.
- **Session expiry (WCAG 2.2.1):** two minutes before the console session ends, a dialog: "Your session ends in 2
  minutes. Stay signed in to keep working." with "Stay signed in" and "Sign out". When it ends: the sign-in page
  with "You were signed out after 12 hours. Sign in again to go back to Claims map." and the same route after
  sign-in.
- **Keyboard shortcuts:** `/` search, `g b` board, `g i` inbox, `g c` claims map, `g w` work items, `g t` trace,
  `?` the list, `Esc` closes the top sheet or dialog. They work only when focus is not in a field, and the person
  menu has "Keyboard shortcuts: on | off" (WCAG 2.1.4).

## Shared parts

These live in `baton-ui` so the console and the MCP App show the same states with the same words.

### State chip

`[icon] Label` in `--type-caption`, `--<group>-<state>-ink` on `-bg` with a 1 px border in `-edge` (3 px double for
double, dashed and dotted as the token says), radius `--radius-xs`, 16 px icon. Expired claims strike through the
label. The chip is text: a screen reader reads "Exclusive", never a color. Where a chip stands for a column
("State"), the column header names it.

### Claim bar, the baton

The one memorable element of the console. A claim shows as a pill (`--radius-pill`, 24 px tall, 20 px dense)
that holds the mode icon and the pattern in the monospace face: the baton itself. Its fill is the mode's `solid`
token (amber for exclusive, with its gold `edge` always drawn in the light theme), its outline the mode's border
style (dashed and unfilled for intent), and its text the mode's `on-solid` color. After the pill, in `--muted`
text, come the mode's name, the holder's first name when the row is not already the holder's, the lease, and the
queue: "Exclusive · until 10:52 (in 10 min) · 1 waiting". Pill and text are one button, so the whole line opens
the claim. When less than 2 minutes are left the lease text reads "lapses in 1 min" in `--warning-ink` with the
`warning` icon.

```text
 (🔒 src/ledger/export.py) Exclusive · until 10:55 (in 13 min)          ← amber pill, gold edge
 (🔒 src/api/**) Exclusive · in a handoff to Lea Park until 02:00 · 1 waiting
 (👥 docs/architecture.md) Shared · 2 holders · until 11:05             ← slate pill
 (✎ src/billing/) Intent · Ben · until 11:30                            ← dashed outline, no fill
 (⏳ src/api/users.py) Waiting · 1st · since 10:20                       ← violet pill
 (🤝 src/api/**) Parked for Lea Park · until 18:42 · 1 waiting          ← violet dashed outline, no fill
```

Accessible name of the button: "src/api/**, exclusive, held by Ana Ruiz, in a handoff to Lea Park until 02:00, 1
waiting".

- **A claim in a pending handoff** follows the handoff, not its holder's heartbeats (R35.5): its lease text reads
  "in a handoff to Lea Park until 02:00" ("to you" for the receiver), and it no longer lapses with the session.
- **A parked claim** (R35.13) waits, with no token, for the next coding session of the person who accepted a handoff
  while none of their coding sessions was live. It uses the `parked` claim tokens (`handshake` icon, violet dashed
  outline, no fill): "Parked for Lea Park · until 18:42 · 1 waiting". It blocks others as a granted claim of its mode,
  and waiters keep their places. Its sheet says "Parked for Lea Park until her next session in Payments, until
  18:42", when it ends ("Payments' maximum hold counted from the acceptance"), and who gets it then.
On a handoff, the pill moves to its new holder's row in 320 ms (`--motion-slow`); with reduced motion it changes in
place (`tokens.motion.handoff`). The lease left is never drawn as a meter: the time in words is enough, and a
meter on a colored pill cannot keep its contrast.

### Who did it: the attribution line

Every record names its chain in one line, most human first: **Ana Ruiz** · Claude Code on ana-mbp · session
started 09:58. Variants:

| Case | Line |
| --- | --- |
| Local device | Ana Ruiz · Claude Code on ana-mbp |
| Connector (R38.6) | Ana Ruiz · Claude (connector) |
| Cloud session | Ben Okafor · Claude Code on the web (cloud) |
| A person directly | Lea Park · in the console |
| Service account on behalf of | forge, for Ana Ruiz |
| Your other session (R6.4) | Your other session · Codex on ana-mbp, started 10:02 |
| Erased member (R9.10) | Former member 7 |
| Self-approval in a one-member organization (R33.8) | Ana Ruiz · self-approved (one-member organization) |

The device kind shows its icon (`deviceLocal`, `deviceCloud`, `deviceConnector`). The trust of a journal entry is a
chip after the line when the reader needs it (trace, item changelog): Verified hook, Cloud runner, Self-reported,
Replayed.

### Authored text

Another person's text is a block with the author and time above it: "**Ana Ruiz** wrote at 10:02" and the text
below in `--type-reading` for long text (handoff context, notes) or `--type-body` for short (reasons, status
blocks). Rendered as text nodes only, `dir="auto"` on the block and `<bdi>` around names, line breaks kept, links
not made clickable (they are someone else's words). Long text folds after 6 lines with "Show all" (a button with
`aria-expanded`).

### Times

Absolute in the reader's time zone, then relative: "until 10:52 (in 10 min)", "since 10:02 (40 min ago)". Older than
today: "Dec 19, 16:40". Over a year: "Dec 19, 2025". Every time has a `<time datetime>` and a title with the full
date, time and zone ("Monday, December 21, 2026, 10:52 CET"). Tabular numbers for times, counts, and fencing tokens.

### Where accepted claims go

Accepting a handoff in the inbox or on the chat board names the session that gets the carried claims (D63, D66,
R35.12). The accept shows "Give the claims to" as a radio group of the reader's live sessions in the handoff's
project, coding sessions first, the latest active coding session preselected:

```text
Give the claims to
 (•) Claude Code on lea-mbp · active now
     Your latest coding session in Payments, on feat/export-paging.
 ( ) Claude (connector) · a chat, active 2 min ago
     A chat cannot edit files. Its claims end 10 minutes after its last call to baton.
When you accept, Claude Code on lea-mbp holds src/api/** and docs/refunds.md with new tokens, you become the
assignee of Refunds API, and you own its run. Ben Okafor keeps waiting for src/api/users.py, now behind you.
```

- **The outcome line** under the choices follows the choice and names each waiter who stays behind the claims, from
  the waiter's own request ("Ben Okafor keeps waiting for `src/api/users.py`, now behind you.").
- **A chat is never preselected** (D71). Picked, its outcome line says when its claims would end: "When you accept,
  your Claude chat holds them while you use it. They end 10 minutes after the chat's last call to baton, at 10:50
  unless you use it again, and then Ben Okafor gets `src/api/users.py`." (R38.7).
- **No coding session live** (D65, R35.13): the first choice is "Your next coding session in Payments", preselected,
  and the line reads: "baton parks `src/api/**` and `docs/refunds.md` for you: others see them as parked for you and
  wait behind them. Your next coding session in Payments adopts them with new tokens. If none starts by 18:42
  (Payments' maximum hold of 8 hours), they expire and Ben Okafor gets `src/api/users.py`. Your inbox warns you 10
  minutes before." With no live session at all, the console shows that text in place of the choices.
- **Toasts** name where the claims went: "Accepted. Claude Code on lea-mbp holds `src/api/**` and `docs/refunds.md`
  now." or "Accepted. `src/api/**` and `docs/refunds.md` are parked for your next coding session in Payments, until
  18:42."
- **Refused** (the session ended, or belongs to another project): "Claude Code on lea-mbp ended before you accepted.
  Nothing changed; choose where the claims go again." The choices reload.
- A parked claim's owner can release it early ("Release"), and maintainers and admins can break it (R35.15).

### Fresh sign-in before actions that affect other people

Removing a member, revoking another member's device or token, approving or refusing an erasure, merging a
placeholder and approving admin rights for a terminal need a sign-in under 15 minutes old (ADR 0024, R16.9). The
console reads `Me.principal` and knows the sign-in time, so it asks at the moment of the action, never before the
reader has seen the consequences:

```text
Revoke Ana Ruiz's ana-studio?
  … the consequences and the reason, as typed …
 ┌──────────────────────────────────────────────────────────────────────────┐
 │ ⇥ Sign in again to confirm it is you                                       │
 │   baton asks for this before actions that affect other people. Your last   │
 │   sign-in was at 08:10; this needs one from the last 15 minutes. Your      │
 │   reason is kept, and you come back here.                                  │
 │                                              [Back]  [Sign in with Acme ID] │
 └──────────────────────────────────────────────────────────────────────────┘
```

- Pressing the action button (the danger button, already enabled by the reason) swaps the dialog's buttons for this
  panel; focus moves to its heading. "Back" returns to the buttons with nothing lost.
- "Sign in with Acme ID" stores the dialog's choices and reason in the session's storage, goes through
  `GET /auth/login?step_up=true`, and comes back to the same page with the same dialog open, every field as it was,
  and a line above the buttons: "Signed in again at 10:44. Your reason is kept; check it and revoke when ready." The
  action runs only when the person presses it again.
- A server answer 403 `recent-sign-in-required` (the 15 minutes passed while the dialog was open) shows the same
  panel.

### Search results

The header search opens a panel under the field as the reader types (300 ms after the last key), with the results
grouped by kind, each with its project:

```text
[ refund                                   / ]
┌───────────────────────────────────────────────────────────────┐
│ Work items (2)                                                 │
│  ☑ T-ihu5cyodam75 Refunds API · In progress · Ana Ruiz  Payments│
│  ☑ F-ihu5bb20xqpm Partial refunds · Ready               Payments│
│ Comments (1) · Handoff notes (1) · Plans (1) · Lessons (1)     │
│ 6 results. Search shows only what you may see: items,          │
│ comments, handoff notes, plans and lessons of your projects.   │
└───────────────────────────────────────────────────────────────┘
```

| State | Copy |
| --- | --- |
| Results | Groups in the order Work items, Comments, Handoff notes, Plans, Lessons; each row the title with the match marked, one line of context, the project; at most 5 a group, then "Show all 14 work items" |
| No results | "Nothing in items, comments, notes, plans or lessons you can see matches 'refnd'." and "Check the spelling, or search for an id such as `T-ihu5cyodam75`." |
| Loading | "Searching for 'refund'…" (after 300 ms; nothing before, so fast answers do not flash) |
| Error | "Search could not answer. Try again in a moment." with "Try again" |
| An id | An exact id (`T-…`, `P-…`, a commit SHA) shows its record first, under "Go to" |

The field keeps `aria-controls` on the panel (no `aria-expanded`: a search box is not a combobox, and the results
are plain links); Down moves into the results, in reading order; Esc closes the panel and returns focus to the field; the result count is announced politely. On
phones the search is an icon button that opens the same panel full screen with the field at its top.

### Command to copy

When the console cannot do something in v1, it shows the command: a monospace block with a "Copy" button
(`copy` icon and the text "Copy"). After copying: "Copied. Run it in your terminal." (announced politely).

### Empty, loading, error

- **Empty:** the page answer says what is missing ("No one is working in Payments right now"); the panel under it
  is titled by the next step ("How sessions get here"), explains in one sentence when the view fills, and gives the
  next step as a command or a link. The answer is never repeated as the panel's title. No illustration. In the
  state tables below, the bold sentence is the page answer.
- **Loading:** the page answer reads "Loading the board…"; rows show as quiet placeholders at their real height
  (no layout shift, NFR-13); after 10 seconds: "Still loading. baton answers slowly right now."
- **Error:** a banner in place of the content, `--danger` ink on its bg with the `error` icon: what failed, what
  still works, and what to do. "baton could not load the board. Your agents keep working; the board retries in 10
  seconds. Retry now".
- **Partial:** what loaded shows; the part that failed says so in place ("Claims could not load. Retry").
- **Stale:** the page answer adds "Showing what baton knew at 10:41:52" while reconnecting.
- **Permission denied:** a quiet panel: "Payments is visible to its team only. Ask Lea Park, its lead, for
  access." For an action: the action's error copy in place.

## Screens

Each screen lists the API it reads and acts on, so the Frontend engineer can wire it without guessing.

### Live board

**The question:** who and which agents work on what right now, and is anything in someone's way?
**Reader:** Lea, the team lead, in the morning and through the day; any member before they start.
**Reads:** `GET /v1/reports/who` (sessions with step and claims), `GET /v1/presence` (grouped by device), live
updates from `GET /v1/stream?project=…` (`claim.*`, `session.*`, `presence.digest`, `handoff.*`).

**First look, in order:** the answer sentence; the "Needs you" strip when something waits for the reader; the people
with their amber batons.

```text
Board                                                    Group by (Person|Device)  [Filter ▾]
4 people and 6 agent sessions work in Payments. Your Claude Code session on lea-mbp asked for
src/ledger/0043_export_cursor.sql, which Ben Okafor holds.
● Live · updated 10:42:05
┌ Needs you ───────────────────────────────────────────────────────────────────────────────────────┐
│ 🔔 Your Claude Code session on lea-mbp asked for src/ledger/0043_export_cursor.sql. Ben Okafor   │
│    holds it, as part of src/**/*.sql, until 11:10.                              [Open the claims map] │
│ 🔔 Ana Ruiz handed you "Refunds API" with 2 claims. It expires at 02:00 (in 15 h).  [Open in inbox] │
│ 🔔 Cara Lind asks you to hand over src/ledger/export.py. Due 12:00.                        [Answer] │
│ 1 more waits in your inbox: Ben Okafor's decision, due 17:00.                                       │
└────────────────────────────────────────────────────────────────────────────────────────────────────┘
Ana Ruiz  Payments                                                        2 sessions · 2 claims
  ● Active  Claude Code on ana-mbp   ⑂ feat/refunds   Write tests (step 3 of 5)   Done: split the refund handler…
      (🔒 src/api/**  Exclusive · in a handoff to you until 02:00 · 1 waiting) (✎ docs/refunds.md  Intent · in a handoff to you until 02:00)
  ○ Idle    Codex on ana-mbp          ⑂ feat/refunds   No activity for 18 min · no claims
Ben Okafor  Payments                                                      1 session · 3 claims · waiting
  ● Active  Codex on ben-xps          ⑂ feat/fees      Waiting for src/api/users.py   Done: fee table migration
      (⏳ src/api/users.py  Waiting · 1st · since 10:20) (🔒 src/**/*.sql  Exclusive · until 11:10)
      (✎ src/billing/  Intent · until 11:30) (👥 docs/architecture.md  Shared · 2 holders · until 11:05)
Lea Park (you)  Payments lead                                             2 sessions · 2 claims
  ● Active  Claude Code on lea-mbp   ⑂ feat/export-paging   Page the ledger export (step 2 of 4)
      (🔒 src/ledger/export.py  Exclusive · until 10:55 (in 13 min))
  ● Active  Claude (connector)        no branch        Reviewing refunds plan
      (👥 docs/architecture.md  Shared · 2 holders · until 11:05)
Cara Lind  Ledger                                                         1 session · 1 claim
  ◌ Stale   Claude Code on the web (cloud)  ⑂ fix/ledger-rounding  No heartbeat for 9 min
      Warnings only: no runner identity. Its claim lapses at 10:43.
      (🔒 src/ledger/rounding.py  Exclusive · ⚠ lapses in 1 min)
```

- **People rows** (group by Person, the default): the person's name (a heading, `h3`), their team, and the count
  of sessions and claims on the right. Under it, one line per session: the session state (dot or ring plus its
  label), the agent and device, the branch in monospace with the `branch` icon, the current activity or step
  ("Write tests (step 3 of 5)") or "No activity for 18 min", and the first line of the latest status block's Done, folded to one line.
  The session's claims follow as baton bars. A person with no session today is not listed, unless claims are parked
  for them: then their row reads "No live session · 2 claims parked for their next session in Payments" with the
  parked bars.
- **Group by Device** shows presence per device (R27.2): each device as the heading ("ana-mbp, Ana Ruiz's MacBook,
  2 sessions"), then the same session lines, then the device's member-bound locks.
- **The answer sentence** is computed: the count of people and sessions listed below it (never a different set),
  then the single most important fact in
  this order: a conflict that involves the reader; a waiter behind a stale holder ("Ben Okafor waits for
  src/api/users.py behind a stale session."); any waiter; a stale session; otherwise "Nothing is in anyone's way."
- **Needs you strip:** up to 3 rows from the reader's inbox that block or are blocked (pending handoffs to the
  reader, the reader's conflicts, waiters and handoff requests on the reader's claims, guided decisions): the
  reader's conflicts first, then handoffs to the reader, then the rest by what is due first, each with one link;
  beyond 3, one line "1 more waits in your inbox: …" links to the inbox. The chat board names the same conflict,
  so the two answers agree at any moment. It
  uses the violet of "waits on a person" (`--request-open-bg`, a dashed `--request-open-edge`, the `bell` icon),
  never amber. It is not shown when empty.
- **Filters:** Team, Project (follows the switcher; "All projects" for admins and auditors), Person (with "Only me").
  They are a disclosure button on phones. Applied filters show as removable chips under the answer, and the answer
  speaks of the filtered set ("1 person and 2 sessions match: Ana Ruiz in Payments.").
- **Rows open sheets:** a session line opens the [session sheet](#session-sheet-and-end-a-session); a baton bar opens
  the claim's sheet (the same as on the claims map).
- **Sort:** people with a conflict or a waiter first, then by name. Never by activity or output (principle 6).
- **Missing values** are written as words ("no branch", "no claims", "none"), never as a dash: a screen reader
  reads a dash as "em dash" and a sighted reader cannot tell a missing value from a loading one.

States:

| State | What the reader sees |
| --- | --- |
| Loading | "Loading the board…" and three placeholder people rows |
| Live (full) | As above |
| Empty: no live sessions | **No one is working in Payments right now.** Sessions appear here when an agent starts in a repository bound to Payments. To coordinate a repository, run `baton hooks install` in its folder. [Copy] · Connect Claude to see this board in your chats. [Connect Claude] |
| Empty: filters match nothing | **No sessions match these filters.** [Clear filters] |
| Empty: new organization | **Nothing to show yet.** Import your devkit handoff repository with `baton import devkit <path>`, or register a project through the API, then run `baton hooks install` in its repository. [Copy] |
| Partial | People load but claims fail: the session lines show, and in place of the bars: "Claims could not load. [Retry]" |
| Reconnecting (stale) | The live status reads "Reconnecting…", and the answer adds "Showing what baton knew at 10:41:52." Rows stay as they were; nothing is dimmed |
| Session went stale | Its line shows the Stale chip and "no heartbeat for 3 min; claims lapse at 10:50" |
| Error | "baton could not load the board. Your agents keep working; the board retries in 10 seconds. [Retry now]" |
| Permission denied | "Payments is visible to its team only. Ask Lea Park, its lead, for access." (project of visibility `team`) |
| Hooks inactive | A session whose `hooks_state` is inactive shows "hooks off: edits are not checked" in `--warning-ink` with the `warning` icon (EC-36) |
| Advise-only cloud session | "warnings only (no runner identity)" after the device (D30, `enforcement_cap: advise`) |

Keyboard and screen reader: the board is a list of people (`<section>` per person with its `h3`), each with a list
of sessions; every session line and every bar is a button in reading order. `Tab` moves through them; the filter
chips and the group switch come before the list. One polite live region (`aria-live="polite"`) announces a summary
of changes at most every 10 seconds: "Board updated: 2 claims changed, 1 session went stale." Focus never moves
when rows change; a row that disappears while focused moves focus to the next row and announces "Ana Ruiz's session
ended."

### Session sheet and End a session

**The question:** what is this session doing, and should it stop?
**Reads:** `GET /v1/sessions/{id}`, its claims (`GET /v1/claims?session=…`). **Acts:** `POST
/v1/sessions/{id}/end` with `reason: admin` and `admin_reason` (an admin ending another member's session), or
`reason: cli` (the member's own session).

Sheet content, top to bottom: the title "Claude Code on ana-mbp" with the state chip; the attribution line; Now
(project, branch, activity, the run headline and its step, lanes with their step); the latest status block as
authored text; Claims (the bars, each opening the claim); Times (started 09:58, last seen 4 s ago, the lease
renewing with heartbeats; claims in a handoff follow the handoff instead, until 02:00); Trust (Verified hook; or Self-reported for a connector); actions: "Trace this session" (link) and "End
session…" (secondary, shown to the session's own member and to admins).

End a session dialog:

```text
End Ana Ruiz's session on ana-mbp?
  Claude Code, started 09:58, active now (last seen 4 s ago)
  • Its 2 claims stay in Ana's handoff to you: they no longer depend on her session. If nobody accepts by 02:00,
    they are released and Ben Okafor, 1st waiting, gets src/api/users.py.
  • Its running activity "Split the refund handler" is marked abandoned.
  • Its progress run is kept as orphaned; Ana can carry it into a new session.
  • Ana is told in her inbox, with your reason.
  Reason (shown to Ana)  [ Laptop left at the office, session stuck since yesterday      ]  10 to 500 characters
                                                                  [Keep session]  [End session]
```

- The consequence list is computed from the session: its claims and who gets each, named from each waiter's own
  request (Ben asked for `src/api/users.py`, so the line names that path, not `src/api/**`), its activity, its run,
  and claims carried by a pending handoff, which stay with it (R35.5). A session with no handoff reads "Its 2 claims
  are released now. Ben Okafor, 1st waiting, gets `src/api/users.py`."
- For the reader's own session the reason is optional and the last line reads "Your claims are released now."
- "End session" is the danger style (`--danger-solid`; on hover it keeps that fill and gains a `--danger-ink` edge,
  never the neutral hover), disabled until the reason has 10 characters; the counter
  reads "4 more characters" below 10 and "312 left" near 500.

| State | Copy |
| --- | --- |
| Done | Toast: "Session ended. Its 2 claims stay in Ana's handoff to you." (with no handoff: "Session ended. 2 claims released; Ben Okafor holds `src/api/users.py` now.") The session line leaves the board |
| Already ended | "This session ended at 10:44 (host end hook). Nothing changed." with "Close" |
| Not allowed (403) | "Only organization admins can end another member's session." |
| Reason too short | "Write at least 10 characters, so Ana knows why." |
| baton unreachable | "baton did not answer, so the session is still live. Try again in a moment." |
| An older session of another member (admin or auditor) | The sheet asks for the reason first, as the trace explorer does ([older sessions](#trace-explorer)) |
| An older session of another member (anyone else) | In place of the sheet's content: "Ana Ruiz's sessions older than 24 hours are visible to admins and auditors only." |

### Claims map and Break a claim

**The question:** who holds what in this repository, and who waits for it?
**Reader:** a member before claiming a path; a lead freeing a stuck resource (AC-75).
**Reads:** `GET /v1/projects/{id}/claims-map` (claimed and recently touched paths, "built from claims and journaled
paths of the last 30 days", OQ-8), `GET /v1/claims/{id}`, `GET /v1/claims/{id}/queue`. **Acts:** `POST
/v1/claims/{id}/break` (`reason`, `confirm_active`), `POST /v1/claims/{id}/release` (own),
`POST /v1/requests` kind handoff ("Ask for a handoff").

```text
Claims map                                   Source [github.com/acme/payments ▾]
7 claims in Payments. 1 has someone waiting: Ben Okafor waits for src/api/users.py.
Built from claims and paths touched in the last 30 days.
[ Find a path…  src/api            ]   Show (All | Claimed | Waiting)                 [Expand all]
┌ Tree ───────────────────────────────────────────────────┬ src/api/** ────────────────────────────┐
│ ▾ src/                                    5 claims below│ (🔒 Exclusive)  held by                  │
│   ▾ api/  (🔒 Ana · Exclusive · in a handoff to you · 1 ⏳)│ Ana Ruiz · Claude Code on ana-mbp       │
│       users.py   (⏳ Ben · waits · 1st) touched 10:31   │ Reason  Ana Ruiz wrote at 10:02         │
│       refunds.py       touched 10:12 · Ana              │   "refund refactor"                     │
│       routes.py        touched 09:50 · Ben · shared by default │ Since 10:02 (40 min ago)          │
│   ▸ billing/ (✎ Ben · Intent · until 11:30)             │ Until 02:00 (in 15 h) at the latest     │
│   ▾ ledger/                              2 claims below │ Handoff  In Ana's handoff to you, sent  │
│       export.py   (🔒 Lea · Exclusive · until 10:55)    │   at 10:00. It follows the handoff, not │
│       rounding.py (🔒 Cara · ⚠ lapses in 1 min)         │   her heartbeats.                       │
│     **/*.sql  pattern (🔒 Ben · Exclusive · until 11:10)│ Fencing token 70                        │
│ ▾ docs/                                                 │ Waiting (1)                              │
│     architecture.md (👥 2 holders · Shared · Ben, Lea)  │  1. Ben Okafor · Codex on ben-xps        │
│     refunds.md (✎ Ana · Intent · in a handoff to you)   │     Exclusive on src/api/users.py, 22 min│
│ ▸ migrations/              touched yesterday            │ [Open the handoff in your inbox]        │
│                                                         │ [Break claim…]                          │
└─────────────────────────────────────────────────────────┴─────────────────────────────────────────┘
```

- **Tree:** directories first, then files, each node with its claims as baton bars, its last touch ("touched 10:31
  · Ana") and, when collapsed, the number of claims below it. When a claim's pattern equals the node's own path,
  the baton carries the holder's first name ("Ben", "3 holders") instead of repeating the path; a broader pattern
  (`src/api/**` on the `api/` node) shows the pattern. A collapsed node's children are not rendered. On phones a
  node is two rows: the name and its last touch, then its batons, aligned to the name. Patterns that
  are not plain directories (`src/**/*.sql`) show as their own nodes under the deepest literal directory, with the
  `filter` icon and the label "pattern". Exempt paths (lockfiles) are not shown as claimable; a path under an
  exempt rule shows "exempt: never claimed automatically" when found.
- **Find a path** filters the tree as you type and opens the branches that match; Enter on a match selects it.
- **The claim panel** (a sheet on narrow screens) has the holder's chain, the reason as authored text, since, until,
  maximum hold, the fencing token, the queue in order, and the actions the reader may take:
  - their own claim: "Release" (`POST …/release` with the current token; toast: "Released src/api/**. Ben Okafor
    holds it now.");
  - someone else's: "Ask Ana to hand it over" opens a small form (message, 1 to 2,000 characters, prefilled "Could
    you hand src/api/** to me when you reach a stopping point?") and sends a handoff request. A claim already in a
    handoff cannot be asked for (R35.11): the panel says "It is in Ana's handoff to Lea Park, so it cannot be asked
    for now." and, for the receiver, offers "Open the handoff in your inbox";
  - maintainers and admins: "Break claim…".
- **Parked claims** show in the tree with the parked bar, and their panel says whose next session adopts them and
  until when, who gets them then, and that an agent that edits there gets the conflict naming that person. The
  owner sees "Release"; maintainers and admins see "Break claim…".
- **Expired and ended claims** are not in the tree; the claim's sheet reached by a link says "This claim ended at
  10:44: released by Ana Ruiz." with "Trace it".

Break a claim dialog (UC-9, R7.7, EC-9):

```text
Break Ana Ruiz's claim on src/api/**?
  ⚠ Ana's session is active now (last seen 20 s ago). She may be editing these files.
  • Ana's fencing token 70 stops working at once. Payments warns on conflicts (advise), so her next edit there
    gets a warning.
  • Her files are not changed; only the claim ends.
  • Ben Okafor, 1st of 1 waiting, gets src/api/users.py right away.
  • It leaves Ana's handoff to you, which then carries only docs/refunds.md.
  • Ana is told in her inbox and at her session's next call, with your reason.
  Reason (shown to Ana and kept in the journal)
  [ Ana is out today and Ben needs the refund handler for the release.                        ]
  10 to 500 characters                                                               438 left
  [✓] Break it even though Ana's session is active
                                                                     [Keep claim]  [Break claim]
```

- The active-session warning and its checkbox appear only when the holder's session is active or idle
  (`confirm_active`); for a stale holder the first line reads "Ana's session is stale (no heartbeat for 14 min)."
- The first consequence follows the project's enforcement: in an enforce project it reads "Ana's fencing token 70
  stops working at once; her next edit there is refused." The waiter line is computed from each waiter's own request.
  A claim in a pending handoff adds the line about the handoff; breaking a parked claim reads "Lea Park's parked
  claim ends; her next session in Payments adopts nothing for it."
- "Break claim" (danger) is enabled when the reason has 10 characters and, for an active holder, the box is checked.

| State | Copy |
| --- | --- |
| Done | Toast: "Claim broken. Ben Okafor holds `src/api/users.py` now." Focus returns to the tree node, which now shows Ben's bar on `users.py`; the live region says "Claim on src/api/** broken. Ben Okafor holds src/api/users.py." |
| The claim ended meanwhile (409 `claim-no-longer-held`) | "This claim ended before you broke it: Ana released it at 10:44. Nothing was broken." |
| Not allowed (403) | "Only maintainers of Payments and organization admins can break claims." |
| Confirmation needed (409 `confirmation-required`) | "Ana's session became active. Check the box to break it anyway." The box appears, focused |
| Parked after a handoff | **6 claims in Payments. 2 are parked for Lea Park until her next session in Payments; 1 has someone waiting.** The parked bars on `api/` and `refunds.md` |
| Empty map | **No claims and no recent edits in Payments.** Paths appear here when an agent claims or edits them through baton. |
| Source has no claims, others do | "No claims in github.com/acme/payments-docs. 3 claims in github.com/acme/payments." [Show it] |
| Loading, error, permission denied, stale | As the board, with "the claims map" in the copy |
| Archived project | "Payments is archived: it keeps its history and takes no new claims." Actions are hidden |
| Large tree | The tree renders the first 200 children of a directory, then "Show 1,840 more in src/generated/" (a button) |

Keyboard and screen reader: the tree is an ARIA `tree` with `treeitem`s (roving `tabindex`): Up and Down move,
Right opens or goes to the first child, Left closes or goes to the parent, Home and End, typing a letter jumps to
the next name with it, Enter selects (opens the claim panel). The bars inside a node are listed in the node's
accessible description ("src/api, directory, 1 claim: exclusive, Ana Ruiz, in a handoff to Lea Park until 02:00, 1 waiting"); Enter on a
node with one claim opens it, with more it opens the node's claim list. Each selection updates the panel without
moving focus; `F6` moves focus between the tree and the panel. A "Claims table" switch shows the same claims as a
plain table (path, mode, holder, until, waiting), the fallback for anyone who prefers a table.

### Trace explorer

**The question:** who did this, with which agent, from which device, in which session, and why?
**Reader:** Ida the auditor; a member following a commit back to its item and plan.
**Reads:** `GET /v1/trace?from=…&direction=up|down|both&depth=1..5`, `GET /v1/journal/entries/{id}`. Any trace node
type (TraceNode `type`) can be a start.

```text
Trace
[ c3d4e5f                                    ] [Trace]   Direction (Back to the cause | Forward to results | Both)  Links to follow [3 ▾]
Try: a commit SHA, a path (src/api/users.py), an item (T-ihu5cyodam75), a requirement (P-ii8hmdz02jjq#R4.3), a session, a release tag.

Commit c3d4e5f on feat/refunds came from item T-ihu5cyodam75 "Refunds API", made by Ana Ruiz with Claude Code on
ana-mbp, and was approved by Lea Park.

  ● Commit c3d4e5f  ⑂ feat/refunds   (Approved) (Observed)                                 [Details]
    ├─ made in  Session Claude Code on ana-mbp, Dec 21, 09:58  (Verified hook)
    │        └ on behalf of  Ana Ruiz
    ├─ produced by  Activity "Split the refund handler"   (Succeeded)
    │   ├ made in  Session Claude Code on ana-mbp, Dec 21, 09:58 · shown above
    │   └ part of  Work item T-ihu5cyodam75 "Refunds API"   (In progress)
    │        └ implements  Requirement P-ii8hmdz02jjq#R4.3 "Refunds keep the original currency"
    ├─ checked by  Check pytest packages/server  (Passed) · output digest 9f2c…e1a0
    └─ approved by  Lea Park, 10:38, against 2 checks
  3 more links lie beyond the 3 followed. [Follow 2 more links]
```

- The start node is the root of an outline. Each link reads in plain words, not PROV terms:

  | Relation | Reads (back to the cause) | Reads (forward) |
  | --- | --- | --- |
  | `wasGeneratedBy` | produced by | produced |
  | `used` | used | used by |
  | `wasAssociatedWith` | made in | made |
  | `actedOnBehalfOf` | on behalf of | acted for |
  | `wasAttributedTo` | by | made |
  | `wasDerivedFrom` | replaces | replaced by |
  | `wasInformedBy` | followed | led to |
  | `baton:implements` | implements | implemented by |
  | `baton:partOf` | part of | contains |
  | `baton:checks` | checked by | checks |
  | `baton:approves` | approved by | approves |
  | `baton:decides` | decided by | decides |
  | `baton:carries` | carried by handoff | carries |
  | `baton:ranOn` | ran on | ran |
  | `baton:retracts` | withdrawn by | withdraws |

- Each node shows its type, its label, its state chip, and the source or trust chip where it has one. "Details" opens
  the journal entry in a sheet: entry type, time, the attribution line, trust, sequence number, the entry hash and
  the previous hash (monospace, with "Copy"), and "Trace from here".
- The answer sentence names the chain in one line, so the outline is the evidence, not the only telling.
- **A node reached twice shows once.** The first time it appears, it is shown with its own links; each later time
  it is one line, its type and label followed by "shown above", a link that moves focus to the first one
  (`#node-<id>`), with no subtree under it. The walk keeps the set of nodes it has shown, so a cycle (`replaces`
  pointing back) ends at "shown above" instead of looping. The order is breadth first, so the shortest link from the
  start is the one shown in full.
- **"Links to follow"** (1 to 5, default 3) sets how far the walk goes from the start; beyond it: "3 more links lie
  beyond the 3 followed. [Follow 2 more links]".
- **Older sessions of other people (D51, ADR 0025, R16.11).** When the walk reaches another member's session that
  ended more than 24 hours ago, or the reader traces from a member, an agent, a device or a session of another
  member ("Trace from here" on `Ana Ruiz`), an admin or an auditor sees a reason form in place of that node's
  label and details (`TraceNode.restricted`; the links beyond it still show): "Why do you open Ana Ruiz's older session?", a reason field (10 to 500 characters, sent as
  `X-Baton-Access-Reason`), "baton records this read and your reason in Acme's journal. Ana's sessions from the
  last 24 hours open without a reason." and "Open the session". Anyone else sees, in place of the node, "Ana Ruiz's
  sessions older than 24 hours are visible to admins and auditors only." The reason is asked once per member per
  page visit; the session sheet asks the same way. "Open the session" is a secondary button: the page's one primary
  stays "Trace".
- A node the reader cannot see (another project) shows "1 linked record in a project you cannot see", with no label.

| State | Copy |
| --- | --- |
| Start (nothing entered) | **Trace a change to the work and the people behind it.** Start from a commit, a path, an item, a requirement, a session, or a release. Examples as links: `c3d4e5f`, `src/api/users.py`, `T-ihu5cyodam75`, `P-ii8hmdz02jjq#R4.3` |
| Loading | "Tracing c3d4e5f…" with the outline's first level as placeholders |
| Not found | "No record matches c3d4e5x. baton knows commits that its git hooks saw; check the SHA or start from the item." |
| Unattributed result (R34.5) | The node shows the Unattributed chip: "No session made this commit (made outside baton). It counts against journal coverage." |
| Erased member | "Former member 7" wherever the name was |
| Imported history | Nodes carry the trust chip "Imported" text: "From the devkit import on Dec 21" |
| Replayed | Replayed chip, and in Details: "Recorded on the device during an outage and sent at 11:02. Its time is the device's." |
| Link limit | "3 more links lie beyond the 3 followed. [Follow 2 more links]" |
| Older session, admin or auditor | The reason form in place of the session's subtree, as above; after "Open the session": toast "Opened. Your read of Ana Ruiz's session is in Acme's journal, with your reason." |
| Older session, anyone else | "Ana Ruiz's sessions older than 24 hours are visible to admins and auditors only." in place of the node |
| Reason too short (422 `reason-required`) | "Write at least 10 characters, so the journal says why." |
| Error | "baton could not walk this trace. [Try again]" |
| Permission denied | "You can trace only projects you can see. c3d4e5f belongs to a project you cannot see." |

Keyboard and screen reader: the outline is a nested list (`ul` and `li`), each node a heading-free link ("Trace
from here") plus a "Details" button; the relation text comes before the node in reading order ("produced by,
Activity, Split the refund handler, succeeded"). The direction switch is a radio group; "Links to follow" a select. "shown above" is a link whose target receives
focus.

### Project overview and handoff note

**The question:** what is this project, where does it stand, and what should I know before I touch it?
**Reads:** `GET /v1/projects/{id}`, `GET /v1/projects/{id}/note` (sections with versions and the generated part),
`GET /v1/reports/project`, `GET /v1/items?project=…&bucket=now`, `GET /v1/projects/{id}/sources`.

```text
Payments · acme/payments
Overview                                                      (Active) (High priority)
Owned by the Payments team. Milestone Relay, due Jan 30 (in 40 days).
6 sessions live now · 7 claims · 1 handoff waiting   [Open the board] [Open the claims map]
┌ Latest status ── Lea Park · Claude Code on lea-mbp · 10:30 ──────────────────────────────┐
│ Done: reviewed the refund split. Check: ✓ 214 tests. Next: approve the JPY fee rounding fix.│
└───────────────────────────────────────────────────────────────────────────────────────────┘
Handoff note                                            reading measure, 576 px
  Purpose                v3 · Lea Park, Nov 30: "Narrowed to card payments"
  Current state          v12 · Ana Ruiz, today 09:40: "Refunds split landed"
  Decisions and gotchas  v8 · Ben Okafor, Dec 18
  Links                  v2
  To change a section, ask your agent to update the note, or use devkit's dev note.
Now (5)                       [All work items]
  T-ihu5cyodam75  Refunds API             (In progress) Ana Ruiz
  …
Generated from records: default branch main · 3 open pull requests · 2 worktrees · 14 open items
Sources: github.com/acme/payments (whole repository)
```

- The note sections read as a document (`--type-reading`, at the 576 px reading measure, `--layout-reading-max`),
  each with its version line: version, author, date and the reason, as authored text. Sections are anchors (`#current-state`) that agents and people can link.
- The note is read-only in the console (R16.3, R16.6); the line under it says how to change it: "To change a
  section, ask your agent to update the handoff note (baton's MCP tools), or use devkit's `dev note`."
- Project status chip uses the bucket and item hues: Active (slate solid), Paused (gray dashed), Blocked (ochre),
  Done (green), Archived (muted dotted).

| State | Copy |
| --- | --- |
| No note yet | "Payments has no handoff note yet. Ask your agent to write its purpose and current state, or import it from devkit with `baton import devkit`." |
| A section empty | "No current state written yet." under its heading |
| No latest status | "No status posted in Payments yet. Agents post one with each status block." |
| Archived | Banner: "Payments is archived (Dec 1, by Lea Park): read-only, with its journal kept." |
| Loading, error, permission denied | As the board |

### Work items

**The question:** what is open in this project, who has it, and what is blocked?
**Reads:** `GET /v1/items?project=…&bucket=…&state=…&type=…&label=…&assignee=…`, `GET /v1/labels`.

```text
Work items                        Now (5) | Next (12) | Later (31) | Done          [Filter ▾]
5 items in Now. 1 is blocked; 1 waits for review.
Type ▾  State ▾  Label ▾  Assignee ▾  [ ] Has a blocker
┌──────────────────┬────────────────────────────────────────┬──────────────┬────────────┬────────────┬──────────┐
│ Item             │ Title                                  │ State        │ Assignee   │ Lock       │ Due      │
├──────────────────┼────────────────────────────────────────┼──────────────┼────────────┼────────────┼──────────┤
│ T-ihu5cyodam75   │ Refunds API  [refunds] [api]           │ (In progress)│ Ana Ruiz   │ ⑂ feat/ref…│ Dec 23   │
│ ↳ T-ihu5d0…      │   Refund webhook retries               │ (Blocked)    │ Ben Okafor │ —          │          │
└──────────────────┴────────────────────────────────────────┴──────────────┴────────────┴────────────┴──────────┘
```

- Tabs are the buckets, each with its bucket icon (Now `target`, Next `arrow-right`, Later `calendar-clock`); "Done"
  lists done and canceled items (a view, OQ-29), newest first.
- Children show indented under their parent with the `child` icon when the parent is in the same list; a child
  whose parent is elsewhere shows "in Refunds API" under its title.
- An open blocker shows the `blocked` chip and "blocked by T-…" under the title.
- Labels are small neutral tags (`--sunken` bg, `--muted` ink, the `label` icon), never colored (amber and state
  hues are taken).
- The table is a real `<table>` with a caption ("Work items in Now, Payments"), sortable headers as buttons with
  `aria-sort`. On phones the header row is removed (not just hidden, so its buttons leave the tab order), sorting
  moves to a "Sort by" select above the list, and each row becomes a card in which every value keeps its column
  name above it.

| State | Copy |
| --- | --- |
| Empty bucket | "Nothing in Now. Items move here when someone starts them (`baton task start T-…`)." |
| No items at all | "No work items in Payments yet. Add one with `baton task add "…"` or import your devkit handoff repository with `baton import devkit`." |
| Filters match nothing | "No items match these filters. [Clear filters]" |
| Loading, error, permission denied | As the board |
| Next page | "Show 50 more" at the end (cursor pages), with the count left when known |

### Work item

**The question:** what is this item, where does it stand, and what did the work produce?
**Reads:** `GET /v1/items/{id}`, `GET /v1/items/{id}/children`, `GET /v1/items/{id}/dependencies`,
`GET /v1/items/{id}/comments`, `GET /v1/items/{id}/changelog`, `GET /v1/activities?item=…`, `GET
/v1/results?item=…`, `GET /v1/accounting/time?item=…`. **Acts:** `POST /v1/items/{id}/comments` (with mentions),
`PUT|DELETE /v1/items/{id}/watchers/me` (see [decisions](#decisions-taken-in-this-design)).

```text
Payments › Refunds API › Refund webhook retries
T-ihu5cyodam75 · Task                                    (In progress) (Now) (High)   [Watch]
Refunds API
Locked by Ana Ruiz on ⑂ feat/refunds · renews while she works on it · lapses 18:02 if no session works there
Assignee Ana Ruiz · Due Dec 23 (in 2 days) · Estimate 6 h · Spent: fewer than 3 people (your time: 1 h 20)
Labels [refunds] [api] · Initiative Refunds v2 · External github.com/acme/payments/issues/142
Blocked by  T-ihu5c2…  "Currency table migration" (Done ✓)
Children (2)  ↳ T-ihu5d0… Refund webhook retries (Blocked) · ↳ T-ihu5d1… Partial refunds (Ready)
──────── Context ────────────────────────────────────────────
Refunds are a single 900-line handler…
──────── Done when ──────────────────────────────────────────
 ☑ Refund amounts keep the original currency (P-ii8hmdz02jjq#R4.3)
 ☐ Webhook retries are idempotent
──────── Work and results ───────────────────────────────────
 Activity "Split the refund handler" (Succeeded) · Ana Ruiz · Claude Code on ana-mbp · 09:58–10:31
    Commit c3d4e5f (Approved) (Observed) · 2 checks passed · approved by Lea Park   [Trace]
──────── Comments (3) ───────────── Changelog (14) ─────────
 Ben Okafor wrote yesterday at 16:40:  rounding differs for JPY, @Ana Ruiz can you check?
 [ Comment… (use @ to mention someone)                                  ] [Comment]
```

- Hierarchy: a breadcrumb of parents (at most 5 levels, R25.2) above the id; children listed with their state.
- The lock line is in words: who, on which branch, how it renews, and when it lapses. Its owner sees "You hold the
  lock on feat/refunds."
- Time: the estimate; spent time follows the privacy rule (R36.2, EC-42): the total only when at least 3 people
  worked on it, otherwise "fewer than 3 people", and the reader's own time when they worked on it.
- Done-when criteria are a list, not form controls: `circle-check` in `--item-done-ink` for a met criterion and
  `circle` in `--muted` for an open one, each with the hidden word "Done:" or "Not done:" before its text, then "1
  of 2 done." Requirement anchors link to the plan.
- Results show their verification chip and source chip, with "Trace" to the trace explorer. A one-member
  organization's self-approval shows its label (R33.8).
- Comments: oldest first, each as authored text; mentions render as the person's name with the `mention` icon
  (resolved at write time, R25.4) and are never markup. The composer suggests members and teams after `@` as a
  listbox (combobox pattern), sends with "Comment", and keeps the draft if sending fails. Own comments have "Edit"
  and "Delete" ("Delete your comment? The text is erased; the journal keeps that a comment was deleted.").
- Changelog: a tab with each change as a line: version, time, the attribution line, the change, and the reason.
- Editing the item itself is not in v1: "To change this item, run `baton task edit T-ihu5cyodam75` or ask your
  agent." [Copy]

| State | Copy |
| --- | --- |
| Not found | "No item T-ihu5cyodam7 in your projects. Check the id; ids never change once given." |
| Closed | Done or Canceled chip in the header and "Closed Dec 20 by Lea Park: (the reason)" |
| No comments | "No comments yet. Mention someone with @ to bring them in." |
| Comment failed | "Your comment was not posted: (the problem). Your text is kept below." |
| Locked by someone else | Comments, links and watching still work (R24.4); nothing else is offered |
| Loading, error, permission denied | As the board |

### Plans

**The question:** what does this plan say, which version is approved, and what implements it?
**Reads:** `GET /v1/plans?project=…`, `GET /v1/plans/{id}`, `GET /v1/plans/{id}/revisions`, `GET
/v1/plans/{id}/anchors`.

```text
Plans                                                             Kind ▾  State ▾
┌ List ─────────────────────────┬ P-ii8hmdz02jjq ─────────────────────────────────────────────────┐
│ Refunds redesign  Spec (Draft)│ Spec · (Draft) · version 5 · sha 9a7def9e…                     │
│ Fee rounding  Bug fix (Appr.) │ Refunds redesign                                                │
│ Webhooks  Plan (Superseded)   │ Approved at version 4 by Lea Park on Dec 19. Version 5 changed  │
│                               │ the body, so it is a draft again (R26.4).                        │
│                               │ ┌ Outline ┐  body in reading width                               │
│                               │ │ Summary │  ## Requirements                                     │
│                               │ │ R4      │  R4.3 Refunds keep the original currency  [Trace R4.3]│
│                               │ │  R4.3   │  …                                                   │
│                               │ └─────────┘                                                      │
│                               │ Revisions (5)  v5 · Ana Ruiz, today: "Add partial refunds"       │
└───────────────────────────────┴──────────────────────────────────────────────────────────────────┘
```

- The body is the plan's Markdown, rendered by a safe renderer (no raw HTML, no scripts, links shown with their
  target). Prose (paragraphs, lists, headings, quotes) stays in `--type-reading` at the 576 px reading measure
  (`--layout-reading-max`, about 75 characters). Tables and code blocks may be wider, up to the content width: each
  sits in its own box that scrolls sideways (`overflow-x: auto`), a focusable region named by the table's caption or
  "Code block" (`tabindex="0"`, `role="region"`), so a keyboard can scroll it. Table cells keep one line except long
  text cells, which wrap at 18 rem; the page itself never scrolls sideways. Requirement and criterion ids (`R4.3`, `AC-12`) get an anchor and a
  "Trace R4.3" link (R26.5); kind `doc` shows none (R26.7).
- The approval line says in words what the state means; superseded plans link to the plan that replaced them.
- Revisions list each version with its author, date, reason and hash; "Show version 4" shows that body read-only.

| State | Copy |
| --- | --- |
| No plans | "No plans in Payments yet. Write one with `baton plan`, or with devkit's `dev plan new`." |
| Doc kind | "A doc has versions and no approval." under the title |
| Body changed outside a revision (R26.6) | Warning banner: "The body devkit sent does not match version 5's hash. It changed without a revision." |
| Loading, error, permission denied | As the board |

### Lessons to confirm

**The question:** which lessons reach only their author, and what happens for the team when I confirm one?
**Reader:** contributors and maintainers of the project (R29.10), after an import and when agents write lessons;
viewers and auditors read it.
**Reads:** `GET /v1/lessons?project=…&confirmed=false` (with filters by trust, author and anchor). **Acts:**
`confirmLesson` (`POST /v1/lessons/{id}/confirm`) for one, `confirmLessons` for a filtered set (D47, ADR 0026).

A lesson an agent wrote, or one the import brought from someone other than the importer, reaches only its author's
agents until a person confirms it (R29.9). Imported lessons whose author is the member who ran the import arrive
confirmed and are not listed (D67, R32.13). A placeholder's lessons reach no one until confirmed, and merging the
placeholder confirms none of them (D70).

```text
Lessons to confirm
2,403 lessons in Payments wait for confirmation: 3 written by agents and 2,400 imported from devkit. Until
confirmed, each reaches only its author's agents.
Lessons recorded in the console or the CLI, and imported lessons the importing member wrote, reach everyone without this step.
Written by (All 2,403 | Agents 3 | Imported 2,400)   [Author ▾] [Anchor ▾]
┌──────────────────────────────────────────────────────────────────────────────────────────┐
│ Ben Okafor's agent wrote · Codex on ben-xps · Dec 20, 16:12                                │
│   Run the refund tests with the ledger fixture loaded: uv run pytest packages/server -k    │
│   refunds. Without it they pass for the wrong reason.                                      │
│ (🤖 Written by an agent)  When an agent touches src/api/** or runs pytest                  │
│ Once confirmed, the agents of everyone in Payments get this lesson when they touch         │
│ src/api/** or run pytest. Until then only Ben Okafor's agents get it.     [Confirm lesson] │
├──────────────────────────────────────────────────────────────────────────────────────────┤
│ ana@old-mac wrote, imported Dec 21                                                         │
│   Load the ledger fixture before the refund tests; without it they pass for the wrong…     │
│ (⤓ Imported)  When an agent touches src/api/** or runs pytest                              │
│ Its author is a placeholder from the devkit import, so it reaches no one yet.              │
│                                   [Confirm lesson] [See all 2,400 from this import]        │
└──────────────────────────────────────────────────────────────────────────────────────────┘
```

- **Each lesson** shows its text as authored text at the reading measure, its author line (an agent's lesson names the member and the
  agent and device; an import names the author it came with and the import date), its trust as a chip (`bot`
  "Written by an agent", `download` "Imported"), and its anchors in words ("When an agent touches `src/api/**` or runs
  `pytest`"). Before the button, the consequence in one sentence, computed from the project's members and the
  anchors, and who gets it today.
- **Confirm lesson** (secondary, one per row; the screen has no amber button until a set is selected) confirms at
  once, with no dialog, because the consequence is already on the row: toast "Confirmed. The agents of everyone in
  Payments get it when they touch `src/api/**` or run `pytest`." The row leaves the list.
- **A filtered set:** with a filter that matches more than one lesson (Imported, an author, an anchor), a bar above
  the list states the set: "2,400 lessons imported on Dec 21, all by ana@old-mac, a placeholder from the devkit
  import. 1,812 anchor on paths and 588 on commands." with the primary "Confirm all 2,400…". Its dialog:

  ```text
  Confirm 2,400 imported lessons by ana@old-mac?
    • The agents of everyone in Payments (4 people) get each lesson when their work matches its anchors.
    • Each keeps its author, and the journal records you as the one who confirmed it.
    • Merging ana@old-mac into a member later changes the author they show, not their confirmation.
                                                   [Keep them waiting]  [Confirm 2,400 lessons]
  ```

  Toast: "Confirmed 2,400 lessons. The agents in Payments get them from their next call." The count is the server's
  count of the filter at the time of the dialog; if it changed, the dialog says "2,412 lessons match now (12 more
  arrived). Confirm all 2,412?" before it runs.
- **The inbox notice:** while lessons wait, each maintainer of the project has one notice, kept current: "2,403
  lessons in Payments reach only their authors until someone in Payments confirms them", linking here.

| State | Copy |
| --- | --- |
| Nothing waiting | **No lessons wait for confirmation in Payments.** Under "When lessons wait here": "Lessons an agent writes, and lessons imported from someone other than the importer, wait here until a contributor or maintainer of Payments confirms them. Until then they reach only their author's agents." |
| Read-only (viewer, auditor) | Banner: "Contributors and maintainers of Payments confirm lessons. As an auditor you can read what waits; confirming is not part of your role." No buttons |
| Already confirmed meanwhile | "Ben Okafor confirmed this at 10:40." and the row leaves the list |
| Many | 50 at a time, then "Show 50 more" with the count left |
| Loading, error | As the board; the error adds "Nothing changed: waiting lessons still reach only their authors." |

Keyboard and screen reader: the list is a list of `article`s, each labeled by its author line; the consequence is
the button's description (`aria-describedby`), so a screen reader hears what confirming does before it presses.

### Inbox

**The question:** what waits for me, and can I answer it now?
**Reader:** every member, first thing in the morning and whenever the inbox count grows.
**Reads:** `GET /v1/inbox`, the record behind each item (`/v1/handoffs/{id}`, `/v1/requests/{id}`,
`/v1/decisions/{id}`, `/v1/results/{id}`). **Acts:** handoff `acknowledge` (on open), `accept`, `decline`,
`withdraw` (sender); request `answer`, `decline`, `withdraw`; decision `decide`; result `approve`, `reject`; inbox
`take` (team assignment), `done`.

```text
Inbox                                              To you (5) | Sent by you (2) | Done
5 things wait for you. Cara Lind's request is due first, at 12:00; the handoff from Ana Ruiz expires at 02:00.
┌ Waiting for you ──────────────────────┬ Handoff from Ana Ruiz ──────────────────────────────────────┐
│ 🔔 Handoff request · Cara Lind due 12:00│ (Seen) · to you · sent today at 10:00 · expires 02:00 (in 15 h)│
│   Hand over src/ledger/export.py      │ Carries  T-ihu5cyodam75 Refunds API · src/api/**,            │
│ 🔔 Decision · Ben Okafor     due 17:00 │          docs/refunds.md · run "Refunds split"               │
│   Round JPY refunds up or down?       │ Current state  Ana Ruiz wrote at 10:00                       │
│ ➤ Handoff · Ana Ruiz     expires 02:00 │   The handler is split; tests for partial refunds are…       │
│   Refunds API, 2 claims, 1 run        │ Next steps · Decisions · Open questions · Gotchas            │
│ ✓ Approval · Ben Okafor  due tomorrow  │ Evidence  Commit c3d4e5f (Approved)                          │
│   Commit 7e8f9a0, 2 checks passed     │ Give the claims to                                           │
│ ▤ Plan approval · Ana Ruiz  due Dec 23 │  (•) Claude Code on lea-mbp · active now                     │
│   Version 5 of Refunds redesign       │  ( ) Claude (connector) · a chat, active 2 min ago           │
│ For your information                  │ When you accept, Claude Code on lea-mbp holds src/api/** and │
│ 💡 Lessons wait for confirmation       │ docs/refunds.md with new tokens, you become the assignee of  │
│ @ Ben Okafor mentioned you in T-…     │ Refunds API, and you own its run. Ben Okafor keeps waiting   │
│ ⚠ Omar Haddad broke your claim        │ for src/api/users.py, now behind you.                        │
│                                       │                             [Decline…]  [Accept handoff]     │
└───────────────────────────────────────┴──────────────────────────────────────────────────────────────┘
```

- **List:** "Waiting for you" (handoffs, guided decisions, approvals, requests, team assignments), sorted by what
  expires or is due first; then "For your information" (mentions, breaks of the reader's claims, sessions an admin
  ended, contention notices, changes not applied), newest first. Each row: kind icon and label, who, the summary,
  and the due or expiry time. The open count in the sidebar and header counts only "Waiting for you".
- **Detail** (a sheet on phones) per kind, with its actions; the primary action is amber, the rest secondary:

| Kind | Shows | Actions and their copy |
| --- | --- | --- |
| Handoff to me (R35) | State chip, sender line, expiry, what it carries (items, claims as bars, runs), the five context sections as authored text, evidence, "Give the claims to" and the outcome line ([Where accepted claims go](#where-accepted-claims-go)) | **Accept handoff** names the session picked → toast "Accepted. Claude Code on lea-mbp holds `src/api/**` and `docs/refunds.md` now." (parked: "Accepted. `src/api/**` and `docs/refunds.md` are parked for your next coding session in Payments, until 18:42.") · **Decline…** → dialog with a reason (10+ characters, required) and the computed consequences: "Ana's session is live, so `src/api/**` and `docs/refunds.md` go back to it with new tokens. Ben Okafor keeps waiting for `src/api/users.py`, behind Ana. Refunds API and its run stay with Ana." (her session not live: "…they are released, and Ben Okafor, 1st waiting, gets `src/api/users.py`."); toast "Declined. The claims went back to Ana Ruiz's session." Opening the item marks it Seen (`acknowledge`) |
| Team handoff | As above, with "To the Payments team. The first to accept takes it." | Accept; after another member accepted: "Ben Okafor accepted it at 09:12." (EC-32) |
| Handoff I sent | State and receiver | **Withdraw…** (reason optional): "Withdraw your handoff to Ben Okafor? The claims come back to your session if it is live." |
| Decision waiting for me (R37.3) | The question, options A to D with the recommended one marked "Recommended", who asks, what waits on it, due time | A radio group of the options and **Decide** → toast "Decided: B. Ben Okafor's run continues." |
| Approval of a result (R33.6) | The result with its source chip, its checks (command, outcome, digest), who produced it | Checkboxes "Approve against these checks" (all checked by default; at least one) and **Approve** · **Reject…** with a reason. A self-approval refused (`self-approval`): "You cannot approve work done on your own behalf. Ask another maintainer." |
| Request: question, review, handoff request (R37.2) | Who asks, the text, due time; for a handoff request, the claim it asks for and the reader's session that holds it | **Answer** with a text field ("Cara sees it in her inbox. The request stays open until you hand it over or decline.") · **Decline…** with a reason ("You keep `src/ledger/export.py`. Cara sees your reason in her inbox.") · for a handoff request: **Hand it over…**, the primary, opens the confirm below |
| Request: approve a plan version | The plan, its version and hash, who asks, the text, due time | The console does not approve plans in v1 (R16.3): a banner "The console does not approve plans yet. To approve version 5, run this in your terminal or ask your agent. It answers this request too." and the command to copy, `baton plan approve P-ii8hmdz02jjq --version 5` · "Read version 5" (link to the plan) · **Decline…** with a reason. No free-text Answer, which would record no approval |
| Team assignment (R37.1) | The item and the team | **Take it** → "You took T-…; the others see it as taken." |
| Notices | The fact in a sentence, with a link (lessons waiting: "2,403 lessons in Payments reach only their authors until someone in Payments confirms them") | **Mark done** |

Hand it over (a handoff that answers a handoff request; R35, R37.2):

```text
Hand src/ledger/export.py to Cara Lind?
  • Cara Lind gets src/ledger/export.py when she accepts. Your session, Claude Code on lea-mbp, keeps it until then.
  • Her session is stale now, so she sees the handoff in her inbox and when her next session starts.
  • If she does not accept by 02:42 (16 hours), the claim comes back to your session if it is live; otherwise it is released.
  Current state for Cara (optional)  [ Cursor paging is done up to page 3; the totals row still uses the old rounding. ]
                                                                    [Keep it]  [Hand it over]
```

The receiver is the asker and the handoff carries the claim the request names; the note is the handoff's current
state (up to 20,000 characters with the other sections, R35.1). Toast: "Handed over. Cara Lind gets
`src/ledger/export.py` when she accepts." The request moves to Done, answered by the handoff. If the claim is
already in another handoff (409 `carried-elsewhere`): "This claim is already in your handoff to Ben Okafor. Withdraw
that one first.", with "Open it".

| State | Copy |
| --- | --- |
| Nothing waiting | **Nothing waits for you.** Handoffs, questions, decisions and approvals addressed to you appear here. |
| Done tab empty | "Nothing marked done yet." |
| Already answered elsewhere | "You accepted this from your terminal at 09:02." and the item moves to Done |
| Expired | "This handoff expired at 02:00. Its claims went back to Ana Ruiz." (state chip Expired) |
| Approved elsewhere (plan) | "You approved version 5 from your terminal at 11:02." and the request moves to Done |
| Error | "baton could not load your inbox. Handoffs and requests still expire on time. Answer them from your terminal or your agent if this lasts. The inbox retries in 10 seconds." with "Retry now" |
| Action failed | The problem's copy in place, above the actions, the actions still there |
| Loading | As the board |

Keyboard and screen reader: the list is a `listbox`-free plain list of links (each opens the detail and updates
the URL, `/inbox/inb_…`); the detail region is labeled by its heading and receives focus on open. `j` and `k` move
to the next and previous item when shortcuts are on.

### Project policy

**The question:** what rules does this project follow, and what happens if I change one?
**Reader:** Lea, maintainer; everyone else reads it.
**Reads:** `GET /v1/projects/{id}/policy` (document, effective, overrides, version), `GET /v1/policy-defaults`,
`GET /v1/projects/{id}/policy/versions`. **Acts:** `PUT /v1/projects/{id}/policy` with the version read
(`If-Match`) and a reason.

```text
Policy                                                       version 6 · Lea Park, Dec 18
Payments warns on conflicts (advise). Claims last 10 minutes and renew with heartbeats.
┌ Enforcement ───────────────────────────────────────────────────────────────────────────┐
│ ( ) Advise: a conflict warns the agent and the edit goes ahead. (Organization default) │
│ (•) Enforce: a conflict stops the edit or the commit.                       Overridden │
├ What needs a claim ────────────────────────────────────────────────────────────────────┤
│ [✓] Paths  [✓] Work items  [✓] Named resources  [ ] Documents  [ ] Activities           │
│ [✓] Claim automatically when an agent edits   Mode for automatic claims (Exclusive ▾) │
├ Times ─────────────────────────────────────────────────────────────────────────────────┤
│ Lease time        [ 10 ] minutes   2 to 60. A claim lapses this long after the last heartbeat.
│ Maximum hold      [ 480 ] minutes  15 to 4,320. Then waiters go first.                  │
│ Wait in queue     [ 30 ] minutes …  Work item lock [ 8 ] hours … Handoff window [ 16 ] h │
├ Paths ─────────────────────────────────────────────────────────────────────────────────┤
│ Never claimed automatically (exempt)   uv.lock  package-lock.json  **/dist/**  [+ Add]  │
│ Shared by default                      CHANGELOG.md                            [+ Add]  │
├ When baton is unreachable ─────────────────────────────────────────────────────────────┤
│ (•) Keep working and warn (fail open)   ( ) Pause edits that need a claim (fail closed)│
├ Approvals ─────────────────────────────────────────────────────────────────────────────┤
│ Who may approve results. Nobody approves work done on their own behalf.                │
│ (•) Maintainers of Payments and organization admins                Organization default │
│ ( ) Any contributor of Payments                                                         │
│ [ ] Agents may approve for a person who may approve (off by default)                    │
│ One-member organizations may approve their own agents' work, labeled self-approved.     │
│ Acme has 6 members, so this does not apply.                                             │
├ Path case ─────────────────────────────────────────────────────────────────────────────┤
│ (•) Letter case does not matter: src/API/Users.py and src/api/users.py are one path. Default │
│ ( ) Letter case matters (repositories that keep paths differing only in case)          │
└────────────────────────────────────────────────────────────────────────────────────────┘
                                                          [Discard changes] [Review 2 changes]
```

- Each field shows its range, a one-line meaning, and whether it is the organization default or set for Payments
  ("Reset to the default").
- A field the reader changed shows an "Unsaved: was Advise" chip (warning ink, `warning` icon, dashed border), and
  while there are changes a status banner under the version line says "1 unsaved change. Enforcement: advise to
  enforce. Nothing changes for Payments until you save it with a reason." with the primary "Review 1 change". The
  form ends with the same summary, "Discard changes" and "Review 1 change". Nothing sticks to the bottom of the
  viewport, so no field in focus is ever under a bar (WCAG 2.4.11).
- Patterns use the claim pattern rules; an invalid pattern says so on blur: "Use literal names, * inside a name or
  ** across folders. ? [ ] { } and \ are not allowed."
- **Approvals** (R8.1, R33.6, OQ-11): who may approve results (`approvals`), whether agents may approve for a person
  who may (`agent_approvals_for`, off by default), and the one-member rule as a sentence that says whether it applies
  (`single_member_self_approval`, R33.8). **Path case** (R39.3): `path_case`, insensitive by default, with the
  consequence of choosing sensitive ("Sessions on case-insensitive file systems may then miss a conflict.").
- **Review changes** opens a dialog that starts with the computed reach, "This affects 4 people and 6 live sessions in
  Payments.", then lists each change ("Enforcement: advise → enforce"), what it changes for people
  ("Agents in Payments will be stopped, not warned, when they edit a path someone else holds."), when it applies
  ("New claims at once; existing claims at their next renewal.", R8.4), the sessions it does not change ("Cara
  Lind's cloud session has no runner identity, so it still only warns. Chat sessions edit no files."), and the
  reason field (10+ characters). Then
  **Save policy** → toast "Policy saved as version 7."
- A non-maintainer sees the same page read-only, with "Only maintainers of Payments and organization admins can
  change its policy." at the top and no fields.
- Version history: a sheet listing versions with author, date and reason, and "Show version 5" read-only.

| State | Copy |
| --- | --- |
| Changed by someone else (412 `stale-version`) | "Lea Park saved version 7 while you were editing. Review her changes, then apply yours again." with a list of her changes and "Load version 7 and keep my edits" |
| Out of range | Inline: "Lease time is 2 to 60 minutes." |
| Leaving with unsaved changes | "Leave without saving? Your 2 changes to the policy are lost." |
| Loading, error, permission denied | As the board |

### Members and Remove a member

**The question:** who is in the organization, and how do I offboard someone without losing their work?
**Reader:** Omar, the admin (others see their team's members only, read-only).
**Reads:** `GET /v1/members`, `GET /v1/teams`, `GET /v1/devices?member=…`, `GET /v1/sessions?member=…&state=live`,
`GET /v1/claims?member=…`. **Acts:** `POST /v1/members/{id}/deactivate` (`successor`, `reason`).

The list is a table: name, email, organization role, teams with their team role, devices, live sessions, state
(Active, Deactivated, Erased as "Former member 7", Placeholder from an import). No "last active" column
(principle 6). A row's menu: "Remove from Acme…" and, for import placeholders, "Merge into a member…". The answer
counts the active members the table lists: "Acme has 6 members in 2 teams. 1 placeholder from the devkit import
waits to be merged." A placeholder row shows the name the import found (`ana@old-mac`), "from the devkit import, Dec
21" and its record count.

Remove a member dialog (UC-22, AC-64):

```text
Remove Ana Ruiz from Acme?
  Her open work goes to the person you choose, as one handoff that is accepted at once.
  Successor  [ Lea Park (lead of Payments) ▾ ]
  • 2 live sessions end now, and her 2 devices and 4 tokens stop working within 5 seconds.
  • Her 2 claims move to Lea Park with new tokens, and so does the lock on Refunds API. Her pending handoff to
    Lea Park is accepted with them.
  • 3 open items assigned to Ana are assigned to Lea Park.
  • Her waiting requests and team assignments are removed.
  • Her records stay, under her name. Erasing her personal data is a separate data request.
  Reason (kept in the organization journal)  [ Left Acme on Dec 21                            ]
                                                             [Keep Ana Ruiz]  [Remove Ana Ruiz]
```

| State | Copy |
| --- | --- |
| Done | Toast: "Ana Ruiz removed. Lea Park holds her 2 claims and the lock on Refunds API." |
| Sign-in older than 15 minutes | The [fresh sign-in](#fresh-sign-in-before-actions-that-affect-other-people) panel, with the successor and the reason kept |
| Successor not allowed | "Lea Park cannot take Payments work: she is not a contributor there. Choose someone else." |
| Removing yourself | The menu item is absent; text: "Another admin removes you." |
| Not an admin | The table shows the reader's team, read-only: "The Payments team has 3 members." |

Merge into a member (R16.12, R32.3; admins only):

```text
Merge ana@old-mac into a member?
  ana@old-mac is a placeholder the devkit import made for a name it could not match to a member.
  Member  [ Ana Ruiz ▾ ]
  • 1,204 imported records, 312 items and 2,400 lessons are attributed to Ana Ruiz from now on.
  • The 2,400 lessons keep waiting in Lessons to confirm; merging confirms none of them.
  • ana@old-mac leaves this list. The journal keeps the import as it was and adds the merge, with you and your reason.
  • This cannot be undone.
  Reason (kept in the organization journal)  [                                                ]  10 to 2,000 characters
                                                         [Keep the placeholder]  [Merge into Ana Ruiz]
```

- The counts come from the merge preview (`GET` before `mergeMember`) and change with the member picked; the
  button names the member. "Merge into …" is the danger style, enabled at 10 characters of reason, and needs the
  [fresh sign-in](#fresh-sign-in-before-actions-that-affect-other-people).
- Toast: "Merged. Ana Ruiz is now named on 1,204 imported records, 312 items and 2,400 lessons." The row leaves the
  list and the answer's placeholder count drops.
- A member who already has records in the same import: "Ana Ruiz already has 40 records from this import. They are
  kept; the placeholder's records join them."

### Devices, tokens, and connectors

**The question:** which machines and chat apps act for me, and how do I cut one off?
**Reader:** every member (their own); admins (everyone's).
**Reads:** `GET /v1/devices`, `GET /v1/tokens`, `GET /v1/organization` (surface switches, read-only here), `GET
/v1/meta` (the MCP URL). **Acts:** `POST /v1/devices/{id}/revoke` (`lost`, `reason`), `POST /v1/tokens/{id}/revoke`
(`compromised`, `usable_from`, `reason`), `PATCH /v1/devices/{id}` (rename), `createConnectorToken` (D45, ADR 0024,
R16.7).

```text
Devices and connectors                                          Yours | Everyone's (admin)
You have 2 devices and no connector yet.
┌ Connect Claude ─────────────────────────────────────────────────────────────────────────┐
│ See the board and claim work from your Claude chats.                                     │
│ 1. In claude.ai or Claude Desktop, open Customize, then Connectors, then Add custom      │
│    connector.                                                                            │
│ 2. Name it baton and paste this URL:  https://baton.acme.example/mcp  [Copy]               │
│ 3. Select Connect and sign in with your Acme account.                                     │
│ 4. In a chat, ask Claude "what is on the baton board?"                                    │
│ Once added, it works in Claude on the web, the desktop app and your phone. Every Claude  │
│ plan can add it; the Free plan allows one custom connector. ChatGPT works where your     │
│ account allows custom MCP servers.                                                       │
│ ⓘ What Claude receives                                                                    │
│   Claude sends what baton shows it (names, paths, reasons, handoff notes, plans and      │
│   comments) to Anthropic under your Claude account's terms. Never file contents.         │
│ If signing in through Claude fails                                                        │
│   Connect with a baton token instead. It lasts 30 days, and you paste it into Claude once.│
│   [Use a token instead]                                                                   │
└──────────────────────────────────────────────────────────────────────────────────────────┘
  💻 lea-mbp           MacBook · macOS 15        1 live session · signed in Nov 2     [Manage]
  💻 lea-studio        Mac Studio · macOS 15     no live session · last session Dec 18 [Manage]
```

- **The steps** follow Claude's help page as verified for v1 (ADR 0023: Customize, then Connectors). The release
  check (R38.16) records whether the phone app can add a connector; until it does, step 1 names only claude.ai and
  Claude Desktop, and the line after the steps says the connector then works on the phone too.
- **What Claude receives** is stated, not denied (D44, ADR 0026): the panel and the sign-in consent text say what
  goes to Anthropic, and that file contents never do.
- **Use a token instead** (R16.7, `mcp-auth.md`, connector header tokens) opens a form in the panel:

  ```text
  Make a connector token
    Connector name  [ Claude ]  It shows in this list, next to its sessions.
    What Claude may do for you
      [✓] See the board, work items and plans          (read)
      [✓] Claim and release paths                       (claims)
      [✓] Send and answer handoffs                      (handoffs)
      [✓] Read and answer your inbox                    (inbox)
      [ ] Start and change work items                   (work)
      [ ] Write and revise plans                        (plans)
      [ ] Record results, checks and decisions          (ledger)
      [ ] Read the journal of your projects             (journal:read)
    A connector token never gets admin rights, imports or journal exports. It works only while Claude
    connectors are on for Acme.
                                                                     [Cancel]  [Make token]
  ```

  The scope names in brackets are not shown; they are the values each box sends. `admin`, `import` and
  `journal:export` are never offered. "Make token" is the primary.
- **Shown once:** the panel is replaced by the token in a box with the warning cue (`--warning-bg`, the
  `triangle-alert` icon; never amber, which stays for holders), "Copy it now. baton shows it
  once.", the token in monospace with "Copy" (which copies `Bearer`, a space and the token, ready for the header value), and
  where to paste it: "In claude.ai or Claude Desktop, open Customize, then Connectors, then Add custom connector. Name
  it baton and paste `https://baton.acme.example/mcp`. Add a request header: name `Authorization`, value `Bearer`
  and the token, as you copied it. Save, then ask Claude in a chat 'what is on the baton board?'" Then "The token
  ends on Jan 20 at 10:42, in 30 days. baton reminds you here and in your inbox 7 days before. If you lose it, revoke
  the connector and make a new token." and "I copied it". Leaving the page clears the token from the screen; it is
  never shown again.
- **The connector's row** shows how it signed in: "signed in through Claude" or "token · ends Jan 20 (in 30 days)".
  From 7 days before the end the row carries the warning chip "Token ends in 6 days" (warning ink, dashed) and a
  banner "Your connector token ends on Jan 19, in 6 days. Make a new one and paste it into Claude's connector
  settings before then. The old one keeps working until Jan 19." with "Make a new token"; the inbox has the same
  notice. After the end: the chip "Token expired", and the banner "Your baton connector token ended on Jan 19. Claude
  no longer reaches baton for you. Make a new token and paste it into Claude's connector settings." with the primary
  "Make a new token".
- **Manage** opens the device sheet: kind, platform, signed in, its tokens (kind, scopes in words, issued, expires,
  last used, never the secret), its live sessions, and actions "Rename", "Revoke a token…" per token and "Revoke this
  device…".
- Revoke a device dialog: a choice first, because it changes what the journal says (UC-21, EC-15):

  ```text
  Revoke lea-studio?
    (•) I lost it, or it was stolen. Its replays are refused, and the journal marks it lost.
    ( ) I no longer use it.
    • Every token of lea-studio stops working within 5 seconds.
    • Its live sessions end and their claims are released.
    • To use it again, sign in again with baton login.
    Reason  [ Left in a taxi on Dec 20                                  ]
                                                   [Keep device]  [Revoke lea-studio]
  ```

- **An admin revoking another member's device** ("Everyone's" tab, R16.9) names the owner and computes the
  consequences as End a session does:

  ```text
  Revoke Ana Ruiz's ana-studio?
    (•) It was lost or stolen. Its replays are refused, and the journal marks it lost.
    ( ) It is no longer used.
    • Its 2 tokens stop working within 5 seconds.
    • No session runs on it now, so no claim is released.
    • Ana is told in her inbox, with your reason. To use it again, she signs it in with baton login.
    Reason (shown to Ana and kept in the organization journal)  [ Reported stolen with her bag on Dec 20 ]
                                                   [Keep device]  [Revoke ana-studio]
  ```

  With live sessions, the second line lists each session and where its claims go, from each waiter's request: "Its
  2 live sessions end. `src/api/**` and `docs/refunds.md` stay in Ana's handoff to Lea Park." or "…are released, and
  Ben Okafor, 1st waiting, gets `src/api/users.py`." It needs the
  [fresh sign-in](#fresh-sign-in-before-actions-that-affect-other-people); toast "ana-studio revoked. Its tokens
  stop working within 5 seconds; Ana is told in her inbox."
- Revoke a token dialog adds "It may have been copied (compromised)" with "Usable since [date and time]" so the
  journal marks entries made with it in that period (EC-13). Another member's token: as above, with the owner named
  and the fresh sign-in.
- A connector is revoked the same way; the copy reads "Claude stops reaching baton for you within 5 seconds. Your
  chats keep working without baton until you connect again."

| State | Copy |
| --- | --- |
| No device yet | **No devices yet.** Sign in this machine from a terminal with `baton login`. [Copy] · or connect Claude below |
| Connector not added yet (R40) | The Connect Claude panel is open at the top, with the steps above |
| Token form, token shown once, token ends soon, token expired | As above |
| Claude connectors off, a member | "Claude connectors are off for Acme. Ask Omar Haddad or Lea Park, Acme's admins, to turn on Claude connectors. Your devices keep working." The steps are hidden. The admins are named from `GET /v1/members?role=admin`, at most three, then "or another Acme admin" |
| Claude connectors off, an admin | "Claude connectors are off for Acme. You are an Acme admin. The console does not switch surfaces in v1: from a terminal, get admin rights for an hour, then turn them on. Your devices keep working meanwhile." with the commands to copy, `baton login --admin` and `baton org surface claude-connectors on` (R16.4) |
| Connector signed in, no call yet | "Signed in Dec 20. No chat has called baton yet: ask Claude 'what is on the baton board?'" |
| Everyone's (admin) | **Acme has 7 devices and 2 connectors. 6 sessions run on them now.** A table: device, member, kind, live sessions, and "Revoke…" |
| Done | Toast: "lea-studio revoked. Its tokens stop working within 5 seconds." |
| Revoking the device you are on | Not possible here: the console is not a device; the row of the current CLI device has no special case |
| Loading, error | As the board |

### Data requests

**The question:** how do I get a copy of my data, or have it erased, and where does my request stand?
**Reader:** every member (their own); admins (everyone's, to approve erasures).
**Reads:** `GET /v1/data-requests`. **Acts:** `POST /v1/data-requests` (`kind`, `member`, `reason`), `POST
/v1/data-requests/{id}/approve` (approve or refuse with a reason), and for the member's own completed export `POST
/v1/data-requests/{id}:link` (`createDataRequestLink`) then `GET /v1/data-requests/{id}/artifact`
(`downloadDataRequestArtifact`), as D55 and ADR 0025 set.

```text
Data requests
Your data in Acme: your profile, your devices, the text you wrote, and the records of your work.
  [Download a copy of my data]  Ready within 1 hour, as JSON.
  [Ask to erase my personal data…]  An admin approves it; done within 30 days.
Your requests
  Export   (Completed)  requested Dec 20, ready Dec 20 10:42   [Download once] until Dec 21, 10:42
  Erasure  (Requested)  requested Dec 21, due Jan 20
Admin: requests to approve (1)
  Erasure for Cara Lind · requested Dec 19 · due Jan 18   [Approve…] [Refuse…]
```

- The erasure dialog says what erasure does in plain words before it is asked (R9.10, NFR-11): "Your name, email,
  sign-in identity and device names are replaced by a pseudonym such as Former member 7, and the text you wrote is
  deleted. The journal keeps its records and still verifies. This cannot be undone. Your membership ends when it
  runs." Reason optional; button "Ask to erase my data".
- The admin's approve dialog lists the member, the retention that applies ("Erasure runs after the 13-month
  retention the security purpose needs, or at once if no hold applies"), a legal hold if any ("Acme has a legal
  hold: erasure waits until it is lifted"), and "Approve erasure" or "Refuse…" with a reason. Both need the
  [fresh sign-in](#fresh-sign-in-before-actions-that-affect-other-people).
- **The export downloads once, within 24 hours (D55, ADR 0025).** "Download once" fetches a one-time link right
  before the download (`createDataRequestLink`) and streams the file with it; the console never shows, copies or
  stores the link, and the inbox notice that the export is ready carries no link. Next to the button: "until Dec
  21, 10:42 (in 23 h). Downloading deletes the copy from baton." After the download the row reads "Downloaded Dec
  20, 10:50. baton deleted its copy; ask for a new one any time." with "Ask for a new copy".
- States in chips: Requested (violet dashed), Approved (slate), Running (slate), Completed (green), Refused (gray).

| State | Copy |
| --- | --- |
| No requests | "You have not asked for your data yet." |
| Export running | "Preparing your copy. It is ready within 1 hour; you get an inbox notice." |
| Export ready | "Your copy is ready. Download it once before Dec 21, 10:42; then baton deletes it." |
| Export downloaded | "Downloaded Dec 20, 10:50. baton deleted its copy; ask for a new one any time." [Ask for a new copy] |
| Export not downloaded in time | "Your copy was not downloaded within 24 hours, so baton deleted it. Ask for a new one." [Ask for a new copy] |
| Download refused (404) | "This copy is no longer available: it was downloaded or its 24 hours passed. Ask for a new one." |
| Legal hold (409 `legal-hold`) | "Acme is under a legal hold, so erasure waits until an admin lifts it. Exports still work." |
| Loading, error | As the board |

### Sign in

**The question:** how do I get in?
**Acts:** `GET /auth/login?return_to=…` (OIDC with PKCE, server side), `GET /auth/callback`.

```text
                    [firefly | baton]
                 Sign in to Acme's baton
        [ Sign in with Acme ID ]          ← the one amber button
   baton shows who works on what. It records what sessions report: paths,
   times and outcomes, never file contents or what you type.
```

| State | Copy |
| --- | --- |
| Default | As above. The button names the identity provider from `GET /v1/meta` |
| Signing in | "Signing you in…" with the button disabled |
| Signed out after the session ended | "You were signed out after 12 hours. Sign in again to go back to Claims map." |
| Identity provider error | "Acme ID did not sign you in (access denied). Try again, or ask your admin if it keeps happening." |
| Membership not active (`membership-inactive`) | "Your membership of Acme is not active. Ask an Acme admin to reactivate it." |
| No membership | "You signed in as `ana@example.com`, who is not a member of Acme. Ask an admin for an invitation, or sign in with another account." with "Sign in with another account" |
| baton unreachable | "baton is not answering. Your agents keep working; try again in a moment." |

### Approve a device

**The question:** is this my terminal asking to sign in, and should it?
**Reader:** a member who just ran `baton login` and opened the link (UC-1). The page is the guard against a
phished code, so it shows what to compare.
**Reads:** `GET /v1/auth/device/requests/{userCode}` (DeviceApprovalView). **Acts:** `POST
/v1/auth/device/approve` (`user_code`, `approve`, `device_name`).

```text
Sign in a device?
Approve only if you just ran baton login and your terminal shows this code:
              WDJB-MJHT                  ← large, monospace, letter-spaced
  Device name  [ ana-mbp                ]   you can change it
  Platform     macOS 15 on arm64
  Requested    10:41 from Spain · expires 10:51 (in 9 min)
  Account      Ana Ruiz · Acme
                                           [Deny]  [Approve ana-mbp]
```

| State | Copy |
| --- | --- |
| No code in the link | A field: "Enter the code your terminal shows" (8 letters, the hyphen optional, case-insensitive) and "Continue" |
| Same device as before | "You signed in ana-mbp before (Nov 2). Approving gives it a new token and the old one stops working." |
| Approved | **ana-mbp is signed in.** Go back to your terminal; you can close this tab. |
| Denied | **Sign-in denied.** Nothing was signed in. If you did not run baton login, tell your admin. |
| Expired | "This code expired at 10:51. Run baton login again for a new one." |
| Wrong code | "No sign-in waits for WDJB-MJHX. Check the code in your terminal." with the field kept |
| Locked after 5 failures | "This code is locked after 5 tries. Run baton login again for a new one." |
| Already used | "This code was already used at 10:43. If that was not you, revoke the device in Devices." [Open devices] |

Admin rights for a terminal (`baton login --admin`, R16.10, ADR 0024). The same page, when the request's purpose is
`admin`:

```text
Give this terminal admin rights?
This terminal asks for admin rights for one hour. Approve only if you just ran baton login --admin and your
terminal shows this code:
              KRTN-PWQL
  Device     lea-mbp, signed in Nov 2
  Rights     Admin and read, until 11:41 (one hour). Not accepted from chats or agents' tokens.
  Requested  10:41 from Spain · expires 10:51 (in 9 min)
  Account    Lea Park · Acme admin
                                           [Deny]  [Approve admin rights]
```

| State | Copy |
| --- | --- |
| Approved | **lea-mbp has admin rights until 11:41.** Go back to your terminal. The rights end after one hour; run `baton login --admin` again when you need them. |
| Sign-in older than 15 minutes | The fresh sign-in panel in place of the buttons: "Sign in again to confirm it is you. baton asks for this before giving admin rights. Your last sign-in was at 08:10; this needs one from the last 15 minutes. You come back to this page with the same code." [Sign in with Acme ID] |
| Not an admin | **Only Acme admins can approve this.** "This terminal asks for admin rights, and you sign in as Ana Ruiz, who is not an Acme admin. Nothing was approved. If you did not run baton login --admin, tell Omar Haddad or Lea Park, Acme's admins." No approve action |
| Device not signed in | **Sign this device in first.** "Admin rights go only to a device that is already signed in. Run baton login on it, approve it, then run baton login --admin." |
| Denied, expired, wrong code, locked, already used | As for a device sign-in |

The code is read letter by letter by screen readers: the visible code is `aria-hidden`, and a visually hidden span
next to it reads "Code W D J B, M J H T" (an `aria-label` on a paragraph is not reliably announced).

## Errors: one sentence per problem type

Every API error is a problem detail with a `type` slug (`ProblemType`). The console shows the sentence below in
place, where the action was, with `role="alert"` for actions the reader just took. `detail` from the server is
added when it names something specific (a path, a holder).

| `type` | Sentence |
| --- | --- |
| `unauthorized`, `token-expired` | "Your session ended. Sign in again to continue." (opens sign-in, back to this page after) |
| `forbidden` | "You cannot do this in Payments. Ask a maintainer of Payments." |
| `not-found` | "This no longer exists, or you cannot see it." |
| `validation`, `bad-request` | The field's own message next to the field |
| `invalid-pattern`, `invalid-path` | "Use literal names, * inside a name or ** across folders. ? [ ] { } and \ are not allowed." |
| `claim-conflict` | "src/api/users.py is held by Ana Ruiz (Claude Code on ana-mbp) until 10:52." |
| `queue-full` | "50 requests already wait for this. Try again later or ask the holder directly." |
| `claim-no-longer-held` | "This claim ended before your action: Ana released it at 10:44." |
| `confirmation-required` | "Ana's session is active. Confirm to go ahead." |
| `transition-not-allowed` | "This is Accepted now, so it cannot be declined." (the state names come from `allowed`) |
| `stale-version` | "Someone changed this while you were reading. Here is the current version." |
| `reason-required` | "Write a reason of at least 10 characters." (an older session: "Write at least 10 characters, so the journal says why.") |
| `item-locked` | "Ana Ruiz holds the lock on this item; you can still comment." |
| `self-approval` | "You cannot approve work done on your own behalf. Ask another maintainer." |
| `archived-project` | "Payments is archived: it takes no new claims or changes." |
| `root-claim-needs-maintainer` | "Claiming the whole repository needs a maintainer in an enforce project." |
| `carried-elsewhere` | "This claim is already in another handoff, to Ben Okafor." (Hand it over: "This claim is already in your handoff to Ben Okafor. Withdraw that one first.") |
| `already-accepted` | "Ben Okafor accepted it at 09:12." |
| `surface-disabled` | "Claude connectors are off for Acme. Ask Omar Haddad or Lea Park, Acme's admins, to turn on Claude connectors." (an admin: the commands of Devices) |
| `recent-sign-in-required` | The [fresh sign-in](#fresh-sign-in-before-actions-that-affect-other-people) panel in the dialog, with what was typed kept |
| `rate-limited` | "Too many requests. Try again in 20 seconds." (from `Retry-After`) |
| `unavailable` | "baton is read-only right now. Your change was not saved; try again in a moment." |
| `legal-hold` | "Acme is under a legal hold, so this cannot be removed now." |
| `device-revoked` | "This device was revoked." |
| `membership-inactive` | "Your membership of Acme is not active." |
| `expired-token` (device flow) | "This code expired. Run baton login again." |
| `access-denied` (device flow) | "This sign-in was denied." |
| Any other | "baton could not do this (`<type>`). Try again; if it keeps failing, copy the details for your admin." with "Copy details" (the type, the time and the request id, never a token) |

## Responsive rules

| Width | Layout |
| --- | --- |
| 1440 and up | Sidebar open, content to 1600 px, sheets beside the content when there is room (the claims map and inbox keep their two panes) |
| 1024 to 1439 | Sidebar open, two-pane screens narrow their list to 360 px |
| 760 to 1023 | Sidebar collapsed to 64 px icons with names on hover and focus; two-pane screens become list then sheet |
| Below 760 | Sidebar as a menu sheet; the header shows the 24 px baton symbol instead of the lockup and caps the project switcher at 9.5 rem; tables become lists in which each value keeps its column name above it (`data-label`) and counts are words ("3 devices"); sheets and dialogs take the full screen; actions stay at the bottom of the sheet; page search fields (trace start, Find a path) stay; targets 44 px (`--layout-target-touch`) |
| 320 px at 400% zoom | Everything reflows in one column with no horizontal scroll (WCAG 1.4.10); long paths wrap at `/` (`overflow-wrap: anywhere` in monospace) |

Board on a phone: one card per person, session lines stack (state and agent on line one, branch and step on line
two), bars wrap. Claims map on a phone: the tree full width; selecting a claim opens its sheet; the table switch is
offered first.

## Accessibility

What NFR-12 asks, and where this design answers it:

| Need | Design |
| --- | --- |
| Keyboard for everything, focus visible and not hidden (2.4.7, 2.4.11) | Every control is a native button, link or field; the tree uses the ARIA tree pattern; focus ring 3 px `--focus` with 2 px offset; sticky header and toolbars reserve `scroll-padding-top` so a focused row is never under them |
| Contrast 4.5:1 text, 3:1 controls (1.4.3, 1.4.11) | Only role tokens from `brand/tokens.css`, all 672 pairs checked by the brand build |
| Targets 24 px, 44 px on touch (2.5.8) | Buttons 32 px tall on desktop, 44 px on coarse pointers; bar height 24 px; icon buttons 32 by 32 px |
| No drag needed (2.5.7) | v1 has no drag at all |
| Not color alone (1.4.1) | State chips: label, icon, border; bars: mode icon and text |
| Live regions calm (4.1.3) | One polite region per page, at most once every 10 s, summaries only |
| Reflow and zoom (1.4.4, 1.4.10) | Responsive rules above; 200% zoom keeps the sidebar collapsible |
| Reduced motion (2.3.3) | The handoff bar movement and sheet slides turn into instant changes |
| Timeouts (2.2.1) | Session expiry warning two minutes ahead with "Stay signed in" |
| Character shortcuts (2.1.4) | Off switch in the person menu; inactive in fields |
| Language and direction (3.1.1, EC-34) | `lang="en"` on the document; `dir="auto"` and `<bdi>` around authored text and names |
| Names and roles (4.1.2) | Every icon-only button has a name ("Close", "Copy URL"); chips are text; dialogs have `aria-labelledby` their question |
| Screen reader check | VoiceOver and NVDA on the board, claims map, trace explorer, handoff and break flows (release gate) |

## For the Frontend engineer

`baton-ui` components, each with its states as inputs, shared with the MCP App:

| Component | Inputs | Notes |
| --- | --- | --- |
| `bt-state-chip` | `group`, `state` | Label, icon and border from tokens; the label text from i18n |
| `bt-claim-bar` | a `Claim`, `showHolder` | The pill (mode icon and pattern) and the text after it (mode, holder, lease or the handoff it is in, queue); the parked state; one button with the accessible name above |
| `bt-session-line` | a `Session`, its claims | State, agent and device, branch, step, Done line, bars |
| `bt-attribution` | an `Attribution` or `HolderSummary` | Every variant of the attribution table |
| `bt-authored-text` | an `AuthoredText`, `size` | Text nodes only, `dir="auto"`, fold after 6 lines |
| `bt-time` | a time, `relative` | Absolute plus relative, `<time>`, title with zone |
| `bt-command` | the command | Monospace block with Copy and its announcement |
| `bt-empty`, `bt-problem` | title, text, action; a problem detail | The copy of this document |
| `bt-live-announcer` | change counts | One polite region, at most every 10 s |
| `bt-reason-dialog` | question, consequences, min, and max, `stepUp` | The dialog shape of break, end, revoke, remove, merge, decline; with `stepUp`, the fresh sign-in panel and the restore after it |
| `bt-session-pick` | the reader's live sessions in the project, the carried claims and their waiters | "Give the claims to", the outcome line and the parked text; shared by the inbox and the chat board |
| `bt-step-up` | the sign-in time, what to keep | The panel, `step_up=true` and the return to the same dialog with its fields |
| `bt-search-results` | the query, the results by kind | The header search panel and its states |

The prototypes in [`prototypes/`](prototypes/) are static HTML on `brand/tokens.css` and `prototypes/proto.css`,
with `prototypes/proto.js` for the shell and the state switcher (`?state=`, `?theme=`, `?open=<dialog id>`,
`?capture=1`). Serve the repository root (`python3 -m http.server --bind 127.0.0.1`) and open
`/docs/design/prototypes/index.html`. `prototypes/icons.js` inlines `brand/icons/sprite.svg` so the icons also show
from the file system; after a brand build, regenerate it with the one-line Node script in its header's place:
read the sprite, drop its comment, and write it as the argument of `document.currentScript.insertAdjacentHTML`.
The prototypes are a reference for layout, states and copy, not code to copy: build the real components in
`baton-ui`.

Icons come from `brand/icons/sprite.svg` (`<svg><use href="#i-lock"/></svg>`) or the single files; state icons are
named in `tokens.json` under each state, interface icons under `icons.ui`. Every string in this document is copy,
not placeholder: put them in the i18n catalog as written.

## Decisions taken in this design

Recorded with `dev crew ask --decision` in auto mode; the Product owner reviews them with the design.

| Decision | Taken | Why |
| --- | --- | --- |
| Comments and watching in the console's item view (D42) | Comment (with mentions), edit and delete one's own comment, and watch and unwatch | D26 puts comments, mentions and watchers in v1; R24.4 allows them on locked items; they are not item edits (R16.6 keeps those for the next release); without them a person would need the CLI to reply to a mention |
| A "Connect Claude" panel on the Devices page (D41) | Steps, the MCP URL to copy, plan notes | R40: each member adds the connector to their own account; the console is where they find the URL |
| Trace explorer as an outline, not a node-link graph (D43) | Nested list with plain-word relations | Readable by screen readers and on phones; a graph view can come next release |
| Board sorted by who is in someone's way, then by name | No activity sort | Principle 6 and R36.2: no ranking of people |
| Six console-only flows (D62) | The connector token, Lessons to confirm, the fresh sign-in, admin rights for a terminal, the history access reason, and Merge into a member | Each is the only way through for an action that accepted ADRs require (ADR 0023 to 0026) |
| Where accepted claims go (D63, D65, D66, D71) | "Give the claims to" with the latest coding session preselected; a chat can be picked, never preselected; with no coding session live the claims park for the next one | A chat cannot edit files and its claims end 10 minutes after its last call, so a breakfast accept in Claude would lose them before work starts |
| Imported lessons (D67, D70) | The importer's own arrive confirmed and are not listed; a merge confirms none | Lessons to confirm lists only what still reaches its author alone |
| A parked claim is its own claim state | `tokens.states.claims.parked`: `handshake`, violet dashed outline, no fill | It waits on a person, like requests and waiting claims, and has no token, so it is not filled like a granted claim |

See also: [the MCP App board](mcp-app.md), [the prototypes](prototypes/index.html), [the brand guide](../../brand/README.md), [the MCP App contract](../../contracts/mcp-app.md).
