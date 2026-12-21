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
organization admin in the prototypes), Omar Haddad (admin) and Ida Novak (auditor).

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
   console from the data: "3 people and 5 agent sessions work in Payments. Ben's agent waits for a path Ana holds."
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
  results grouped by kind, each with its project); the live status; the inbox button with its open count; the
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
  action when one makes sense ("Claim broken. Ben Okafor holds src/api/** now. Undo is not possible: Ana's work is
  in her inbox."). Announced politely; errors are never only a toast.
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
 (🔒 src/api/**) Exclusive · until 10:52 (in 10 min) · 1 waiting        ← amber pill, gold edge
 (👥 docs/architecture.md) Shared · 3 holders · until 11:05             ← slate pill
 (✎ src/billing/) Intent · Ben · until 11:30                            ← dashed outline, no fill
 (⏳ src/api/users.py) Waiting · 1st · since 10:20                       ← violet pill
```

Accessible name of the button: "src/api/**, exclusive, held by Ana Ruiz, until 10:52, in 10 minutes, 1 waiting".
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
3 people and 5 agent sessions work in Payments. Ben Okafor's agent waits for src/api/**, which Ana Ruiz holds.
● Live · updated 10:42:05
┌ Needs you ─────────────────────────────────────────────────────────────────────────────────┐
│ ✉ Ana Ruiz handed you "Refunds API" with 2 claims. Expires at 02:00 (in 15 h). [Open in inbox] │
└──────────────────────────────────────────────────────────────────────────────────────────────┘
Ana Ruiz  Payments                                                        2 sessions · 2 claims
  ● Active  Claude Code on ana-mbp   ⑂ feat/refunds   Write tests (step 3 of 5)   Done: split the refund handler…
      (🔒 src/api/**  Exclusive · until 10:52 (in 10 min) · 1 waiting) (✎ docs/refunds.md  Intent · until 11:30)
  ○ Idle    Codex on ana-mbp          ⑂ feat/refunds   —                                         no claims
Ben Okafor  Payments                                                      1 session · waiting
  ● Active  Codex on ben-xps          ⑂ feat/fees      Waiting for src/api/users.py (1st in queue)
      (⏳ src/api/users.py  Waiting · 1st · since 10:20)
Cara Lind  Ledger                                                         1 session
  ◌ Stale   Claude (connector)        —                no call for 12 min; claims lapse at 10:50
```

- **People rows** (group by Person, the default): the person's name (a heading, `h3`), their team, and the count
  of sessions and claims on the right. Under it, one line per session: the session state (dot or ring plus its
  label), the agent and device, the branch in monospace with the `branch` icon, the current activity or step
  ("Write tests (step 3 of 5)") or "No activity for 18 min", and the first line of the latest status block's Done, folded to one line.
  The session's claims follow as baton bars. A person with no session today is not listed.
- **Group by Device** shows presence per device (R27.2): each device as the heading ("ana-mbp, Ana Ruiz's MacBook,
  2 sessions"), then the same session lines, then the device's member-bound locks.
- **The answer sentence** is computed: the count of people and sessions, then the single most important fact in
  this order: a conflict that involves the reader; a waiter behind a stale holder ("Ben Okafor waits for
  src/api/users.py behind a stale session."); any waiter; a stale session; otherwise "Nothing is in anyone's way."
- **Needs you strip:** up to 3 rows from the reader's inbox that block or are blocked (pending handoffs to the
  reader, the reader's conflicts, waiters behind the reader's claims, guided decisions), each with one link. It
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
authored text; Claims (the bars, each opening the claim); Times (started 09:58, last seen 4 s ago, lease until
10:52); Trust (Verified hook; or Self-reported for a connector); actions: "Trace this session" (link) and "End
session…" (secondary, shown to the session's own member and to admins).

End a session dialog:

```text
End Ana Ruiz's session on ana-mbp?
  Claude Code, started 09:58, active now (last seen 4 s ago)
  • Its 2 claims are released now. Ben Okafor (1st waiting) gets src/api/**.
  • Its running activity "Write tests" is marked abandoned.
  • Its progress run is kept as orphaned; Ana can carry it into a new session.
  • Ana is told in her inbox, with your reason.
  Reason (shown to Ana)  [ Laptop left at the office, session stuck since yesterday      ]  10 to 500 characters
                                                                  [Keep session]  [End session]
```

- The consequence list is computed from the session: its claims (and who gets each), its activity, its run, and
  claims carried by a pending handoff ("1 claim stays with the handoff to Ben Okafor").
- For the reader's own session the reason is optional and the last line reads "Your claims are released now."
- "End session" is the danger style (`--danger-solid`), disabled until the reason has 10 characters; the counter
  reads "4 more characters" below 10 and "312 left" near 500.

| State | Copy |
| --- | --- |
| Done | Toast: "Session ended. 2 claims released; Ben Okafor holds src/api/** now." The session line leaves the board |
| Already ended | "This session ended at 10:44 (host end hook). Nothing changed." with "Close" |
| Not allowed (403) | "Only organization admins can end another member's session." |
| Reason too short | "Write at least 10 characters, so Ana knows why." |
| baton unreachable | "baton did not answer, so the session is still live. Try again in a moment." |

### Claims map and Break a claim

**The question:** who holds what in this repository, and who waits for it?
**Reader:** a member before claiming a path; a lead freeing a stuck resource (AC-75).
**Reads:** `GET /v1/projects/{id}/claims-map` (claimed and recently touched paths, "built from claims and journaled
paths of the last 30 days", OQ-8), `GET /v1/claims/{id}`, `GET /v1/claims/{id}/queue`. **Acts:** `POST
/v1/claims/{id}/break` (`reason`, `confirm_active`), `POST /v1/claims/{id}/release` (own),
`POST /v1/requests` kind handoff ("Ask for a handoff").

```text
Claims map                                   Source [github.com/acme/payments ▾]
7 claims in Payments. 2 have someone waiting. Built from claims and paths touched in the last 30 days.
[ Find a path…  src/api            ]   Show (All | Claimed | Waiting)                 [Expand all]
┌ Tree ───────────────────────────────────────────────┬ src/api/** ─────────────────────────────┐
│ ▾ src/                                    3 claims  │ (🔒 Exclusive)  held by                   │
│   ▾ api/  (🔒 Ana · Exclusive · until 10:52 · 1 ⏳)  │ Ana Ruiz · Claude Code on ana-mbp        │
│       users.py         touched 10:31 · Ana          │ Reason  Ana Ruiz wrote at 10:02          │
│       refunds.py       touched 10:12 · Ana          │   "refund refactor"                      │
│   ▸ billing/ (✎ Ben · Intent · until 11:30)         │ Since 10:02 (40 min ago)                 │
│ ▾ docs/                                             │ Until 10:52 (in 10 min); held at most    │
│     architecture.md (👥 3 holders · Shared)         │   until 17:58                            │
│ ▸ migrations/              touched yesterday        │ Fencing token 70 · renews with heartbeats│
│                                                     │ Waiting (1)                               │
│                                                     │  1. Ben Okafor · Codex on ben-xps         │
│                                                     │     Exclusive on src/api/users.py, 22 min │
│                                                     │ [Ask Ana to hand it over] [Break claim…] │
└─────────────────────────────────────────────────────┴──────────────────────────────────────────┘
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
    you hand src/api/** to me when you reach a stopping point?") and sends a handoff request;
  - maintainers and admins: "Break claim…".
- **Expired and ended claims** are not in the tree; the claim's sheet reached by a link says "This claim ended at
  10:44: released by Ana Ruiz." with "Trace it".

Break a claim dialog (UC-9, R7.7, EC-9):

```text
Break Ana Ruiz's claim on src/api/**?
  ⚠ Ana's session is active now (last seen 20 s ago). She may be editing these files.
  • Ana's fencing token 70 stops working at once; her next edit check is refused in this enforce project.
  • Ben Okafor, 1st of 1 waiting, gets src/api/** right away.
  • Ana is told in her inbox and at her session's next call, with your reason.
  Reason (shown to Ana and kept in the journal)
  [ Ana is out today and Ben needs the refund handler for the release.                        ]
  10 to 500 characters                                                               438 left
  [✓] Break it even though Ana's session is active
                                                                     [Keep claim]  [Break claim]
```

- The active-session warning and its checkbox appear only when the holder's session is active or idle
  (`confirm_active`); for a stale holder the first line reads "Ana's session is stale (no heartbeat for 14 min)."
- In an advise project the first consequence reads "…her next edit gets a warning."
- "Break claim" (danger) is enabled when the reason has 10 characters and, for an active holder, the box is checked.

| State | Copy |
| --- | --- |
| Done | Toast: "Claim broken. Ben Okafor holds `src/api/**` now." Focus returns to the tree node, which now shows Ben's bar; the live region says "Claim on src/api/** broken. Ben Okafor holds it." |
| The claim ended meanwhile (409 `claim-no-longer-held`) | "This claim ended before you broke it: Ana released it at 10:44. Nothing was broken." |
| Not allowed (403) | "Only maintainers of Payments and organization admins can break claims." |
| Confirmation needed (409 `confirmation-required`) | "Ana's session became active. Check the box to break it anyway." The box appears, focused |
| Empty map | **No claims and no recent edits in Payments.** Paths appear here when an agent claims or edits them through baton. |
| Source has no claims, others do | "No claims in github.com/acme/payments-docs. 3 claims in github.com/acme/payments." [Show it] |
| Loading, error, permission denied, stale | As the board, with "the claims map" in the copy |
| Archived project | "Payments is archived: it keeps its history and takes no new claims." Actions are hidden |
| Large tree | The tree renders the first 200 children of a directory, then "Show 1,840 more in src/generated/" (a button) |

Keyboard and screen reader: the tree is an ARIA `tree` with `treeitem`s (roving `tabindex`): Up and Down move,
Right opens or goes to the first child, Left closes or goes to the parent, Home and End, typing a letter jumps to
the next name with it, Enter selects (opens the claim panel). The bars inside a node are listed in the node's
accessible description ("src/api, directory, 1 claim: exclusive, Ana Ruiz, until 10:52, 1 waiting"); Enter on a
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
[ c3d4e5f                                              ] [Trace]   Direction (Back to the cause | Forward to results | Both)  Hops [3 ▾]
Try: a commit SHA, a path (src/api/users.py), an item (T-ihu5cyodam75), a requirement (P-ii8hmdz02jjq#R4.3), a session, a release tag.

Commit c3d4e5f on feat/refunds came from item T-ihu5cyodam75 "Refunds API", made by Ana Ruiz with Claude Code on
ana-mbp, and was approved by Lea Park.

  ● Commit c3d4e5f  ⑂ feat/refunds   (Passed) (Observed)                                   [Details]
    │ produced by
    ├─ Activity "Split the refund handler"   (Succeeded)
    │   └ part of  Work item T-ihu5cyodam75 "Refunds API"   (In review)
    │        └ implements  Requirement P-ii8hmdz02jjq#R4.3 "Refunds keep the original currency"
    ├─ made in  Session Claude Code on ana-mbp, Dec 21, 09:58  (Verified hook)
    │        └ on behalf of  Ana Ruiz
    ├─ checked by  Check pytest packages/server  (Passed) · output digest 9f2c…e1a0
    └─ approved by  Lea Park, 11:20, against 2 checks
  3 more links beyond 3 hops. [Show 2 more hops]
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
| Hop limit | "3 more links beyond 3 hops. [Show 2 more hops]" |
| Error | "baton could not walk this trace. [Try again]" |
| Permission denied | "You can trace only projects you can see. c3d4e5f belongs to a project you cannot see." |

Keyboard and screen reader: the outline is a nested list (`ul` and `li`), each node a heading-free link ("Trace
from here") plus a "Details" button; the relation text comes before the node in reading order ("produced by,
Activity, Split the refund handler, succeeded"). The direction switch is a radio group; hops a select.

### Project overview and handoff note

**The question:** what is this project, where does it stand, and what should I know before I touch it?
**Reads:** `GET /v1/projects/{id}`, `GET /v1/projects/{id}/note` (sections with versions and the generated part),
`GET /v1/reports/project`, `GET /v1/items?project=…&bucket=now`, `GET /v1/projects/{id}/sources`.

```text
Payments · acme/payments
Overview                                                      (Active) (High priority)
Owned by the Payments team. Milestone Relay, due Jan 30 (in 40 days).
5 sessions live now · 7 claims · 2 handoffs waiting   [Open the board] [Open the claims map]
┌ Latest status ── Lea Park · Claude Code on lea-mbp · 10:30 ──────────────────────────────┐
│ Done: merged the fee rounding fix. Check: ✓ 214 tests. Next: refunds review with Ana.     │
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

- The note sections read as a document (`--type-reading`, in a 760 px column at the 576 px reading measure), each with its version line: version, author,
  date and the reason, as authored text. Sections are anchors (`#current-state`) that agents and people can link.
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
5 items in Now. 1 is blocked; 2 are waiting for review.
Type ▾  State ▾  Label ▾  Assignee ▾  [ ] Has a blocker
┌──────────────────┬────────────────────────────────────────┬──────────────┬────────────┬────────────┬──────────┐
│ Item             │ Title                                  │ State        │ Assignee   │ Lock       │ Due      │
├──────────────────┼────────────────────────────────────────┼──────────────┼────────────┼────────────┼──────────┤
│ T-ihu5cyodam75   │ Refunds API  [refunds] [api]           │ (In progress)│ Ana Ruiz   │ ⑂ feat/ref…│ Dec 23   │
│ ↳ T-ihu5d0…      │   Refund webhook retries               │ (Blocked)    │ Ben Okafor │ —          │          │
└──────────────────┴────────────────────────────────────────┴──────────────┴────────────┴────────────┴──────────┘
```

- Tabs are the buckets; "Done" lists done and canceled items (a view, OQ-29), newest first.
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
  target), in `--type-reading` at the 576 px reading measure (`--layout-reading-max`, about 75 characters). Requirement and criterion ids (`R4.3`, `AC-12`) get an anchor and a
  "Trace R4.3" link (R26.5); kind `doc` shows none (R26.7).
- The approval line says in words what the state means; superseded plans link to the plan that replaced them.
- Revisions list each version with its author, date, reason and hash; "Show version 4" shows that body read-only.

| State | Copy |
| --- | --- |
| No plans | "No plans in Payments yet. Write one with `baton plan`, or with devkit's `dev plan new`." |
| Doc kind | "A doc has versions and no approval." under the title |
| Body changed outside a revision (R26.6) | Warning banner: "The body devkit sent does not match version 5's hash. It changed without a revision." |
| Loading, error, permission denied | As the board |

### Inbox

**The question:** what waits for me, and can I answer it now?
**Reader:** every member, first thing in the morning and whenever the inbox count grows.
**Reads:** `GET /v1/inbox`, the record behind each item (`/v1/handoffs/{id}`, `/v1/requests/{id}`,
`/v1/decisions/{id}`, `/v1/results/{id}`). **Acts:** handoff `acknowledge` (on open), `accept`, `decline`,
`withdraw` (sender); request `answer`, `decline`, `withdraw`; decision `decide`; result `approve`, `reject`; inbox
`take` (team assignment), `done`.

```text
Inbox                                              To you (3) | Sent by you (2) | Done
3 things wait for you. The handoff from Ana Ruiz expires first, at 02:00.
┌ Waiting for you ─────────────────────┬ Handoff from Ana Ruiz ───────────────────────────────────┐
│ ✉ Handoff · Ana Ruiz    expires 02:00│ (Seen) · to you · expires at 02:00 (in 15 h)              │
│   Refunds API, 2 claims, 1 run       │ Carries  T-ihu5cyodam75 Refunds API · src/api/**,          │
│ ◇ Decision · Ben Okafor      due 17:00│          docs/refunds.md · run "Refunds split"             │
│   Round JPY refunds up or down?      │ Current state  Ana Ruiz wrote at 18:10                     │
│ ✓ Approval · Ana Ruiz                │   The handler is split; tests for partial refunds are…     │
│   Commit c3d4e5f, 2 checks passed    │ Next steps · Decisions · Open questions · Gotchas          │
│ For your information                 │ Evidence  Commit c3d4e5f (Passed)                           │
│ @ Ben Okafor mentioned you in T-…    │ When you accept, you hold the 2 claims with new tokens,   │
│ ⚡ Lea broke your claim on src/b.py   │ become assignee of Refunds API, and own its run.          │
│                                      │                        [Decline…]  [Accept handoff]       │
└──────────────────────────────────────┴───────────────────────────────────────────────────────────┘
```

- **List:** "Waiting for you" (handoffs, guided decisions, approvals, requests, team assignments), sorted by what
  expires or is due first; then "For your information" (mentions, breaks of the reader's claims, sessions an admin
  ended, contention notices, changes not applied), newest first. Each row: kind icon and label, who, the summary,
  and the due or expiry time. The open count in the sidebar and header counts only "Waiting for you".
- **Detail** (a sheet on phones) per kind, with its actions; the primary action is amber, the rest secondary:

| Kind | Shows | Actions and their copy |
| --- | --- | --- |
| Handoff to me (R35) | State chip, sender line, expiry, what it carries (items, claims as bars, runs), the five context sections as authored text, evidence, and what accepting does | **Accept handoff** → toast "Accepted. You hold src/api/** and docs/refunds.md now." · **Decline…** → dialog with a reason (10+ characters, required): "Decline Ana Ruiz's handoff? The claims go back to her session if it is live, otherwise they are released." Opening the item marks it Seen (`acknowledge`) |
| Team handoff | As above, with "To the Payments team. The first to accept takes it." | Accept; after another member accepted: "Ben Okafor accepted it at 09:12." (EC-32) |
| Handoff I sent | State and receiver | **Withdraw…** (reason optional): "Withdraw your handoff to Ben Okafor? The claims come back to your session if it is live." |
| Decision waiting for me (R37.3) | The question, options A to D with the recommended one marked "Recommended", who asks, what waits on it, due time | A radio group of the options and **Decide** → toast "Decided: B. Ben Okafor's run continues." |
| Approval of a result (R33.6) | The result with its source chip, its checks (command, outcome, digest), who produced it | Checkboxes "Approve against these checks" (all checked by default; at least one) and **Approve** · **Reject…** with a reason. A self-approval refused (`self-approval`): "You cannot approve work done on your own behalf. Ask another maintainer." |
| Request: question, review, approval, handoff request (R37.2) | Who asks, the text, due time | **Answer** with a text field · **Decline…** with a reason · for a handoff request on a claim: **Hand it over** (starts a handoff of that claim to the asker) |
| Team assignment (R37.1) | The item and the team | **Take it** → "You took T-…; the others see it as taken." |
| Notices | The fact in a sentence, with a link | **Mark done** |

| State | Copy |
| --- | --- |
| Nothing waiting | **Nothing waits for you.** Handoffs, questions, decisions and approvals addressed to you appear here. |
| Done tab empty | "Nothing marked done yet." |
| Already answered elsewhere | "You accepted this from your terminal at 09:02." and the item moves to Done |
| Expired | "This handoff expired at 02:00. Its claims went back to Ana Ruiz." (state chip Expired) |
| Action failed | The problem's copy in place, above the actions, the actions still there |
| Loading, error | As the board |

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
├ Approvals · Path case ─────────────────────────────────────────────────────────────────┤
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
- **Review changes** opens a dialog listing each change ("Enforcement: advise → enforce"), what it changes for people
  ("Agents in Payments will be stopped, not warned, when they edit a path someone else holds."), when it applies
  ("New claims at once; existing claims at their next renewal.", R8.4), and the reason field (10+ characters). Then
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
(principle 6). A row's menu: "Remove from Acme…" and, for import placeholders, "Merge into a member…".

Remove a member dialog (UC-22, AC-64):

```text
Remove Ana Ruiz from Acme?
  Her open work goes to the person you choose, as one handoff that is accepted at once.
  Successor  [ Lea Park (lead of Payments) ▾ ]
  • 2 live sessions end now, and her 3 devices and 6 tokens stop working within 5 seconds.
  • 4 claims and 2 work item locks move to Lea Park with new tokens.
  • 5 open items assigned to Ana are assigned to Lea Park.
  • Her waiting requests and team assignments are removed.
  • Her records stay, under her name. Erasing her personal data is a separate data request.
  Reason (kept in the organization journal)  [ Left Acme on Dec 21                            ]
                                                             [Keep Ana Ruiz]  [Remove Ana Ruiz]
```

| State | Copy |
| --- | --- |
| Done | Toast: "Ana Ruiz removed. Lea Park holds her 4 claims and 2 locks." |
| Successor not allowed | "Lea Park cannot take Payments work: she is not a contributor there. Choose someone else." |
| Removing yourself | The menu item is absent; text: "Another admin removes you." |
| Not an admin | The table shows the reader's team, read-only |

### Devices, tokens, and connectors

**The question:** which machines and chat apps act for me, and how do I cut one off?
**Reader:** every member (their own); admins (everyone's).
**Reads:** `GET /v1/devices`, `GET /v1/tokens`, `GET /v1/organization` (surface switches, read-only here), `GET
/v1/meta` (the MCP URL). **Acts:** `POST /v1/devices/{id}/revoke` (`lost`, `reason`), `POST /v1/tokens/{id}/revoke`
(`compromised`, `usable_from`, `reason`), `PATCH /v1/devices/{id}` (rename).

```text
Devices and connectors                                          Yours | Everyone's (admin)
You have 2 devices and 1 connector. ana-mbp is active now.
  💻 ana-mbp           MacBook · macOS 15        2 live sessions · signed in Nov 2    [Manage]
  💻 ana-studio        Mac Studio · macOS 15     no live session · last session Dec 18 [Manage]
  🔌 Claude (connector) claude.ai and Claude Desktop · signed in Dec 20 · 1 live session [Manage]
┌ Connect Claude ─────────────────────────────────────────────────────────────────────────┐
│ See the board and claim work from your Claude chats.                                     │
│ 1. In Claude, open Settings → Connectors → Add custom connector.                          │
│ 2. Name it baton and paste this URL:  https://baton.acme.example/mcp  [Copy]               │
│ 3. Select Connect and sign in with your Acme account.                                     │
│ Works on every Claude plan; the Free plan allows one custom connector.                    │
│ ChatGPT: works where your account allows custom MCP servers (best effort in v1).          │
└──────────────────────────────────────────────────────────────────────────────────────────┘
```

- **Manage** opens the device sheet: kind, platform, signed in, its tokens (kind, scopes, issued, expires, last used,
  never the secret), its live sessions, and actions "Rename", "Revoke a token…" per token and "Revoke this
  device…".
- Revoke a device dialog: a choice first, because it changes what the journal says (UC-21, EC-15):

  ```text
  Revoke ana-studio?
    (•) I lost it, or it was stolen. Its replays are refused, and the journal marks it lost.
    ( ) I no longer use it.
    • Every token of ana-studio stops working within 5 seconds.
    • Its live sessions end and their claims are released.
    • To use it again, sign in again with baton login.
    Reason  [ Left in a taxi on Dec 20                                  ]
                                                   [Keep device]  [Revoke ana-studio]
  ```

- Revoke a token dialog adds "It may have been copied (compromised)" with "Usable since [date and time]" so the
  journal marks entries made with it in that period (EC-13).
- A connector is revoked the same way; the copy reads "Claude stops reaching baton for you within 5 seconds. Your
  chats keep working without baton until you connect again."

| State | Copy |
| --- | --- |
| No device yet | **No devices yet.** Sign in this machine from a terminal with `baton login`. [Copy] · or connect Claude below |
| Connector not added yet (R40) | The Connect Claude panel is open at the top, with the steps above |
| Claude connectors turned off for Acme | "Claude connectors are off for Acme. Ask an Acme admin to turn them on." The steps are hidden |
| Connector signed in, no call yet | "Signed in Dec 20. No chat has called baton yet: ask Claude 'what is on the baton board?'" |
| Done | Toast: "ana-studio revoked. Its tokens stop working within 5 seconds." |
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
  hold: erasure waits until it is lifted"), and "Approve erasure" or "Refuse…" with a reason.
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

The code is read letter by letter by screen readers (`aria-label="W D J B, M J H T"`).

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
| `reason-required` | "Write a reason of at least 10 characters." |
| `item-locked` | "Ana Ruiz holds the lock on this item; you can still comment." |
| `self-approval` | "You cannot approve work done on your own behalf. Ask another maintainer." |
| `archived-project` | "Payments is archived: it takes no new claims or changes." |
| `root-claim-needs-maintainer` | "Claiming the whole repository needs a maintainer in an enforce project." |
| `carried-elsewhere` | "This claim is already in another handoff, to Ben Okafor." |
| `already-accepted` | "Ben Okafor accepted it at 09:12." |
| `surface-disabled` | "Claude connectors are off for Acme. Ask an admin to turn them on." |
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
| `bt-claim-bar` | a `Claim`, `showHolder` | The pill (mode icon and pattern) and the text after it (mode, holder, lease, queue); one button with the accessible name above |
| `bt-session-line` | a `Session`, its claims | State, agent and device, branch, step, Done line, bars |
| `bt-attribution` | an `Attribution` or `HolderSummary` | Every variant of the attribution table |
| `bt-authored-text` | an `AuthoredText`, `size` | Text nodes only, `dir="auto"`, fold after 6 lines |
| `bt-time` | a time, `relative` | Absolute plus relative, `<time>`, title with zone |
| `bt-command` | the command | Monospace block with Copy and its announcement |
| `bt-empty`, `bt-problem` | title, text, action; a problem detail | The copy of this document |
| `bt-live-announcer` | change counts | One polite region, at most every 10 s |
| `bt-reason-dialog` | question, consequences, min, and max | The dialog shape of break, end, revoke, remove, decline |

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

See also: [the MCP App board](mcp-app.md), [the prototypes](prototypes/index.html), [the brand guide](../../brand/README.md), [the MCP App contract](../../contracts/mcp-app.md).
