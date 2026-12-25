---
name: firefly baton console
description: The live ledger for people and their AI agents, for any kind of shared work.
colors:
  canvas: "#f3f1eb"
  surface: "#ffffff"
  sunken: "#ebe8e0"
  selected: "#e3dfd4"
  text: "#272820"
  muted: "#62645b"
  line: "#d8d4ca"
  field-border: "#7a7b74"
  accent: "#ffb34a"
  accent-edge: "#9d671f"
  on-accent: "#10110f"
  focus: "#855414"
  link: "#855414"
  danger-solid: "#b93a2b"
typography:
  page:
    fontFamily: "Manrope, system-ui, sans-serif"
    fontSize: "20px"
    fontWeight: 600
    lineHeight: "28px"
    letterSpacing: "-0.01em"
  title:
    fontFamily: "Manrope, system-ui, sans-serif"
    fontSize: "16px"
    fontWeight: 600
    lineHeight: "24px"
  reading:
    fontFamily: "Manrope, system-ui, sans-serif"
    fontSize: "16px"
    fontWeight: 400
    lineHeight: "26px"
  strong:
    fontFamily: "Manrope, system-ui, sans-serif"
    fontSize: "14px"
    fontWeight: 600
    lineHeight: "20px"
  body:
    fontFamily: "Manrope, system-ui, sans-serif"
    fontSize: "14px"
    fontWeight: 400
    lineHeight: "20px"
  label:
    fontFamily: "Manrope, system-ui, sans-serif"
    fontSize: "12px"
    fontWeight: 600
    lineHeight: "16px"
  caption:
    fontFamily: "Manrope, system-ui, sans-serif"
    fontSize: "12px"
    fontWeight: 400
    lineHeight: "16px"
  code:
    fontFamily: "ui-monospace, SF Mono, Menlo, Consolas, monospace"
    fontSize: "13px"
    fontWeight: 400
    lineHeight: "20px"
  display:
    fontFamily: "Manrope, system-ui, sans-serif"
    fontSize: "28px"
    fontWeight: 600
    lineHeight: "36px"
    letterSpacing: "-0.02em"
rounded:
  xs: "4px"
  sm: "6px"
  md: "8px"
  lg: "12px"
  pill: "999px"
spacing:
  space-1: 4px
  space-2: 8px
  space-3: 12px
  space-4: 16px
  space-6: 24px
  space-8: 32px
  space-12: 48px
  space-16: 64px
components:
  button:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
    typography: "{typography.strong}"
    rounded: "{rounded.sm}"
    padding: "0 12px"
    height: "32px"
  button-primary:
    backgroundColor: "{colors.accent}"
    textColor: "{colors.on-accent}"
    typography: "{typography.strong}"
    rounded: "{rounded.sm}"
    padding: "0 12px"
    height: "32px"
  card:
    backgroundColor: "{colors.surface}"
    rounded: "{rounded.md}"
    padding: "16px"
  chip:
    typography: "{typography.label}"
    rounded: "{rounded.xs}"
    padding: "0 8px"
    height: "24px"
  claim-pill:
    backgroundColor: "{colors.accent}"
    textColor: "{colors.on-accent}"
    typography: "{typography.label}"
    rounded: "{rounded.pill}"
    padding: "0 8px"
    height: "24px"
  row:
    typography: "{typography.body}"
    padding: "8px 16px"
    height: "40px"
---
# Design System: firefly baton console

The rules every console screen and the MCP App chat board follow. The tokens live in
[`brand/tokens.json`](brand/tokens.json) (built into `brand/tokens.css`); this file says how to use them. The
gallery [`docs/design/prototypes/components.html`](docs/design/prototypes/components.html) shows every part in its
states, and the [board prototype](docs/design/prototypes/board.html) is the reference screen built on it. Screens and
their copy are in [`docs/design/console.md`](docs/design/console.md); where the two differ on layout, type, spacing or
components, this file wins.

## Overview

The creative north star is the race log you read at a glance.

baton is the live record of who holds which part of the work: a section of a document, a table of a dataset, a
question, a path in a repository. A person opens the console to see that picture and to do the few things only a
person should do. The design gets out of the way: quiet neutrals, one grid, few type sizes, and one amber mark, the
baton, on whoever holds something. Everything else is a detail one click away.

The console is an operate surface. Familiar patterns win (a sidebar, cards, rows, side sheets, a command palette);
the one memorable element is the amber claim pill, and nothing competes with it.

baton serves any kind of shared work: market research, document writing, data analysis and software. No component,
column, label, icon or default assumes code. A session's place is a source and a part of it; a result is a finding,
a document, a dataset version, an analysis, a report, a deck or a commit. Examples, fixtures and empty states show a
non-code case first and a mixed team.

**Key characteristics:**

- One question per view; the answer is in the layout, not in a sentence above it.
- Progressive disclosure in three steps: a summary (a row, a card), the page, then a side sheet for a detail that
  keeps the list in view.
- Five type sizes, two weights, one spacing scale, one 12-column grid.
- Amber means the holder of a claim and the page's one primary action. Nothing else.
- No card inside a card. Inside a card, groups are space and a line.
- Few numbers, each with its context ("4 of 3," "4 of 5 open," "first in line").

## Colors

Paper and charcoal neutrals carry the page; state hues come only with a label, an icon and a border.

### Neutral

- **Canvas** (#f3f1eb light, #10110f dark): the page behind cards. The brand's paper.
- **Surface** (#ffffff, #1a1b17): cards, rows, the header.
- **Sunken** (#ebe8e0, #131412): the sidebar, work board lanes, inline key blocks.
- **Selected** (#e3dfd4, #2f302b): the current navigation item and a chosen row, with a semibold label. Neutral, so
  amber keeps one meaning.
- **Text** (#272820, #f3f1eb) and **Muted** (#62645b, #bfb8ab): the only two text colors.
- **Line** (#d8d4ca, #2e2f2a): card edges and dividers. **Field border** (#7a7b74, #767672): buttons and fields, 3:1.
- **Link** (#855414, #e9d6b8): text links and text buttons, always underlined. In dark it is a low-chroma sand, not a
  light amber, so a link never reads as a holder beside an amber claim pill.

### Primary

- **Amber** (#ffb34a): the exclusive claim pill (with its gold edge #9d671f in the light theme) and the one primary
  button of a view. Text on it is #10110f.

### States

Each state group in `tokens.states` has `ink`, `bg`, `edge` and, for pills and dots, `solid`. The hue says the kind of
outcome: violet waits on a person, slate is in motion, green went well, ochre needs attention, red failed, gray has no
outcome yet, muted gray has ended. The border says the point in its life: dashed not acted on, solid live, double a
person's verdict, dotted closed.

**The One Amber Rule.** Amber fills at most one button per view, and every other amber on the screen is a holder. A
person scanning a board finds who holds what by finding amber.

**The Three Cues Rule.** No state is color alone: a state chip shows its label, its icon and its border style; a
session's state is a filled dot, a ring or a dashed ring.

State colors are not repeated in the front matter: use them by role name from `tokens.states` (`--claim-exclusive-solid`,
`--request-open-edge`, `--mark-source-changed-ink`). The brand build checks 1,008 color pairs against WCAG 2.2 AA (4.5:1 text, 3:1 borders and focus) and stops on a
failure. The lowest pair is muted text on the selected background, 4.51:1.

## Typography

**Manrope** in two weights (400, 600) for everything; **ui-monospace** only for keys people type or copy: paths,
globs, branches, dataset and table keys, question and topic keys, fencing tokens and hashes. Titles, headings,
document and section names are people's words and stay in Manrope.

### Hierarchy

- **Page** (600, 20/28, -0.01em): the page title, once per page.
- **Title** (600, 16/24): card, section, sheet and dialog titles.
- **Reading** (400, 16/26): long text people wrote: handoff notes, findings, plans. Measure 65 to 75 characters.
- **Strong** (600, 14/20): row titles, buttons, tabs, the current navigation item.
- **Body** (400, 14/20): interface text and row values.
- **Label** (600, 12/16): chips, column heads, field labels, counts.
- **Caption** (400, 12/16): the meta line of a card or row, times, help under a field.
- **Code** (400, 13/20 in rows and text; 12/16 inside chips and pills).
- **Display** (600, 28/36, -0.02em): sign-in and first-run screens only.

Times, counts and fencing tokens use tabular numbers. The prototypes and the brand page use only these roles. The old
names (`--type-small`, `--type-button`, `--type-title-sm`, `--type-title-md`, `--type-title-lg`) stay in the tokens,
pointing at these roles, only until the built console in `console/` moves to the roles; then the brand build drops them.

**The Five Sizes Rule.** A screen uses 12, 14, 16 and 20 px, and 28 px only on sign-in. A new size means a hierarchy
problem; fix the hierarchy.

## Layout

### The grid

| Width | Sidebar | Columns | Gutter | Page margin | Details |
| --- | --- | --- | --- | --- | --- |
| 1920 and up | 240 px, open | 12 | 24 px | 32 px | Content up to 1600 px, left aligned; side sheet beside the list |
| 1440 to 1919 | 240 px, open | 12 | 24 px | 32 px | Side sheet beside the list |
| 1100 to 1439 | 240 px, open | 12 | 24 px | 32 px | Side sheet beside the list |
| 760 to 1099 | 64 px rail | 8 | 24 px | 24 px | Side sheet over the list, modal |
| 390 to 759 | menu button | 4 | 16 px | 16 px | Full-screen sheets; popovers become bottom sheets |

- The header is 56 px and sticky. The content area starts after the sidebar; regions sit on the grid with `span-3`,
  `span-4`, `span-6`, `span-8` and `span-12`, which fold to fewer columns on tablets and phones.
- Reading width is 640 px (`--layout-reading-max`). Lists and tables use the full content width.
- **The side sheet** is 440 px (`--layout-sheet`). From 1100 px it opens with `show()` and the content gives up its
  width (`margin-right: var(--layout-sheet)` on `main`), so nothing focusable sits under it. Below 1100 px it opens
  with `showModal()`.
- A grid item that holds a horizontal scroller (the work board, a wide table) needs a `minmax(0, 1fr)` track; the
  board itself has `contain: inline-size` and `position: relative`, so its columns and the visually hidden text in
  them never widen the page.

### Spacing

One scale, 4 px based: 4, 8, 12, 16, 24, 32, 48, 64 (`--space-1` to `--space-16`). Nothing else as margin, padding
or gap; `dev visual` checks every capture against it.

- 4 and 8 inside a row, a chip or a header (icon to label, chip to chip).
- 12 and 16 between rows and inside cards (card padding 16, row padding 8 by 16).
- 24 between cards and between a region head and its content.
- 32 between regions and as the page margin; 48 and 64 before a new part of a long page.

Old steps (`--space-5`, `--space-10`, `--space-24`) point at 24, 48 and 64 for the built console only; no prototype
uses them, and the brand build drops them once the console has moved.

**The Inside Is Smaller Rule.** The gap inside a group is always smaller than the gap between groups.

## Elevation & Depth

Flat by default. Pages, cards, rows and board lanes have no shadow; a card is a surface with a 1 px `--line` edge on
the canvas.

| Level | Shadow (light) | Shadow (dark) | Use |
| --- | --- | --- | --- |
| 0 | none | none | Pages, cards, rows, tables, lanes |
| 1 | `0 1px 2px rgb(16 17 15 / 0.08)` | `0 1px 2px rgb(0 0 0 / 0.4)` | A card while it is dragged; sticky column heads |
| 2 | `0 8px 24px rgb(16 17 15 / 0.12)` | `0 8px 24px rgb(0 0 0 / 0.5)` | Popovers, menus, tooltips, toasts |
| 3 | `0 24px 64px rgb(16 17 15 / 0.18)` | `0 24px 64px rgb(0 0 0 / 0.6)` | Dialogs, the command palette |
| side | `-24px 0 64px -16px rgb(16 17 15 / 0.18)` | `-24px 0 64px -16px rgb(0 0 0 / 0.6)` | Side sheets: cast to their left only, so no shadow shows at the top or the foot of a sheet that fills the height |

Each level is a token, `--shadow-0` to `--shadow-3` and `--shadow-side`. Overlays add a 1 px `--border`.

## Shapes

Radius follows the size and the layer: 4 px for state chips and inline keys, 6 px for buttons, fields and agent and
team marks, 8 px for cards and banners, 12 px for every overlay, and a full pill for claim pills, avatars and status
marks. The 16 px radius is gone (`--radius-xl` points at 12).

Borders: 1 px everywhere; 3 px double for a person's verdict (approved, rejected, accountable in RACI) and for shared
claims; dashed for not acted on; dotted for closed. No side stripes on boxes.

## Components

### Page header

A short title (page type), at most one line of context in muted body text, and the page's controls on the right:
first the controls that change the view (time, filter, group by), then at most one primary button. No sentence that
reads like a report: the answer is the layout under the header.

```text
EU fee launch
Live                                                        [⟲ Now ▾] [Filter]
4 people and 6 agents in EU fee launch; Ben waits for 3 Fees by country
```

The context line names counts with what they count, never a total without its subject, in about 90 characters at
most. At 760 px and up it stays on one line, cut with an ellipsis when it is longer; below 760 px, where touch has no
hover to show the rest, it takes two balanced lines, and only a line longer than two is cut at the end of the second.

### Navigation

The console has seven modules: **You** (Inbox, My work, My agents), the five of a project (Overview, Work, Live,
History, Settings), and the **Organization**. The sidebar shows them in three zones, always in the same order: the
reader's own links, the place they work in (a project, All projects, or the organization), and the foot that leads
to the other place. From the sidebar alone a person can tell whose area they are in, which module is open, and how
to reach the other place. The zones are told apart by their structure, not by headings.
[docs/design/console.md](docs/design/console.md#information-architecture) has the module map, the routes, the icons
and who sees each link.

```text
┌ in a project ─────────────────┐   ┌ in the organization ──────────┐
│ (LP) Lea Park                 │   │ (LP) Lea Park                 │
│  Inbox                     12 │   │  Inbox                     12 │
│  My work                      │   │  My work                      │
│  My agents                    │   │  My agents                    │
│                               │   │                               │
│ ┌───────────────────────────┐ │   │ ┌───────────────────────────┐ │
│ │ [EU] EU fee launch      ▾ │ │   │ │ (⌂) Acme                ▾ │ │
│ │      Payments team        │ │   │ │     8 people              │ │
│ │ ───────────────────────── │ │   │ │ ───────────────────────── │ │
│ │  Overview                 │ │   │ │  People                   │ │
│ │  Work                     │ │   │ │  Teams                    │ │
│ │  Live                     │ │   │ │  Agents and devices       │ │
│ │  History                  │ │   │ │  Work types               │ │
│ │  Settings                 │ │   │ │  Data requests            │ │
│ └───────────────────────────┘ │   │ │  Sign-in                  │ │
│                               │   │ └───────────────────────────┘ │
│ ───────────────────────────── │   │ ───────────────────────────── │
│  Acme            Organization │   │  ← Back to EU fee launch      │
│  Collapse sidebar             │   │  Collapse sidebar             │
└───────────────────────────────┘   └───────────────────────────────┘
```

1. **You**, at the top on the sidebar's own background: the reader's avatar and name, then **Inbox** with its count,
   **My work** and **My agents**. It is the same in every place, so it never reads as part of a project. Your data
   is in the person menu.
2. **The place you work in**, one framed block (`--surface`, a 1 px `--line` border, `--radius-md`). Its top is the
   place switcher: a tile, the place's name, one line under it, and a chevron that opens the place menu. The tile's
   shape names the kind of place: a rounded square with the project's initials, a circle with `building-2` for the
   organization, `layers` for All projects. Under a hairline, the place's links:
   - **A project** (the line names its team): Overview, Work, Live, History and Settings, always these five in this
     order.
   - **All projects** (the line reads **5 in Acme**): Live and History only, across every project. Overview and
     Settings need one project.
   - **The organization** (the line reads **8 people**): People, Teams and Work types for everyone; Agents and
     devices, Data requests and Sign-in for admins too.
3. **The foot** leads to the other place: **Acme**, with the muted word Organization, from a project or All projects;
   **Back to EU fee launch** (the last project) from the organization. Under it, **Collapse sidebar**.

Each sidebar link opens one page that answers one question and does nothing that another page owns. Inbox, My work
and My agents are the pages of You; People and the rest are the pages of the Organization; a project's five links
are its five modules, and All projects shows two of them across every project:

| Zone | Sidebar link | What it is for | Its one question | Its views |
| --- | --- | --- | --- | --- |
| You | **Inbox** | Everything that waits for the reader: handoffs, requests to take, approvals, decisions, lessons to confirm. The console's home | What waits for me, and what do I do about it? | To you, Done, Sent by you |
| You | **My work** | What the reader and their agents are responsible for, in every project | What am I and my agents responsible for, and where does each stand? | — |
| You | **My agents** | The agents that act for the reader, under their computer or their chats, and connecting a new one | Which agents act for me, and on which computer or in which chat? | — |
| Project | **Overview** | The project's front page: what it is, where it stands, and its handoff note. It lists no people and no work; it links to Work and Live | What is this project, and where does it stand? | — |
| Project | **Work** | What has to be done and who does each part; **Give to…** is the one way to change who does it | What has to be done, who is responsible for each part, and what is in the way? | Board (a lane per person), List, Plans, Milestones |
| Project | **Live** | Who and which agents work right now, the parts each holds (the amber baton) and who waits. It assigns nothing | Who works right now, what does each hold, and who waits? | People, In use |
| Project | **History** | What the project produced, and the trace of each result; **Look up** finds one. It changes nothing | What did this project produce, and who and what made each result? | Results; a result's trace |
| Project | **Settings** | How the project works. Maintainers change it; everyone reads it | How does this project work, who is in it, where does its work live, and what do its agents follow? | General, Members, Sources, Claim rules, Agent lessons |
| All projects | **Live** | One row per project: who works there now and the first wait | Where in Acme do people work now, and who waits? | — |
| All projects | **History** | Every project's results, with a Project column | What did Acme's projects produce, and who and what made each result? | — |
| Organization | **People** | Who is in Acme | Who is in Acme, in which team, with which role? | — |
| Organization | **Teams** | Acme's teams, their leads and their projects | Which teams does Acme have, who leads each, and what do they own? | A team's page |
| Organization | **Agents and devices** | Every computer and chat app that acts for someone in Acme (admins) | Which computers and chats act for Acme's people, and for whom? | — |
| Organization | **Work types** | The kinds of work Acme defines, their templates and their playbooks | Which kinds of work, and which steps, does Acme define? | Work item types, Playbooks |
| Organization | **Data requests** | Requests for a copy or the erasure of someone's data (admins) | Who asked for their data, and what happens to it? | — |
| Organization | **Sign-in** | How Acme's people sign in: the provider, its test, domains and rules (admins) | Who signs Acme's people in, and does it work? | — |

Sign in, Choose an organization and Approve a device are gates outside the modules, shown without the shell.

- **Views are page tabs, never sidebar links.** The views of one module, in the table's last column, sit under its
  page header as page tabs. An object's pages are page tabs too: a work item's Details, Run and Changes, a plan's Who
  does what, The plan and Changes. Another object is never a tab: it is a link or a side sheet.
- **The place block is the only scope control.** The header has no project switcher; filters narrow what a module
  lists inside its place and never change the place. Choosing another project in the place menu keeps the module
  and its view (Live, In use in EU fee launch becomes Live, In use in Payments); a module the new place does not
  have opens its home.
- **Where people start.** Everyone opens on the Inbox. The place is the last one used in this browser; the first
  time, organization admins and auditors start in All projects, everyone else in their team's first active project.
- **It never jumps.** The block paints at once from the URL, or the last place, with its name and its links; the
  team line and counts fill in after. A link into another place names it (**Open in Payments**), and the block
  changes visibly when it is followed.
- **The current link:** `--selected` background, semibold label, `aria-current="page"`. No side bar, no amber.
- **Names for screen readers:** each zone is a `<section>` with its accessible name (**You**, **Project EU fee
  launch**, **All projects**, **Acme organization**), so a screen reader hears the structure a sighted reader sees.
- **The rail** (64 px, from 760 to 1099 px and wherever the reader collapses the sidebar): the reader's icons, a
  line, the place's tile as a button that opens the place menu, the place's icons, and the foot's icon. Each icon has
  its tooltip on hover and focus and its accessible name; the Inbox count is a small badge. The toggle at the foot
  reads **Collapse sidebar** or **Expand sidebar**.
- **Phone** (below 760 px): the header's menu button opens the same three zones as a modal sheet from the left. Each
  page's trail names the place, so the place is never only in the hidden sidebar.
- **Keyboard:** `g i` Inbox, `g m` My work, `g o` Overview, `g w` Work, `g l` Live, `g h` History, `g s` Settings,
  `p` the place menu.

### Progressive disclosure

1. **Summary**: a row or a card shows the few facts that answer the view's question, one line each.
2. **Page**: the record itself (a work item, a plan, a person) with its sections.
3. **Side sheet**: a detail of something on the current page (a session, a claim, a run) beside the list it came
   from, with the URL updated (`?session=…`) so it can be shared and Back closes it.

Popovers sit between steps 1 and 3: the details of one chip, closed by Escape, a click outside or their Close button.

### Cards

**Anatomy:** a header (an optional 32 px mark, a title in title type, one meta line in caption type, and at most one
quiet control revealed on hover and focus), a body (one short block: chips, a quote of two lines at most, or a row
list), and a footer with one row of actions, the first of which is the card's action. That is all.

**Variants:**

- **Action card** (Needs you, a take request): a violet dashed mark tile names the kind of ask; the title is the ask
  ("Ben waits for 3 Fees by country"); one action ("Hand it over," "Review the step," "Answer," "Accept"). Cards of a
  queue sit on the grid (`span-4`) and share their header, body and footer tracks through subgrid, so titles and
  actions line up across the row.
- **Person card**: the person's avatar with one status mark, their name, a meta line (team and kind of work), and a
  row list of their agent sessions.
- **List card**: a titled card whose body is a row list running edge to edge (sources, members, milestones).
- **Work card** (on the work board): see below.

**The No Nested Cards Rule.** A card never holds a card, a bordered box or a grey panel. Inside a card, separate
groups with space and a 1 px line; quote someone's words as an author line and the text, no box.

The card's action uses the default button. The page's one primary button is amber; a card is not a page.

### Rows: lists and tables

Every list declares one column template (`--cols`) used by its column heads and every row, so values line up from
row to row and from card to card. Text is left aligned, times and counts right aligned with tabular numbers.

- One line per value. A value that does not fit is cut with an ellipsis and shown whole in a tooltip on hover and
  focus and in the accessible name; mono keys keep their end visible when it matters.
- A row's main link (`.row-link`) stretches over the whole row, so the row is one target; other controls in it sit
  above that layer. Hover fills the row with `--hover`; focus draws the 3 px focus ring on the row; a chosen row is
  `--selected`.
- Secondary actions (Copy, More, Move to) appear on hover and focus, and always on touch.
- Arrow keys move between rows of a list (`data-rows`); Enter opens the row; Escape closes what it opened.
- Below 760 px a row uses `--cols-phone` (by default the title and one value); the other values take full lines with
  their column name as a caption (`data-label`). Inside a narrow card, a container query does the same.
- Missing values are words ("holds nothing," "Nobody"), never a dash.

**Sessions** are the board's rows: state mark, agent (with its mark), working in (the source and its part, with the
source's icon), doing, last seen. The claims and result marks of the session follow under it as pills and chips.
Never a branch column by default: a branch is the part of a repository source, shown only for that source.

### Chips and claim pills

**State chips** carry a label and an icon, nothing more: `[icon] Exclusive`. Their border and colors come from the
state's tokens. Details live in a popover on the chip, never in a sentence after it.

**The claim pill is the baton**: 24 px, the mode's fill and border (amber with its gold edge for exclusive, slate for
shared, violet for waiting, dashed and unfilled for intent and parked, dotted and struck through for expired), the
mode icon, and the resource as a person names it: the section's heading ("3 Fees by country"), the dataset table
(`sales.orders`), the question (`question:eu-fees-de`), the path (`src/fees/caps/**`). The shortest name that is
unique where it is shown; the document, its library and the full name are in the popover and the accessible name
("3 Fees by country, section of EU fee report.docx, exclusive, advisory, held by you, 1 waiting"). A `+2` pill
opens the rest.

The pill's popover: the resource with its kind and source, the claim as a chip, who holds it with which agent,
until when, who waits, and one link ("Open in the claims map").

### People, agents and teams

- **A person** is a circle with initials (32 px in headers, 24 px in rows) and at most one status mark: a filled
  green dot (active), a ring (idle), a dashed ochre ring (stale), nothing (no live session).
- **An agent** is the circle of the person it works for with a square agent badge (the `bot` icon on `--text`). The
  mark always names the person. In text the person comes first: "Ana Ruiz · Claude Cowork (connector)," and for a
  record from a session also the device ("Ben Okafor · Codex on ben-xps"). Inside a person's own card the agent row
  names only the agent, because the card already names the person. An erased member shows as "Former member 7."
- **A team** is a rounded square with its initials.
- A stack of who holds something overlaps 24 px avatars by 4 px, at most four, then "+3."

### Numbers

Few, and each with its context: a count says what it counts ("4 people and 5 agent sessions"), a limit says its
limit ("4 of 3," with the warning icon when over), a load says what it counts of what ("4 of 5 open": open items and
steps of the capacity a person takes on at once, never time), a place in a queue says its order ("first in line since
10:31"). A meter (a thin bar with its words, "6 of 11 done") shows progress toward a milestone; nothing else is a bar. No hero numbers, no totals without a subject, no sorting of people
by output, no time per person shown to anyone but that person.

### Work board

For any kind of work: research items, document sections, analyses and software, side by side.

- **Columns** are the item states in their order (Backlog, Ready, In progress, Blocked, In review, Done, Canceled),
  each head with the state's name and its count. The board opens on Ready to Done; Backlog and Canceled are hidden,
  said in a line above the board (**Backlog and Canceled are hidden: 1 item in the backlog.**) with **Show columns**. A WIP
  limit shows as **4 of 3** in warning ink with the warning icon when over. It warns and never blocks; the move's toast
  says "In progress is over its limit of 3." and its journal entry records it.
- **Swimlanes**: Nobody yet first, then a lane per team, then one per person by name, each person's agents' cards in
  the person's lane with the agent's mark on the card. A lane head is a disclosure button with the lane's mark, name
  and count, and "away until Jan 6" in warning ink with the plane icon. Lanes by plan, milestone or priority only group
  the cards: a banner says so, and Move to offers no lane.
- **Work cards**: the title (strong, the card's button that opens its sheet), one meta line (kind icon, kind and
  source: "Research, EU fee benchmarks"; "Analysis, sales.orders"; "Software, acme/fee-engine"), at most one note line
  each for what is in the way ("Blocked by EU fee volumes," "Step 6 of 8," "Ben Okafor waits for it," "Raj is away
  until Jan 6"), at most two chips (a mark of R44, Take requested, Approved), and a footer with the responsible's mark
  on the left and the due date on the right ("Due Jan 9"; "Overdue, due Dec 20" in warning ink with the calendar
  icon). The id, priority and labels are in the card's description for screen readers, its tooltip and its sheet. A
  card is a focusable `article`.
- **Moving a card**: drag it (the lane fills with a dashed focus outline where it can drop, a red one where it
  cannot), or focus it and press Space, then the arrows (left and right for columns, up and down for lanes), Space to
  drop and Escape to put it back; Enter opens its sheet. Or use its "Move to…" menu, revealed on hover and focus, in
  three groups: Column (only the moves its state machine allows), Give to (the people lanes), Place (top of its
  column). Every drag has the menu as
  its one-pointer alternative (WCAG 2.5.7). A move to another lane is a reassignment and asks for a reason when it
  replaces an assignee.
- **A refused move** springs back and says why in the card, in danger ink: "Ana's Claude is working on it: ask for
  a handoff instead." A moved card settles in 250 ms and offers Undo in a toast.

### Planning: who does what

- **RACI chips** reuse the border grammar, no new colors: R solid (does it), A double (approves; exactly one person,
  never a team or an agent), C dashed (asked before), I dotted (told after). R is exactly one: a person, a team until
  someone takes it, or an agent shown with its person.
- **Assignee picker**: a popover with a search field and three groups, People (what they can do and their load,
  "Research, writing; 4 of 5 open," or "Away until Jan 6" in warning ink), Teams ("4 members; the first to take it
  holds it") and Agents named with their person ("Ana Ruiz · Claude," "Research, writing and review; 1 of 3 open").
  The chosen option has a check and `aria-pressed`.
- **Who does what**: one row list for the plan's items, with the steps of each item's run indented under it (a step
  number tile): Work, State, Responsible, Accountable. Nobody's work shows "Assign…" to its owner and "Ask to take it"
  to others; a team's work shows "Take it" to its members. Beside it, "People on this plan" lists each person with
  their load in name order, never ranked, and the take requests the reader decides. A unit's sheet holds its four
  roles, who may change each, and its history with reasons.
- **Handing back**: the responsible's "Hand back…" asks for a reason and says who is told; the work goes back to
  nobody, open to requests.
- **Reassigning** asks for a reason of 10 to 500 characters, shown to the people it changes.
- **Distributing a plan** opens a dialog with the result before it applies: a row per open step with Now and After,
  steps that stay ("Stays with Lea Park, accountable") and steps that cannot be placed ("Cara Lind is away until
  Jan 4: pick someone") in warning ink, a reason field, and the action counts what it changes: "Apply to 2 steps."
- **Asking to take** an item or a step: the button "Ask to take it" becomes a violet "Requested" chip with who
  decides ("Lea Park decides, she owns the plan"). The decider gets an action card with "Accept" and "Decline…"
  (a reason is required). Work someone is doing now offers "Ask for a handoff" instead. Loose items, team assignments
  and plans open to take are taken at once, with Undo.

### Team and project pages

Built from the same parts on the grid: the page header with one primary action ("Add a member," "Add a milestone,"
"Grant a role," "Add a source"), page tabs for a project's pages, then list cards per concern. A team page lists its
people in name order with their role, agents, what they can do, their load ("4 of 5") and availability; a person's
sheet lists each agent (kind, where it runs, what it can do, its own load, its live session), their room and their
away dates, and your own sheet lets you change them. A project's overview shows its milestones with meters, who works
on what, the handoff note, what puts it at risk and where its work lives; its settings are one form on the reading
width with a save bar, and archiving is refused while work is live, naming each thing. Load counts open work against
capacity, never time, and never ranks people.

### Forms and gates

- **A form** sits on the reading width (640 px) in fieldsets with a title-sized legend; choices with consequences are
  option cards (`.choice .opt`: a label and its explanation in caption type). Unsaved changes show in a save bar
  pinned to the bottom of the page, with Discard and the primary action named by its result.
- **When a save bar leaves** on Save or Discard, it takes its focused button with it, so focus goes back to the form:
  to the first control the person changed while the bar showed, in the page's order. A radio the change left
  unchecked hands focus to its group's checked choice, so after Discard a keyboard user lands on what is saved.
  Focus that is somewhere else, in a dialog or a field, stays where it is.
- **Gates** (sign-in, choosing an organization, approving a device) are one centered column of 440 px with the lockup.
  Display type (28 px) is for sign-in and the organization chooser only; the device page uses the page size.

### Overlays

- **Popover** (`popover="auto"`, anchored with `position-area` and `position-try-fallbacks`, a fixed bottom sheet when
  anchor positioning is missing and always below 760 px): chip details, filters, menus, the assignee picker. A
  popover that is a dialog has a title and a visible Close button.
- **Tooltip**: the full value of a cut text and the name of an icon-only control, on hover and focus, dismissed by
  Escape, hoverable (WCAG 1.4.13). The console uses `interestfor` with `popover="hint"`; the prototypes position one
  shared tip.
- **Term** (`bt-term`): a word whose meaning needs a sentence (a column head such as Agents or Open, a Details label
  such as Spent, a status word) is a native button in the line's own type with a dotted underline; its hint shows in
  the shared tip on hover, focus and press, Escape hides it, and a screen reader hears it as the term's description.
  A 24 px target (44 px on a phone) that never moves the line, a ring that hugs the word, and a tip above the term
  when there is room, so the value it explains stays in view. Where a layout hides a term, the label that replaces it
  is the term.
- **Values are not terms**: a value never gets the dotted underline. A value the task needs goes on the face
  (**Away until Jan 6**, an email to copy); a cut value is whole in the tip and in the sheet or page its row opens; a
  tip never holds the only copy of something a person must read or copy. See console.md, Terms and value tips.
- **Side sheet**: see Layout. Its head holds the record's mark, title and person; its foot holds its actions. A sheet's
  action is amber only when the page under it has no primary action (the inbox), so one view never shows two.
- **Dialog** (`showModal()`, `aria-labelledby` its question): only for actions that affect someone. The question as
  its h1, the consequences as a short list, the reason field the API needs, then "Keep …" or "Cancel" and the action
  named by its result. Danger actions use the danger button.
- **Command palette** (Cmd or Ctrl and K, or /, or the header's "Search or jump to"): one place to search work,
  documents, people and places and to run a few actions. A combobox over a listbox, grouped (Go to, Work, Documents
  and data, People, Actions), arrows to move, Enter to open, Escape to close and return focus. 32rem at most; its key
  hints stay visible.
- **Toast**: one at a time, bottom right (bottom, full width on phones), 6 seconds, paused on hover and focus, in a
  named region. It confirms what the page already shows; an optimistic change offers Undo.

### Interaction patterns

- **Hover and focus reveal** secondary actions; touch shows them always.
- **Optimistic updates with Undo** for changes that are safe to reverse: release your own claim, move a card, take a
  loose item. The page changes at once; the toast offers Undo; a refusal puts the row back and says why
  in place. Changes that affect someone else (break, end, revoke, remove) use a dialog and wait for the server.
- **Keyboard**: every control is native; `/` and Cmd or Ctrl and K open the palette; the `g` keys go to the modules
  and `p` opens the place menu ([Navigation](#navigation)); arrows move in lists and on the board; Escape closes the
  top overlay; focus returns to what opened it.
- **Busy buttons**: a button that waits for baton's answer stays where it is, keeps focus and says what it is doing.
  Its label turns into the working label, the label's verb in -ing with an ellipsis ("Archive the project" becomes
  "Archiving…" and "Give it to Ana" becomes "Giving it to Ana…"). It is `aria-disabled="true"` and
  `aria-busy="true"`, never `disabled`, which would drop focus to the page; a click, Enter or Space sends nothing,
  and it keeps the disabled look under hover and press, with the progress cursor. No spinner: the words say it, and
  the button's own icon stays still. The other ways out of the same choice (Decline next to "Approving…" or Cancel
  next to "Declining…") are disabled until baton answers, since focus is not on them; nothing else on the page
  waits. A screen reader hears the working label as the button's name ("Archiving…, button, unavailable") and the
  outcome as the page's own toast or error line; the button announces nothing itself. On a refusal the label comes
  back and the error sits next to the button.
- **Skeleton loading**: the real parts at their real size in a skeleton tone (`aria-busy`, `inert`, one polite status
  "Loading the board…"), so nothing moves when data arrives.
- **Motion**: 150 ms for hover, press, chips and tooltips, 200 ms for popovers, toasts and sheets, 250 ms for a claim
  pill moving to its new holder or a card settling. Nothing longer, nothing decorative. Under
  `prefers-reduced-motion` everything changes in place.
- **Live, but calm**: changes arrive in place without moving focus or scroll; one polite summary at most every
  10 seconds.

### States

Every view designs its empty, loading, error, partial, stale and permission states.

- **Empty**: a title that names the next step ("How sessions get here"), one sentence on when the view fills, and
  the next step as a button or a command to copy. No illustration.
- **Loading**: skeletons of the real parts.
- **Error**: a danger banner in place of the content: what failed, what still works, what to do, and Retry.
- **Reconnecting**: a warning banner and the context line "Showing what baton knew at 10:41:52."

## Do's and Don'ts

### Do

- **Do** start from the view's one question, and let the layout answer it.
- **Do** put people first and name every agent with its person.
- **Do** show a non-code example first; name the work (a section, a table, a finding) before the code.
- **Do** keep one column template per list and let rows share it.
- **Do** cut a value to one line and show it whole on hover and focus.
- **Do** use only role tokens and the spacing scale; check with `dev visual` at 1440 and 390 px, light and dark.
- **Do** give every drag a keyboard path and a "Move to…" menu.

### Don't

- **Don't** open a page with a sentence that reads like a report.
- **Don't** put a card, a box or a grey panel inside a card.
- **Don't** write sentences after chips; put the details in their popover.
- **Don't** use amber for anything but holders and the one primary action.
- **Don't** add a type size, a weight or a spacing value outside the scales.
- **Don't** assume code: no branch column by default, no repository-only empty state, no code icon for a document.
- **Don't** show time per person to anyone else or sort people by output.
