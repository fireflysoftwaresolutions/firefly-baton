# The baton console: screens, states, and copy

This is the design of the v1 console, screen by screen, for the Frontend engineer (Trinity) to build in
`console/projects/console` and `console/projects/baton-ui`. Each screen starts from the task of the person who opens
it, says what they see first, how it is laid out at desktop and phone widths, every state with its copy, and how it
works with a keyboard and a screen reader. The clickable prototypes in [`prototypes/`](prototypes/) show each
screen in its states; open [`prototypes/index.html`](prototypes/index.html).

The board inside Claude and ChatGPT has its own document: [mcp-app.md](mcp-app.md).

Layout, type, spacing, components and interaction follow the design system in [DESIGN.md](../../DESIGN.md), with every
part in its states in [`prototypes/components.html`](prototypes/components.html). Every screen below is built on it in
the prototypes: a page header with a short title, one line of context and at most one primary action; row lists with
one column template each; chips with a label and an icon, their details in popovers; no box inside a card; details in
the 440 px side sheet; dialogs only for actions that affect someone. Where a sketch below and the prototype differ,
the prototype and DESIGN.md win; the sketches give the content and its order.

Sources: the requirements v3 (R16 narrowed to the v1 screens, R25, R37, R38, R40, NFR-11, NFR-12, NFR-13), v7
(R41 to R53, D74, D84) and v11 (R54 to R59, D137 to D152, review 5's H1 to H6, D158, D159, D160), the Product owner's
reviews (C1 to C32, F1 to F11, D93, D94), [ADR 0018](../adr/0018-console-and-mcp-app-build.md), ADRs 0031 to 0046,
[`contracts/openapi.yaml`](../../contracts/openapi.yaml), [`contracts/events.md`](../../contracts/events.md), the
playbooks and schemas in [`contracts/`](../../contracts/README.md), and the identity in
[`brand/`](../../brand/README.md).

## The fixture: EU fee launch first, Payments second (D136)

Every screen shows the same moment, 10:42:05 on Monday, December 21, 2026, in Acme. Its first project is **EU fee
launch** (`acme/eu-fee-launch`), owned by the Payments team, with a mixed team and no assumption of code:

- **People and their agents** (each agent always named with its person, by its own label): Lea Park (lead of the
  Payments team, writing and review, an organization admin in the prototypes) with **Claude Cowork**, her chat agent
  through her Claude connector, a label she chose, and **Claude Code on lea-mbp**; her second computer, lea-studio, has run only her own
  CLI, so it holds no agent. Ana Ruiz (research) with her chat agent, labelled only "Claude" and so named **Claude in
  claude.ai**, and **Claude Code** and **Codex on ana-mbp**; ana-studio holds no agent. Ben Okafor (data analysis) with
  **Codex on ben-xps** and **Claude Cowork**, the label he gave his chat agent through his Claude connector. Cara Lind (lead of the
  Ledger team, software) with Claude Code on the web, stale; Raj Mehta (Ledger team, software, away until Jan 6); Tom
  Nguyen (a Payments member with no agent); Omar Haddad (admin); Ida Novak (auditor); and `ana@old-mac`, a placeholder
  the devkit import made for a name it could not match. The Payments team is Lea (its lead), Ana, Ben and Tom, and
  owns EU fee launch, Fee pricing study, and Payments.
- **Sources:** the SharePoint library **Pricing** (EU fee report.docx with the sections 1 Summary, 2 Market size,
  3 Fees by country and 4 Recommendation); the research corpus **EU fee benchmarks** (version 3, 14 entries, with the
  question `question:eu-fees-de` and the topic `topic:interchange-caps`); the BigQuery dataset `sales.orders` in
  acme-analytics (v12 of Dec 20 with 1,180,442 rows, and v13, recorded today at 10:40); the folder **Pricing share**,
  watched on ana-mbp and ben-xps; and the repository `acme/fee-engine`.
- **Now:** 4 people and 6 agents in EU fee launch, one session each; 6 things in use in 4 sources (7 claims with Ben's wait). Lea's
  Cowork holds 2 Market size and 3 Fees by country, and Ben waits for 3 Fees by country, first in line since 10:31. Ana's Claude holds
  `question:eu-fees-de`; Ben's Codex holds `sales.orders`; Cara's stale session holds `src/fees/caps/**`, which lapses
  at 10:43.
- **Work:** 14 items (`prototypes/fixture-work.js`): 11 open (Ready, In progress, Blocked or In review), 2 of them
  with nobody on them; 2 done in the last 14 days; 1 in the backlog. The work board lists the 11 open and the 2 done
  (13 cards) and says so, **11 open items and 2 done in EU fee launch; 2 have nobody on them**; the list shows the 11
  open and the backlog (12 rows), **11 open items and 1 in the backlog in EU fee launch; 2 have nobody on them**. A
  count says what its screen lists, and open never includes Done (principle 1). The work is in the plan **EU fee
  launch plan** (owned by Lea, approved at version
  4) and the milestones Pricing proposal (due Jan 15, 2 of 10 done, 1 overdue) and Public launch (due Feb 2). In
  progress holds 4, over its limit of 3. EU fee benchmarks (`RS-ii8vx2k4m9pq`, Ana's item) runs the playbook
  Market and desk research, a run of 8 steps that Ana's Claude in claude.ai session owns. Step 6, **Fact check**, is
  running and given to **Ben Okafor · Claude Cowork**, and Ben's Claude Cowork session in EU fee launch runs it with
  the activity **Fact check**; Ana's Claude works beside it on **Rechecks DE and FR fees for step 6**. Its findings
  are DE fees (source changed), FR fees (source missing) and NL fees (passed); Ben's analysis EU fee volumes read v12. Ana asks to take Source review for FR fees;
  Lea decides. The deliverable EU fee report (`DLV-ii8vx3n5p7rs`) is for Lea, due Jan 8.
- **Load:** Ana 4 of 5 open, Ben 3 of 5, Cara 2 of 4, Lea 4 of 5, Raj 1 of 5 and away until Jan 6.

The second project, **Payments** (`acme/payments`), is software only, for the code journeys: Ana Ruiz's pending
handoff of Refunds API (`src/api/**`, `docs/refunds.md`, a run at 3 of 5 steps) to Lea Park, Ben waiting for
`src/api/users.py`, Ben's Codex holding `src/**/*.sql`, and commit `c3d4e5f` to trace. Acme-wide: 10 devices and
connectors, 6 with live sessions. States named `pay…` in the prototypes show Payments.

Who owns a project, everywhere: **the team owns it, and its maintainers are named as Maintained by** (**Owned by the
Payments team · Maintained by Lea Park**). No screen says a person owns a project.

What an agent is, everywhere (R46.9, D528): **one host acting for one person on one device or connector**. Ana's
three Claude Code conversations on ana-mbp are one agent; Claude Code on lea-mbp and on lea-studio would be two; a
device or connector on which no agent has run is no agent and counts none. An agent is **working now** while it has a
live session, active or idle. Every screen counts **agents**, never devices or sessions, and each agent once
(**4 people and 6 agents**); the word session stays in the session sheet and the API. Every screen names an agent by
its own label, the same everywhere (**Lea Park · Claude Cowork**); a chat agent whose label is empty or only its
host's product name ("Claude") is named by its app (**Claude in claude.ai**, D284), and a renamed agent keeps its
place and its counts under the new name.

A chat through the Claude connector is named by its session's surface, never by the host baton guesses (D1039):
claude.ai in a browser, Claude Desktop's chat and Cowork share one connector (D791), so baton cannot tell them apart,
and every such chat has the surface claude.ai. The console therefore never says Cowork for a session or an app. Where
a sentence names such a session it says **your Claude chat** (another person's: **Ben Okafor's Claude chat**), true on
all three; the chat board names its own session **This chat**; a list of choices names the session by its agent,
as everywhere (**Claude in claude.ai, active now**, or the agent's own label). **Claude Cowork** in the demo world is
a label Lea and Ben chose for their chat agents, shown as any label is; a fixture carries it as the agent's label,
never as its app or surface.

## Contents

- [The fixture: EU fee launch first, Payments second (D136)](#the-fixture-eu-fee-launch-first-payments-second-d136)
- [Who opens the console, and for what](#who-opens-the-console-and-for-what)
- [Principles](#principles)
- [Information architecture](#information-architecture)
  - [Why: what today's console tells a newcomer](#why-what-todays-console-tells-a-newcomer)
  - [The module map](#the-module-map)
  - [Where everything goes](#where-everything-goes)
  - [Navigation](#navigation)
  - [Screen anatomy](#screen-anatomy)
  - [Names](#names)
  - [What each role sees first](#what-each-role-sees-first)
- [The shell](#the-shell)
  - [Time control: a past moment](#time-control-a-past-moment)
- [Shared parts](#shared-parts)
- [Screens](#screens)
  - [Live: People](#live-people)
  - [Session sheet and End a session](#session-sheet-and-end-a-session)
  - [Live: In use, and Break a claim](#live-in-use-and-break-a-claim)
  - [History: results and the trace](#history-results-and-the-trace)
  - [History: Standup](#history-standup)
  - [Overview and Project settings](#overview-and-project-settings)
  - [Work: the board and the list](#work-the-board-and-the-list)
  - [Add work item](#add-work-item)
  - [Work item](#work-item)
  - [Run](#run)
  - [Work: Plans and Who does what](#work-plans-and-who-does-what)
  - [Project settings: Agent lessons](#project-settings-agent-lessons)
  - [Inbox](#inbox)
  - [My work](#my-work)
  - [Project settings: Claim rules](#project-settings-claim-rules)
  - [Organization: People, and Remove a member](#organization-people-and-remove-a-member)
  - [Organization: Teams and a team](#organization-teams-and-a-team)
  - [New project](#new-project)
  - [My agents, and the organization's Agents and devices](#my-agents-and-the-organizations-agents-and-devices)
  - [Your data, and the organization's Data requests](#your-data-and-the-organizations-data-requests)
  - [Organization: Work types, playbooks and the registry](#organization-work-types-playbooks-and-the-registry)
  - [Sign in](#sign-in)
  - [Choose an organization](#choose-an-organization)
  - [Approve a device](#approve-a-device)
- [Errors: one sentence per problem type](#errors-one-sentence-per-problem-type)
- [Responsive rules](#responsive-rules)
- [Accessibility](#accessibility)
- [For the Frontend engineer](#for-the-frontend-engineer)
  - [The modules, in one step](#the-modules-in-one-step)
- [Decisions taken in this design](#decisions-taken-in-this-design)

## Who opens the console, and for what

The console is read-mostly in v1 (R16). People change their work through their agents, the CLI and MCP; they open
the console to see the whole picture and to do the few things only a person should do.

| Person | Opens it to | Screens |
| --- | --- | --- |
| Team lead (Lea, writing) | See who and which agents work on what now; decide who does what in a plan and distribute it; answer requests to take work; run the team's people, capacity and away dates; set up a project's milestones and settings; approve a result | Inbox, Live, Work (board, plans), Organization: Teams, Overview, Project settings |
| Researcher (Ana) | Find her research and its run; ask to take a source review; hand a finding to a fact checker; see what a finding rests on | My work, Work (plans), item, run, History |
| Writer (Lea, Ben) | Hold a section of the report; accept a section handed over; keep a lock while drafting in Word; hand a section back | Live, Inbox, In use, item, Work |
| Data analyst (Ben) | See which dataset version an analysis read; wait for a section; take a team's work | In use, item, History, Work (plans) |
| Developer (Cara, Raj) | See who holds a path; free a stuck claim; accept a code handoff; trace a commit | In use, Inbox, History, My agents |
| Organization admin (Omar) | End a stuck session; revoke a device or a token; remove a member; answer a data request; create a team; publish a type or a playbook | Live, Organization: People, Teams, Agents and devices, Data requests, Work types, Sign-in |
| Auditor (Ida) | Trace a result or a commit to the people, agents and sessions behind it, with a reason for older sessions; change nothing | History, Overview, Work |

The one question each screen answers is written at the top of its section. If a screen cannot answer its question
in five seconds, its design is wrong.

## Principles

1. **The answer comes first, in the layout.** Every screen answers its one question with what the reader sees first
   under a short page header: a title and at most one line of context (**4 people and 6 agents in EU fee
   launch**), never a sentence that reads like a report ([DESIGN.md](../../DESIGN.md#page-header)). In Live the
   answer is the people with their amber pills; in the Inbox, what waits first. Every count in the context line is the count of what
   the screen lists under it. Details follow: a row or card, then the page, then a side sheet that keeps the list.
   **A claim count counts claimed resources:** one per resource with all its holders, so a shared claim with two
   holders counts once. The API returns one claim per holder (Payments' 7 claims arrive as 8 rows, because Ben and
   Lea share `docs/architecture.md`); group them by resource before counting. A person's own tally (**2 sessions · 2
   claims**) counts the claims that person holds.
2. **Amber is the baton.** Amber marks the current holder of an exclusive claim and the one primary action of a
   screen, nothing else (brand rule). A person scanning the board finds who holds what by finding amber.
3. **A state is a word, an icon, and a border.** Every state chip shows its label, its icon from
   [`brand/icons/`](../../brand/icons/) and its border style. Color helps; it never carries the meaning alone.
4. **Live, but calm.** Changes arrive within a second (NFR-2) and change in place, without moving the reader's
   focus or scroll. Screen readers hear one summary at most every 10 seconds (**3 claims changed**).
5. **Every action says what it does.** Buttons are named by their result (**Break claim**, **Accept handoff**,
   never **Submit** or **OK**). Each consequential action shows, before it runs, who it affects and what changes for
   them, and asks for the reason the API needs.
6. **Metadata only, and never a ranking of people.** The console shows what sessions report: no keystrokes,
   contents or screens (R27.4). Time per person is shown only to that person, and a total over fewer than 3 people
   reads **fewer than 3 people** (R36.2). No screen sorts people by output.
7. **Other people's words are quoted, with their author.** Reasons, notes, status blocks, comments, and handoff
   context render as plain text with the author's name, never as markup (ADR 0018), with right-to-left text
   isolated.

## Information architecture

The console has seven modules. Each does one job, has one home screen, and uses the same screen anatomy, so a person
always finds three answers in the same places: **whose area** they are in (their own, a project's, or the
organization's), **which module** (the sidebar's current link and the page title), and **what to do next** (at most
one primary action). The structure carries the meaning; no screen needs a paragraph or a tooltip to say what it is.
Prototype: [`prototypes/modules/`](prototypes/modules/index.html), the shell and the home screen of every module on
EU fee launch, in light and dark and at phone width (D244 to D250, revised for D261 to D267).

### Why: what today's console tells a newcomer

Audit `VA-iiade4gxfjtv` captured every destination of today's console on the fixture with `dev visual`, walked three
tasks, and ran the six structure passes. The findings are the evidence for the module map, ranked by impact:

| # | Finding (pass, severity, id) | Evidence | What the module map does |
| --- | --- | --- | --- |
| 1 | **Who works on what is answered on four screens, each with other actions** (S5, P1, VF-iiadyc3xy1j4) | The board's People, the overview's Who works on what (no action), the work board by person (Move to, Give to), a plan's Who does what (More, Reassign) | Responsibility lives only in Work; activity now lives only in Live; Overview links to both and repeats neither |
| 2 | **The project switcher and the page disagree about the project** (S3, P1, VF-iiadyryj5rzl) | The switcher reads EU fee launch while the board shows 12 sessions of all Acme under a Project: All projects chip | One scope control: the place block in the sidebar; every project module follows it; filters never change the project |
| 3 | **Two screens are called Board** (S5, P1, VF-iiadybmsewrc) | The sidebar's Board is who works now; Work's view switch Board is the column board | The presence module is Live; Board is only a view of Work |
| 4 | **Giving a step to someone else takes four steps** (S1, P1, VF-iiadx6srdvq0) | Board, Overview, Plans, the plan, then a hover-only More menu, against a budget of 3 | Work's board by person has **Give to…** on every card and step: two steps from anywhere in the project |
| 5 | **No way to start connecting a machine agent** (S1, P1, VF-iiadyb9qxcx3) | Devices offers only Connect Claude, and nothing once a connector exists; Sign in a device opens only from a terminal | My agents offers two equal choices for everyone, **Connect in your chats** first and **Connect on a computer** second (D262) |
| 6 | **Claims map, Trace and Lessons name the mechanism, not the job** (S3, P1, VF-iiadz7e6hm8f) | Lessons and Trace open on paragraphs that explain themselves; the claims map needs a side note | Live (In use is its second view, D263), History (with **Look up**), and Agent lessons as a page of Project settings |
| 7 | **What waits for you is split in three** (S1, P2, VF-iiadybxlnaqn) | The board shows 3 of 9 and **7 more in your inbox**; a plan shows its own take request card | The Inbox is the only list of what waits; Live shows a wait on the row it concerns |
| 8 | **A project's setup is split** (S2, P2, VF-iiadz829mlgx) | Members, Sources and Settings are overview tabs; Policy and Lessons are sidebar items; Sources and the claims map list the same sources | One Project settings module: General, Members, Sources, Claim rules, Agent lessons |
| 9 | **Personal setup hides in the organization group** (S3, P2, VF-iiadz8saaow2) | Devices opens on Yours and Data requests lists the reader's own, both under Acme | My agents in the reader's own area; Your data in the person menu |
| 10 | **Trace sits in the project group but opens for all Acme** (S3, P2, VF-iiadyreyro8x) | Its siblings link to `/p/acme/eu-fee-launch/…`, Trace to `/trace`, with a Payments commit among its examples | History is scoped to the place; All projects gives auditors the organization-wide history |
| 11 | **A card on the board leaves the project without saying so** (S4, P2, VF-iiadyr3ueall) | **Open the claims map** goes to Payments while the switcher reads EU fee launch | A link into another place names it (**Open in Payments**) and switches the place block visibly |
| 12 | **The project group appears after load and the sidebar jumps** (S4, P2, VF-iiadysuo9ktz) | The inbox first paints with no project group, then inserts seven links | The place block renders from the URL or the last place at first paint, with its five fixed links |
| 13 | **A request to take work has four names** (S5, P2, VF-iiadz9o2b2x1) | Take requested, Ana asks, Asked to take, Request to take work | One name: **asks to take** (chip **Ana asks to take**, kind **Request to take**) |
| 14 | **Trace and Lessons open on an explanation instead of their content** (S6, P2, VF-iiadzkukhqmp) | An empty trace field; no lessons listed when none wait | History opens on the project's results; Agent lessons opens on the project's lessons |

The three tasks, today and with the modules. Each step is a capture: today's in `VA-iiade4gxfjtv`, the modules' in
`VA-iiag7v3et67x`, walked on the prototype (D265). A step count is the screens the journey shows, the start included,
against a budget of 3:

| Task | Today | With the modules |
| --- | --- | --- |
| A team lead sees who works on what in EU fee launch and gives a step to someone else | Board, Overview, Plans, EU fee launch plan, More, Reassign: 4 steps; three screens on the way answer who works on what without an action | Inbox, **Work** (the board by person), **Give to…** on the card or step, whose dialog lists who can take it: 3 screens, 2 actions (`J:mod-lead-give-step`) |
| A person finds what waits for them and hands work over | Board (3 of 9), then Inbox, a row, **Hand it over…**: 3 steps, and the plan shows a fourth list | **Inbox**, the console's home, a row, **Hand it over…**: 3 screens, 2 actions; nothing else lists what waits (`J:mod-person-handover`) |
| An organization admin connects a new agent device | Devices offers Connect Claude only; for a machine the admin must already know `baton login` | Inbox, **My agents**, **Connect on a computer**: the command to copy and the approval page it leads to, 3 screens, 2 actions (`J:mod-admin-connect-agent`) |

On a phone each journey that changes module adds the menu sheet: Menu, Work, Give to…, and Menu, My agents, Connect
on a computer, 3 taps each; the handover stays at 2. The menu sheet is the phone's sidebar, and a bottom bar would
cost chrome on every screen to save that tap (`VF-iiagrs5bosmo`, closed).

The 14 findings on the prototype (D265), each checked on the prototype's captures in `VA-iiag7v3et67x`. All 14 hold,
so each is **fixed** in `VA-iiade4gxfjtv` with this evidence; devkit marks a finding verified only on its own recipe,
which is today's console, so `dev visual verify VA-iiade4gxfjtv` on the built console turns them verified before
release:

| # | Finding | State | Prototype evidence |
| --- | --- | --- | --- |
| 1 | Who works on what on four screens (VF-iiadyc3xy1j4) | Holds | Overview links to Work and Live and lists no one (`VC-iiagdmyi9z2r`); Live People (`VC-iiagdskv4v42`); Work by person (`VC-iiagzuh9limu`) |
| 2 | The switcher and the page disagree (VF-iiadyryj5rzl) | Holds | The place block is the only scope; All projects pages read **All projects** in block and trail (`VC-iiage9ho64hf`, `VC-iiageg9wpne6`); another project's page never shows EU fee launch's content (`VC-iiah9n3g2ce4`) |
| 3 | Two screens called Board (VF-iiadybmsewrc) | Holds | Live has the `radio` icon and the header pill reads **Up to date** (D264); Board is a Work tab (`VC-iiagdskv4v42`, `VC-iiagzuh9limu`) |
| 4 | Giving a step takes four steps (VF-iiadx6srdvq0) | Holds on a card | 3 screens, 2 actions; the ⇄ shows on every card with its tooltip (`VC-iiah01p849yo`, `VC-iiah0a1jg9ow`, `VC-iiagk9jivyoh`). A plan's step opens the same dialog from Work, Plans, which the module prototype does not draw; walk it on the build |
| 5 | No way to connect a machine agent (VF-iiadyb9qxcx3) | Holds | **Connect on a computer** on My agents, `baton login` to copy (`VC-iiah2sn82zkg`, `VC-iiah2z83nvt4`) |
| 6 | Names of the mechanism (VF-iiadz7e6hm8f) | Holds | Live with In use (`VC-iiage5x7qi0f`), History with Look up (`VC-iiagedovoqdc`), Agent lessons in Project settings (`VC-iiah8eo42ljp`) |
| 7 | What waits is split in three (VF-iiadybxlnaqn) | Holds | The Inbox lists all 7, the lessons request included (`VC-iiagzncv0y40`); Live shows the wait on Ben's row only (`VC-iiagdskv4v42`) |
| 8 | Project setup is split (VF-iiadz829mlgx) | Holds | Project settings' five tabs; the Overview has none (`VC-iiagekq81olf`, `VC-iiagdmyi9z2r`) |
| 9 | Personal setup in the organization (VF-iiadz8saaow2) | Holds | My agents in the reader's own area (`VC-iiah2sn82zkg`); Your data in the person menu (`VC-iiah8lqmfgb3`) |
| 10 | Trace is the organization's (VF-iiadyreyro8x) | Holds | History follows the place (`VC-iiagedovoqdc`); All projects gives the organization's (`VC-iiageg9wpne6`) |
| 11 | A link leaves the project silently (VF-iiadyr3ueall) | Holds | My work's **Open Work in Payments**; the block reads Payments after it (`VC-iiah86oh08k1`, `VC-iiah9n3g2ce4`) |
| 12 | The sidebar jumps while loading (VF-iiadysuo9ktz) | Holds | The place block and its five links paint with the skeleton (`VC-iiah8iiqxj93`) |
| 13 | A request to take work has four names (VF-iiadz9o2b2x1) | Holds | **Ana asks to take** on the card (`VC-iiagzuh9limu`) and in the Inbox (`VC-iiagzncv0y40`); this document now says the same everywhere |
| 14 | Trace and Lessons open on an explanation (VF-iiadzkukhqmp) | Holds | History opens on 5 results (`VC-iiagedovoqdc`); Agent lessons opens on what waits and the 11 its agents follow (`VC-iiah8eo42ljp`) |

The walk also found eleven defects in the prototype itself, ten fixed and verified on their recipes (the place
switcher's spoken name, a lane heading's script error, the Give to… tooltip that vanished on scroll, Esc on a sheet
beside the content, the connector address breaking, the All projects line, the In the way list, a last word alone,
Has it now dimmed, and a loading skeleton that read as headings and rows). One is open for the build: on a phone the connection status shows nowhere (`VF-iiagqzhyyjvj`).

### The module map

| Module | Scope | Its one job, and for whom | Objects it owns | Primary actions | Home | Views and pages |
| --- | --- | --- | --- | --- | --- | --- |
| **You** | Personal | Every person: what waits for me, what am I responsible for, and which agents act for me | Inbox items (handoffs, handoff requests, requests to take, approvals, decisions, lessons to confirm, mentions, notices); the reader's work across projects; the reader's devices and connectors | **Hand it over…**, **Accept handoff**, **Answer** (in an inbox item's sheet); **Connect in your chats** and **Connect on a computer**, two equal choices (D262) | **Inbox**, which is also the console's home | Inbox (To you, Sent by you, Done), My work, My agents; the person menu holds Your data |
| **Overview** | One project | Everyone who can see the project: what is this project, and where does it stand? | The project's identity and its handoff note | None of its own: its three answers lead into Work and Live | The project's front page | — |
| **Work** | One project (Work across all projects comes in the next release, D261) | A team lead and every contributor: what has to be done, who is responsible for each part, and what is in the way? | Work items, the steps of their runs, plans, milestones | **Add work item**, **Start a run…**, **Give to…**, **Distribute…** (on a plan) | Board, grouped by person | Board, List, Plans, Milestones; an item, a run, a plan |
| **Live** | One project, or All projects | A team lead and every member: who and which agents work right now, what does each hold, and who waits? | Agent sessions, claims (the parts people hold, shown as the amber baton), waits | **Hand it over**, **Ask for a handoff**, **Break claim…** (on a row or a part), **End session…** (in its sheet) | People | People, In use (D263) |
| **History** | One project, or All projects | An auditor, a lead, anyone after a result: what did the project produce, who and what made each result, and what did each person do on a given day? | Results (deliverables, documents and their sections, dataset versions, findings, commits), traces, the journal, a day's standup | **Look up** (on Results) | Results, newest first | Results, Standup (D930); a result's trace |
| **Project settings** | One project | Maintainers change it, everyone reads it: how does this project work, who is in it, where does its work live, and what do its agents follow? | Name, team, time zone and state; members and roles; sources; claim rules; agent lessons | **Save changes** (only while a page has a change), **Connect a source**, **Confirm for the team** | General | General, Members, Sources, Claim rules, Agent lessons |
| **Organization** | Acme | Admins change it, everyone reads it: who is in Acme, in which team, and what does every project share? | People, teams, every device and connector, work types and playbooks, data requests | **Remove a member…**, **New team**, **Revoke…**, **Publish version…**, **Approve the erasure** | People | People, Teams, Agents and devices, Work types, Data requests, Sign-in (admins) |

What each module is not: Overview lists no people and no work (it links); Live assigns nothing (that is Work) and
lists no inbox items (a wait shows on its own row); Work shows no live sessions (a card names its agent and links to
Live); History changes nothing; the Organization shows no project's work.

### Where everything goes

Every destination of today's console has one new home; nothing is left without one.

| Today | New home | Route (D247) |
| --- | --- | --- |
| Board (`/board`), its People | Live, People | `/projects/:org/:project/live` |
| Board, its Needs you cards | You, Inbox (Live keeps a one-line wait note on the row it concerns) | `/inbox` |
| My work (`/work`), a column board of the reader | You, My work, a list grouped by project | `/my-work` |
| Inbox (`/inbox`, `/inbox/:id`) | You, Inbox; also the console's home (`/`) | `/inbox`, `/inbox/:id` |
| Overview (`/p/:owner/:repo`) | Overview | `/projects/:org/:project` |
| Overview, its Who works on what | Work, the board by person (and Live for who is active now) | `/projects/:org/:project/work` |
| Overview tab Milestones (`/p/…/milestones`) | Work, Milestones | `/projects/:org/:project/work/milestones` |
| Overview tab Members (`/p/…/members`) | Project settings, Members | `/projects/:org/:project/settings/members` |
| Overview tab Sources (`/p/…/sources`), and Where the work lives | Project settings, Sources | `/projects/:org/:project/settings/sources` |
| Overview tab Settings (`/p/…/settings`) | Project settings, General | `/projects/:org/:project/settings` |
| Work (`/p/…/work`), the work list (`/p/…/items`) | Work, Board and List | `/projects/:org/:project/work`, `/projects/:org/:project/work/list` |
| A work item (`/items/:id`), a run (`?run=`) | Work, its object pages; a run is its item's Run tab (D421) | `/items/:id`, `/items/:id/run`, `/runs/:run` |
| Plans (`/p/…/plans`) | Work, Plans | `/projects/:org/:project/work/plans` |
| A plan (`/plans/:id`, `/text`, `/changes`) | Work, its object page; its Needs you cards move to the Inbox | unchanged |
| Claims map (`/p/…/claims`) | Live, In use | `/projects/:org/:project/live/in-use` |
| Trace (`/trace`) | History; a trace opens from a result | `/projects/:org/:project/history`, `/history` for All projects |
| The standup, `baton standup` only (no console screen) | History, Standup (D930) | `/projects/:org/:project/history/standup?day=`, `/history/standup?day=` for All projects |
| Lessons (`/p/…/lessons`) | Project settings, Agent lessons | `/projects/:org/:project/settings/lessons` |
| Policy (`/p/…/policy`) | Project settings, Claim rules | `/projects/:org/:project/settings/claim-rules` |
| Teams (`/teams`, `/teams/:team`), New project | Organization, Teams; New project also in the place menu for leads and admins | `/org/teams`, `/org/teams/:team` |
| Members (`/members`) | Organization, People | `/org/people` |
| Devices and connectors (`/devices`), Yours | You, My agents | `/my-agents` |
| Devices and connectors, Everyone's | Organization, Agents and devices | `/org/devices` |
| Data requests (`/data-requests`), your own | Person menu, Your data | `/my-data` |
| Data requests, everyone's (admins) | Organization, Data requests | `/org/data-requests` |
| Types and playbooks (`/definitions`, its types and playbooks) | Organization, Work types | `/org/work-types`, `/org/work-types/playbooks`, `/org/work-types/:key`, `/org/work-types/playbooks/:namespace/:name` |
| Sign in, Choose an organization, Approve a device, Confirm a request, Signed in again | Gates outside the modules, without the shell | unchanged |

### Navigation

The sidebar has three zones, told apart by their structure, not by headings:

```text
┌ sidebar, 240 px ───────────────┐      ┌ the same sidebar in the organization ┐
│ (LP) Lea Park                  │      │ (LP) Lea Park                         │
│  ✉ Inbox                     6 │      │  ✉ Inbox                            6 │
│  ☑ My work                     │      │  ☑ My work                            │
│  ⚙ My agents                   │      │  ⚙ My agents                          │
│                                │      │                                       │
│ ┌────────────────────────────┐ │      │ ┌───────────────────────────────────┐ │
│ │ [EU] EU fee launch       ▾ │ │      │ │ (⌂) Acme                        ▾ │ │
│ │      Payments team         │ │      │ │     Organization, 9 people        │ │
│ │ ────────────────────────── │ │      │ │ ───────────────────────────────── │ │
│ │  ⌂ Overview                │ │      │ │  ⚇ People                         │ │
│ │  ▦ Work                    │ │      │ │  ⚇ Teams                          │ │
│ │  ◉ Live                    │ │      │ │  ▭ Agents and devices             │ │
│ │  ⟲ History                 │ │      │ │  ≋ Work types                     │ │
│ │  ⚙ Settings                │ │      │ │  ⎙ Data requests                  │ │
│ └────────────────────────────┘ │      │ └───────────────────────────────────┘ │
│                                │      │                                       │
│ ────────────────────────────── │      │ ───────────────────────────────────── │
│  ⌂ Acme          Organization  │      │  ← Back to EU fee launch              │
└────────────────────────────────┘      └───────────────────────────────────────┘
```

- **Your own area**, at the top on the sidebar's own background: the reader's avatar and name, then **Inbox** with
  its count, **My work** and **My agents**. It is the same in every place, so it never reads as part of a project.
- **The place block**, one framed surface (`--surface`, a 1 px `--line` border, `--radius-md`): its top is the place
  switcher, a tile, the place's name and one line under it (the team, or **Organization, 9 people**), and a chevron;
  under a hairline, the place's links. A project always lists the same five modules in the same order; the
  organization its five pages. The tile's shape tells the kind of place: a rounded square with the project's
  initials, a circle with the `building-2` icon for the organization, and the `layers` icon for All projects.
- **The foot** leads to the other place: **Acme · Organization** from a project, **Back to EU fee launch** from the
  organization (the last project), then **Collapse sidebar**.
- **The place menu** (a popover from the block's top, light dismiss): **Find a project**; **Your projects**, each with
  its team and state; **Other projects you can see**; **All projects** (Live and History across Acme);
  **Acme organization**; and **New project** for a team's leads and admins. Choosing a project keeps the module and
  its view (Live, In use in EU fee launch becomes Live, In use in Payments); a module the new place does not
  have opens its home.
- **All projects** is a place: its block reads **All projects** with the `layers` tile and the line **4 in Acme**,
  and lists Live and History only (D261): Overview and Project settings need one project, and Work across every
  project, a board of every Acme item by person, comes in the next release (F-iiafmb4wz6fk). Live there lists one
  row per project with who works now and the first wait (**2 of 4 projects have people working now; Ben waits for 3
  Fees by country**); History lists every project's results with a Project column (**7 results across Acme in the
  last 14 days**). Organization admins and auditors start there;
  everyone else starts in their team's first active project. The console remembers the last place per browser.
- **The place block is the only scope control.** The header has no project switcher; filters narrow what a module
  lists inside its place and never change the place.
- **It never jumps.** The block renders from the URL, or the last place, at first paint with its name and its five
  links; the team line and counts fill in after. A link into another place names it (**Open in Payments**) and the
  block changes visibly when it is followed.
- **Current link:** `aria-current="page"`, the `--selected` background and a semibold label, as before. Each zone is
  a `<section>` with its accessible name (**You**, **Project EU fee launch**, **Acme organization**), so a screen
  reader hears the same structure a sighted reader sees.
- **Collapsed rail (64 px):** your own icons, a divider, the place's tile (a button that opens the place menu), the
  place's icons, the foot's icon; every icon has its tooltip and accessible name.
- **Phone (below 760 px):** the menu button opens the same three zones as a sheet from the left; each page's trail
  names the place, so the place is never only in the hidden sidebar.
- **Keyboard shortcuts:** `g i` Inbox, `g m` My work, `g o` Overview, `g w` Work, `g l` Live, `g h` History, `g s`
  Project settings, `p` the place menu, `/` search, `?` the list.

The links, their icons (`tokens.icons.ui`, from `brand/icons/`) and who sees them:

| Zone | Link | Route | Icon | Who sees it |
| --- | --- | --- | --- | --- |
| Your own | Inbox, with its count | `/inbox` | `inbox` | everyone |
| Your own | My work | `/my-work` | `list-checks` | everyone |
| Your own | My agents | `/my-agents` | `bot` | everyone |
| Project | Overview | `/projects/:org/:project` | `house` | everyone who can see the project |
| Project | Work | `/projects/:org/:project/work` | `square-kanban` | same |
| Project | Live | `/projects/:org/:project/live` | `radio` | same |
| Project | History | `/projects/:org/:project/history` | `history` | same; auditors everywhere |
| — | A day's standup, History's second view (D930) | `/projects/:org/:project/history/standup?day=2026-12-18` | `history` | as History |
| Project | Settings (Project settings) | `/projects/:org/:project/settings` | `settings` | same (read); maintainers and admins change it |
| Organization | People | `/org/people` | `users` | everyone (read); admins add and remove |
| Organization | Teams | `/org/teams` | `users-round` | everyone (read); admins create teams; leads manage their team |
| Organization | Agents and devices | `/org/devices` | `laptop` | admins |
| Organization | Work types | `/org/work-types` | `layers` | everyone (read); admins publish types; maintainers publish their projects' playbooks |
| Organization | Data requests | `/org/data-requests` | `file-lock` | admins |
| Organization | Sign-in | `/org/sign-in` | `key-round` | admins |
| Foot | Acme · Organization, or Back to the last project | `/org/people`, the project | `building-2`, `arrow-left` | everyone |
| Person menu | Your data | `/my-data` | `file-lock` | everyone |
| — | A run, the Run tab of its item, with its run controls (D421, D1122) | `/items/:id/run` (a step: `?step=8`), also `/runs/:run` | `route` | as its item |
| — | Sign in, Choose an organization (D160), Approve a device | `/sign-in`, `/choose-organization`, `/device?code=:userCode` | — | signed out, or signed in from the CLI's link |

### Screen anatomy

Every screen has the same header, in this order, so the five-second answer is always in the same place:

```text
EU fee launch › Work                                      [⟲ Now ▾]  [secondary]  [Primary action]
3 Fees by country
✎ Writing · DOC-ii8w0c3fbyxa · (▶ In progress) · Lea Park · Claude Cowork · due Jan 9
[ Details | Run | Changes ]                                        (views, when the screen has them)
────────────────────────────────────────────────────────────────────────────────────────────────────
content
```

- **Where am I:** the sidebar's current link, the **trail** and the **title**. The trail (12 px label, muted) names
  the place on a home screen (**EU fee launch**) and the place and module on an object (**EU fee launch › Work**).
  Where the screen has an ancestor page, it is a `nav` named **Breadcrumbs** holding an `ol` of ancestor links, the
  separators drawn in CSS (`content: "›" / ""`) so screen readers skip them; the title is the current page. On a
  screen with no ancestor page (the reader's own pages, the organization's People, Overview) it is a plain scope
  label: **You**, **Acme organization**, **Project overview**. The title (`h1`, 20 px)
  names the screen: the module on its home (**Work**), the object on an object page (**3 Fees by country**), the
  project on Overview (with the trail **Project overview**).
- **What state is it in:** the line under the title. On an object it is the **identity line**: kind icon and kind,
  id, the state chip, who is responsible (person first, then the agent) and the due date. On a home it is the
  **context line**, which counts what the screen lists (principle 1).
- **What can I do next:** at most one primary action, named by its result, at the end of the page actions; the time
  control first where the screen has one; secondaries between them.
- **Views** of the same thing are tabs under the header (Work: Board, List, Plans, Milestones; Live: People, In
  use; Project settings: its five pages). Another object is never a tab; it is a link or a sheet.

One template per kind of screen:

| Kind | Screens | Header | Body | States beyond full |
| --- | --- | --- | --- | --- |
| **Module home** | Inbox, My work, My agents, Overview, Work, Live, History, Project settings, People | Trail: the place. Title: the module. Context line. The module's primary | The module's one list or board; Overview alone has three answer cards and the handoff note | **Empty** (what shows here, and the one action that starts it), **loading** (the same layout in the skeleton tone, `aria-busy`, inert and hidden from assistive technology, with no headings and no pointer cursor; the context line's status is the one announcement), **error** (a danger banner: what went wrong, what still works, **Try again**) |
| **List or board** | Work's Board and List, Live's In use, History's Results, People, Agents and devices | As a home, then Group and Filter before the primary; applied filters as chips under the header | One column template for the head and every row, or the board's columns and lanes | **No match** (names the filters, **Clear filters**); **partial** (rows load, a part fails, with its own **Try again**) |
| **Object detail** | A work item, a plan, a team, a person, a work type, a result's trace | Trail: place › module. Title: the object. Identity line. One primary | Sections in reading order; details in the 440 px side sheet | **Not found**, **no access** (says who can give it), **did not exist then** (a past moment) |
| **Timeline** | A result's trace, an item's or a plan's Changes, any screen at a past moment | Trail, title and identity of the subject; the time control | One ordered list with the time first, newest first; a trace reads in its own direction | **Nothing recorded yet**; **older than retention** (the oldest moment it can show) |
| **Settings** | Project settings' five pages, the organization's settings | Trail: the place. Title: **Project settings**. Its pages as tabs | One column of sections at the reading width; a save bar only while a page has a change | **Read only** (one line: who can change it), **unsaved changes** (asked on leave), **saved** (a toast) |

### Names

A newcomer can say what each one is for from its name. Domain words (claim, handoff, baton) stay only where the
module shows what they mean.

| Name | What it is for, in the reader's words | Replaces | Domain words it shows, and how |
| --- | --- | --- | --- |
| **Inbox** | What waits for me | Inbox, the board's and plans' Needs you | handoff: a row says who hands what to whom |
| **My work** | What I and my agents are responsible for, in every project | My work's column board | — |
| **My agents** | The agents that act for me and where they run, each under its computer or my chats | Devices and connectors (Yours) | connector: a chat app connected to baton |
| **Overview** | What this project is and where it stands | Overview | — |
| **Work** | What has to be done, and who does each part | Work, Plans, the overview's Milestones | plan, milestone, step, each a view or a line of the work |
| **Board** | The work in columns, a lane per person | The work board (Board now exists only here) | — |
| **Live** | Who works right now, and what each one holds; only the module, never a status (D264) | Board (presence), Claims map | claim: the amber pill on a person's row is the part they hold, the baton |
| **In use** | The same moment, read by document, dataset or path: what is in use, by whom, and who waits (D263) | Claims map, Parts held | claim, wait: each part shows its holder and who waits |
| **Up to date** | The header's connection status: **Up to date**, **Reconnecting…** or **Offline** (D264) | the header's Live | — |
| **History** | What the project produced, and who and what made each result | Trace | trace: opening a result shows what it came from; **Look up** finds one by name, version or commit |
| **Project settings** | How this project works | The overview's tabs, Policy, Lessons | — |
| **Claim rules** | What happens when two agents want the same part, and what agents claim | Policy | claim, shown in Live |
| **Agent lessons** | What this project's agents have learned and follow | Lessons to confirm | — |
| **Organization** | Who is in Acme, and what every project shares | The Acme group | — |
| **People** | Who is in Acme, in which team, with which role | Members | — |
| **Agents and devices** | Every machine and chat app that acts for someone in Acme | Devices and connectors (Everyone's) | — |
| **Work types** | The kinds of work Acme has, their templates and their playbooks | Types and playbooks | playbook: the steps a kind of work follows |
| **Your data** | A copy of my data, or its erasure | Data requests (your own) | — |
| **Give to…** | The one action that changes who does a card, an item or a step | Reassign…, Move to's Give to, Assign… | — |
| **asks to take** | The one name of a request to take work | Take requested, Ana asks, Asked to take, Request to take work | — |
| **Owned by**, **Maintained by** | The team that owns a project, and the people who maintain it | Owned by Lea Park | — |
| **agents** | What every count of agents says on screen (**4 people and 6 agents**): one host acting for one person on one device or connector, counted once whatever its number of sessions; a device with no agent counts none (R46.9) | agent sessions, devices as agents | session: in the session sheet only |

### What each role sees first

| Person | Opens on | Then |
| --- | --- | --- |
| Team lead (Lea) | Inbox | Live and Work of her team's project, in two clicks from the place block |
| Researcher, writer, data analyst (Ana, Ben) | Inbox | My work, then Live before they start a part |
| Developer (Cara, Raj) | Inbox | Live, In use, before claiming a path |
| Organization admin (Omar) | Inbox | The organization, from the sidebar's foot |
| Auditor (Ida) | Inbox, with the place All projects | History |

The console hides actions the reader cannot take and says why where the absence would confuse: Live's In use
shows **Only maintainers of Payments and admins can break claims** in the part's sheet instead of a missing button.
The server decides; the console only follows `GET /v1/me` and the project role. A refused action (403) still shows
the error copy below, because rights can change while a page is open.

Project keys are part of the URL (`/projects/acme/payments/live/in-use`), so a link copied from the console or the CLI
opens the same view. Filters are query parameters (`/projects/acme/payments/live?team=payments&person=me`), so a
filtered view can be shared.

Not in the v1 console (R16.6, R16.4, D141): editing an item's fields (and so moving a card to another plan, milestone
or priority), writing a plan, the project report (R31.3) and accounting screens (the standup is History's second view), invitations, retention, integrations, and turning
surfaces on or off. The console creates two things (D186): a work item, with its template's required fields and
sections ([Add work item](#add-work-item)), and, for a team's leads and admins, a project ([New
project](#new-project)). Where a person would look for something it does not do, the screen says how to do it today,
with the command to copy: **To change this item, run `baton task edit DOC-ii8w0c3fbyxa`
or ask your agent.**

## The shell

```text
┌─────────────────────────────────────────────────────────────────────────────────────────────────┐
│ [firefly | baton]  [⌕ Search or jump to   ⌘ K]                               ● Up to date  (LP) │  56 px
├─────────────────────────┬───────────────────────────────────────────────────────────────────────┤
│ (LP) Lea Park           │   EU fee launch                                                       │
│  ✉ Inbox              7 │   Live                                   [⟲ Now ▾]  [Filter]          │
│  ☑ My work              │   4 people and 6 agents in EU fee launch                              │
│  ⚙ My agents            │   [ People 4 | In use 6 ]                                             │
│ ┌─────────────────────┐ │   ─────────────────────────────────────────────────────────────────   │
│ │[EU] EU fee launch  ▾│ │   content                                                  ┌─sheet─┐  │
│ │     Payments team   │ │                                                            │ detail│  │
│ │ ─────────────────── │ │                                                            │       │  │
│ │  ⌂ Overview         │ │                                                            └───────┘  │
│ │  ▦ Work             │ │                                                                       │
│ │  ◉ Live             │ │                                                                       │
│ │  ⟲ History          │ │                                                                       │
│ │  ⚙ Settings         │ │                                                                       │
│ └─────────────────────┘ │                                                                       │
│ ─────────────────────── │                                                                       │
│  ⌂ Acme    Organization │                                                                       │
│  ⇤ Collapse sidebar     │                                                                       │
└─────────────────────────┴───────────────────────────────────────────────────────────────────────┘
  240 px                    content max 1600 px, margin 32 px, gutter 24 px; sheet 440 px
```

The second state is the software project: the place block reads **Payments**, its five links lead to Payments'
modules, and nothing else in the shell changes. The third is the organization: the block reads **Acme**, with People,
Teams, Agents and devices, Work types and Data requests, and the foot reads **Back to EU fee launch**
([Navigation](#navigation)).

- **Header (56 px):** the compact lockup (`brand/logos/firefly-baton-compact-*.svg`) links to the Inbox, the
  console's home; search, **Search or jump to** (opens with `/`, `⌘ K` or `Ctrl K`; searches items, comments, notes, plans and lessons the reader may see, R25.7;
  its results panel is under [Search results](#search-results)); the connection status; the
  person menu (name and organization role, **Your data**, theme Light, Dark or System, keyboard shortcuts, Sign
  out). From 760 px up the header has no inbox button (D845): the sidebar's **Inbox** carries the open count, and
  the 64 px rail keeps it as a badge on the Inbox icon, so the count shows once on every screen.
- **Connection status** (one place for the whole console, `GET /v1/stream`). It says whether the screen is current,
  never **Live**: Live is only the module's name (D264). A steady dot in `--session-active-solid`, never the `radio`
  icon, which is the Live module's:

  | State | Shows | Screen reader (polite, once) |
  | --- | --- | --- |
  | Up to date | the steady dot, **Up to date** | — |
  | Reconnecting | `reconnecting` icon, **Reconnecting…**, and the time of the last event under the page answer: **Showing what baton knew at 10:41:52.** | **Live updates paused. Reconnecting.** |
  | Reloading | **Catching up…** while the page reloads after more than 2 hours of missed events (`stream.reload`) | **Catching up with the latest changes.** |
  | Offline | `offline` icon, **Offline**, with a banner: **You are offline. The page shows what baton knew at 10:41:52 and updates when you are back.** | **You are offline.** |
  | Read-only | Banner: **baton is read-only right now. You can look around; claims, handoffs and breaks wait until it is back.** (503 `unavailable` on a write) | Announced with the banner |

- **Sidebar (240 px, a 64 px rail; [DESIGN.md](../../DESIGN.md#navigation)):** three zones told apart by structure:
  your own area, the framed place block whose top is the place switcher, and the foot that leads to the other place
  ([Navigation](#navigation)). The current item has `aria-current="page"`, the `--selected` background and a
  semibold label; no side bar or amber (amber stays for holders). Collapsing keeps icons with tooltips and accessible
  names.
- **Phone (below 760 px):** the sidebar becomes a menu button in the header that opens it as a sheet from the left;
  the header keeps the mark, search as an icon button, the person menu, and gains the inbox button with its open
  count, the one place the count shows while the sidebar is closed (D845); the page's trail names the place. The connection status moves under the page answer as one caption line with its dot (**Up to date**,
  **Reconnecting…**, **Offline**); the prototype does not draw it yet (`VF-iiagqzhyyjvj`).
- **Sheets:** details open in a side sheet on the right (440 px; full screen below 760 px). From 1100 px up it is a
  non-modal `<dialog>` opened with `show()`, and the content area gives up the sheet's width while it is open
  (`margin-right: 440px`), so nothing focusable sits under it (WCAG 2.4.11). Below 1100 px there is no room beside
  the content, so the sheet opens with `showModal()` and the page behind is inert. Either way it has a visible
  close button and `Esc`. The URL gains the record (`/board?session=ses_…`) so a sheet can be
  linked and the browser's back closes it. Focus moves to the sheet's heading and returns to the row that opened it.
- **Dialogs:** consequential actions open a native modal `<dialog>` (`command="show-modal"` or `showModal()`, with
  no `role` or `aria-modal` added): a question as the `h1` title (`aria-labelledby`), the consequences as a short
  list, the reason field the API needs, then the action button named by its result and a **Keep …** or **Cancel**
  button. `autofocus` goes on the reason field, or on the safe button when there is no field. The page behind
  does not scroll (`overscroll-behavior: contain` on the dialog and its backdrop).
- **Toasts:** one at a time, bottom right (bottom center on phones), 6 seconds, paused on hover and focus, with an
  action when one makes sense (**Claim broken. Ben Okafor holds `src/api/users.py` now.**). The person a toast names
  is computed from each waiter's own request, never from the claim that ended. Announced politely; errors are never only a toast.
- **Session expiry (WCAG 2.2.1):** two minutes before the console session ends, a dialog: **Your session ends in 2
  minutes. Stay signed in to keep working.** with **Stay signed in** and **Sign out**. When it ends: the sign-in page
  with **You were signed out after 12 hours. Sign in again to go back to Live.** and the same route after
  sign-in.
- **Keyboard shortcuts:** `/` search, `g i` Inbox, `g m` My work, `g o` Overview, `g w` Work, `g l` Live, `g h`
  History, `g s` Project settings, `p` the place menu, `?` the list, `Esc` closes the top sheet or dialog. They work only when focus is not in a field, and the person
  menu has **Keyboard shortcuts: on | off** (WCAG 2.1.4).

### Time control: a past moment

**The question:** what did this look like at a moment that has passed, and who did what then? (R51.7, AC-235)
**Reader:** Lea after an incident (**what held `src/api/**` at yesterday's end of day?**); Ida tracing a release;
anyone reading a run as it stood before a change. **Where:** Live (People and In use), a work item, a run
and History (its Standup view has a day control instead, and keeps a moment a link carries). Every other screen shows only now. **Reads:** every read of those screens with `as_of` (a journal position, or
an RFC 3339 time that resolves to one); the answer's `Baton-Journal-Position` and `Baton-As-Of`; `GET /v1/meta` for
`journal.oldest_as_of`, `journal.retention_months` and `journal.legal_hold`.

**The control** sits in the page actions of those five screens, before the other actions: a button with the `history`
icon reading **Now** (accessible name **Show a past moment, now showing the present**); in the past it reads the moment,
**Dec 20, 17:00**. It opens a popover (`popover`, anchored under the button, light dismiss):

```text
Show a past moment
  Date  [ 2026-12-20 ]  Time  [ 17:00 ]  CET
  or a journal position  [            ]
  Quick picks   1 hour ago · Today at 00:00 · Yesterday at 17:00
  baton keeps 13 months: from Nov 21, 2025, 10:42.
                                              [Back to now]  [Show this moment]
```

- The date and time are native `date` and `time` inputs in the reader's time zone, named once after them. A journal
  position is a whole number; typing one empties the date and time, and the other way round. **Show this moment** is
  the popover's primary; **Back to now** appears only while the screen shows the past.
- The retention line follows `GET /v1/meta` and is hidden while a retention refusal shows, which says the same; under a legal hold it reads **Acme is under a legal hold, so baton keeps
  everything since Mar 3, 2025.**
- The moment goes into the URL as `as_of=2026-12-20T17:00:00+01:00` (or `as_of=1204330`), so a link opens the same
  past. Links between those screens keep it, the sidebar's Live and History included, so a lead who
  reads Live as of yesterday 17:00 opens In use at the same moment; every other link drops it, the lockup
  included, and that screen opens at now.

**The banner.** While the screen shows the past, a banner fills the shell's second row, under the header and across
the whole width (sidebar and content), sticky under the header. It is the first thing on the page and stays in view:

```text
┌──────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│ [firefly | baton]  [⌕ Search or jump to  ⌘ K]                                   ❚❚ Paused  (LP)          │ 56 px
├──────────────────────────────────────────────────────────────────────────────────────────────────────────┤
│ ⟲ As of Dec 20, 17:00 (journal position 1,204,330). This is EU fee launch as it was then;                 │ 48 px
│   nothing here can be changed.                                     [Pick another moment]  [Back to now]   │
├───────────────┬──────────────────────────────────────────────────────────────────────────────────────────┤
│ sidebar       │ Board                                                     [⟲ Dec 20, 17:00 ▾] [Filter ▾]   │
```

- Size and place: a full-width shell row, rendered with the page's first paint from the URL's `as_of` (never inserted
  after load, which would push the content down), absent (0 px, not hidden) at now; 48 px tall from 760 px up (padding 8 px
  and the content gutter of 32 px, the 20 px `history` icon, the sentence, two 32 px buttons on the right). Below 760
  px only one 48 px line is sticky: the `history` icon, **As of Dec 20, 17:00** in strong text, and **Back to now** (a
  44 px target) at the line's end. The sentence (**This is EU fee launch as it was then; nothing here can be
  changed.**) and **Pick another moment** sit below that line, outside the sticky part, and scroll away with the page
  head, so while the reader scrolls, the header and the banner take 104 px of a phone's height, not 165. The shell exposes the sticky part's height as `--layout-as-of` (`0px` at now, 48 px on a phone) and adds it
  to every sticky offset: `scroll-padding-top`, the sidebar's top and height, sticky toolbars and board heads, and the
  side sheet's top inset.
- Look: `--info-bg` with `--info-ink`, a 1 px bottom border in `--claim-shared-edge`, never amber (amber is the
  holder) and never a warning: showing the past is a choice, not a problem.
- Copy: **As of Dec 20, 17:00 (journal position 1,204,330). This is EU fee launch as it was then; nothing here can
  be changed.** In Payments: **…This is Payments as it was then…**. On a work item: **…This is RS-ii8vx2k4m9pq as it was then…**; on a run: **…this run as it was then…**; on
  the trace: **…the trace as it was then…**. The time is the commit time of the position the answer reflects
  (`Baton-As-Of`), never the time the reader typed: picking 17:00:30 when the last change before it committed at
  16:58:12 shows **As of Dec 20, 16:58 (journal position 1,204,330)** and, under the banner sentence, **The last change
  before 17:00:30.**
- Buttons: **Pick another moment** (secondary) reopens the popover; **Back to now** (secondary) drops `as_of`, reloads
  the screen at now, removes the banner, and moves focus to the page's `h1`. `Esc` never triggers it, so a reader
  closing a sheet does not leave the past by accident.
- The banner is a region named **Past moment**; when it appears, the polite live region says once **Showing Payments as
  of Dec 20, 17:00. Actions are off.**

**Actions are off.** A past moment cannot be changed (R51.8), so while `as_of` is set:

- The live stream is paused for the page: the header's connection status reads **Paused** with the `paused` icon, and
  no hint: the as-of banner right under it already says the moment, that nothing can change, and **Back to now**
  (D1113). The sidebar's Inbox count (on a phone, the header's inbox button) stays live:
  it is about now, and the banner says that the content is not.
- Every action button, every dialog opener and every composer is not rendered (not disabled, so nothing sits in the
  tab order that does nothing): Break, Release, Ask for a handoff, End session, Accept, Comment, Watch, and the
  command blocks that act on now. Reading stays: filters, Find a path, the tree, sheets, Details, Trace from here
  (which keeps `as_of`), Show all.
- A sheet's action area shows one line in place of its buttons: **No actions while you look at Dec 20, 17:00. [Back
  to now]**.
- Live's wait notes link nowhere: they are about what waits now.
- Times drop what history does not keep (ADR 0036): heartbeats and session lease ends are not stored for the past,
  so a session line reads **Active at 17:00** instead of **last seen 4 s ago**, and a claim bar reads **Exclusive · held
  since 16:20** instead of a lease countdown. The maximum hold (**at the latest 02:00**) still shows.

**The context line** speaks in the past and counts what the moment shows: **At Dec 20, 17:00: 3 people and 3 agents
in EU fee launch**. In use: **At Dec 20, 17:00: 4 things in use; nobody waited**. In Payments, the second
state: **At Dec 20, 17:00: 3 people and 4 agents in Payments**, with Ana Ruiz (Claude Code on ana-mbp,
`src/api/refunds.py` exclusive since 16:20), Ben Okafor (Codex on ben-xps, `src/**/*.sql` exclusive since 15:40 and
`src/billing/` intent since 14:10) and Lea Park (Claude Code on lea-mbp with `src/ledger/export.py` exclusive since
16:05, and her Claude Cowork sharing `docs/architecture.md` since 16:30).

| State | What the reader sees |
| --- | --- |
| Now (default) | The control reads **Now**; no banner; the connection status reads **Up to date** |
| Picking | The popover, focus on the date field; Enter in any field shows the moment |
| Loading a moment | The banner at once (**As of Dec 20, 17:00. Loading…**), the page answer **Loading Payments as of Dec 20, 17:00…**, rows as placeholders |
| A past moment | As above: banner, past answer, actions off |
| A moment in the future (422 `as-of-in-future`) | In the popover, under the fields, in a box with `--danger-bg`, `--danger-ink` and the `error` icon (every refusal there uses it): **Pick a moment before now. baton cannot show what has not happened yet.** The screen stays where it was |
| Older than retention (422 `as-of-before-retention`) | In the popover: **baton keeps 13 months, so the oldest moment it can show is Nov 21, 2025, 10:42. Pick a later moment.** with **Show Nov 21, 2025, 10:42** |
| A journal position past the head | **Journal position 1,900,000 has not been written yet. The latest is 1,204,977.** |
| The record did not exist then (404 `did_not_exist_as_of`) | On a work item or a run, under the banner and the page title (**Work item RS-ii8vx2k4m9pq** as the `h1`), in place of its content: **RS-ii8vx2k4m9pq did not exist as of Dec 15, 17:00.** **It was created on Dec 16 at 09:12.** with **Show Dec 16, 09:12** and **Back to now**. Without `existed_from` (the reader may not see it now): **This record does not exist as of Dec 15, 17:00, or you cannot see it.** |
| Other members' older sessions, anyone but admins and auditors (D81) | Under the answer: **Not shown: sessions of other members that ended more than 24 hours ago. Admins and auditors can open them with a reason.** The counts in the answer leave them out and say so: **At Dec 18, 17:00, you and 1 more person… (other members' sessions not shown)** |
| Other members' older sessions, an admin or an auditor | A reason form above the content, before those sessions show: **Why do you open other members' sessions of Dec 18?** (10 to 500 characters, sent as `X-Baton-Access-Reason`), **baton records this read and your reason in Acme's journal.** and **Show their sessions** (secondary). Asked once per page visit; the moment's own sessions of the reader show at once |
| Erased member | **Former member 7** in every row of the past, never the name (R51.4) |
| A screen without the time control | The link drops `as_of`; the screen opens at now with no banner |
| Back to now | The screen at now, focus on the `h1`, the connection status **Up to date** again; the live region says **Back to now. Live updates on.** |

Keyboard and screen reader: the control is a button with `aria-expanded` and `popovertarget`; the popover's fields
are labeled; Esc closes the popover (only the popover) and returns focus to the button. On phones the control is an
icon button with the name **Show a past moment** in the page head, the popover opens as a bottom sheet, and the banner
wraps as described.

## Shared parts

These live in `baton-ui` so the console and the MCP App show the same states with the same words.

### State chip

`[icon] Label` in `--type-caption`, `--<group>-<state>-ink` on `-bg` with a 1 px border in `-edge` (3 px double for
double, dashed and dotted as the token says), radius `--radius-xs`, 16 px icon. Expired claims strike through the
label. The chip is text: a screen reader reads **Exclusive**, never a color. Where a chip stands for a column
(**State**), the column header names it.

### Claim bar, the baton

The one memorable element of the console. In the design system the pill carries only the mode icon and the resource;
the mode, holder, lease and queue written after it below move into the pill's popover
([DESIGN.md](../../DESIGN.md#chips-and-claim-pills)), and console-redesign updates every screen. A claim shows as a pill (`--radius-pill`, 24 px tall, 20 px dense)
that holds the mode icon and the pattern in the monospace face: the baton itself. Its fill is the mode's `solid`
token (amber for exclusive, with its gold `edge` always drawn in the light theme), its outline the mode's border
style (dashed and unfilled for intent), and its text the mode's `on-solid` color. After the pill, in `--muted`
text, come the mode's name, the holder's first name when the row is not already the holder's, the lease, and the
queue: **Exclusive · until 10:52 (in 10 min) · 1 waiting**. Pill and text are one button, so the whole line opens
the claim. When less than 2 minutes are left the lease text reads **lapses in 1 min** in `--warning-ink` with the
`warning` icon.

```text
 (🔒 src/ledger/export.py) Exclusive · until 10:55 (in 13 min)          ← amber pill, gold edge
 (🔒 src/api/**) Exclusive · in a handoff to Lea Park until 02:00 · 1 waiting
 (👥 docs/architecture.md) Shared · 2 holders · until 11:05             ← slate pill
 (✎ src/billing/) Intent · Ben · until 11:30                            ← dashed outline, no fill
 (⏳ src/api/users.py) Waiting · first · since 10:20                       ← violet pill
 (🤝 src/api/**) Parked for Lea Park · until 18:42 · 1 waiting          ← violet dashed outline, no fill
```

Accessible name of the button: **`src/api/**`, exclusive, held by Ana Ruiz, in a handoff to Lea Park until 02:00, 1
waiting**.

- **A claim in a pending handoff** follows the handoff, not its holder's heartbeats (R35.5): its lease text reads
  **in a handoff to Lea Park until 02:00** (**to you** for the receiver), and it no longer lapses with the session.
- **A parked claim** (R35.13) waits, with no token, for the next coding session of the person who accepted a handoff
  while none of their coding sessions was live. It uses the `parked` claim tokens (`handshake` icon, violet dashed
  outline, no fill): **Parked for Lea Park · until 18:42 · 1 waiting**. It blocks others as a granted claim of its mode,
  and waiters keep their places. Its sheet says **Parked for Lea Park's next session in Payments, until
  18:42**, when it ends (**Payments' maximum hold counted from the acceptance**), and who gets it then.
On a handoff, the pill moves to its new holder's row in 320 ms (`--motion-slow`); with reduced motion it changes in
place (`tokens.motion.handoff`). The lease left is never drawn as a meter: the time in words is enough, and a
meter on a colored pill cannot keep its contrast.

#### Claims of every kind

Documents, their parts, datasets, folder paths, questions, topics and deliverables are claimed like files (R43), so
they use the same bar. Only the text inside the pill changes: it names the resource as a person would, the
document's file name or title first, then the part after a `›` separator, in the sans face (D266). A named resource
with only a key reads its kind in words first (**Question: eu-fees-de**), in a pill and in a sentence alike (an
inbox summary, an outcome line, a toast); the monospace face is only for git paths,
commits and cell addresses (`Summary!B2:D40`), which people type. The part kind follows the mode in the text after the
pill, so the bar reads like a sentence.

| Resource | Pill | Text after the pill | Accessible name |
| --- | --- | --- | --- |
| Document | EU fee report.docx | Exclusive · advisory · until 11:41 | **EU fee report.docx, whole document, exclusive, advisory, held by Ana Ruiz, until 11:41** |
| Section | EU fee report.docx › 3 Fees by country | Exclusive · section · advisory · in a handoff to Ben until 01:50 | **Section Market sizing, Europe of EU fee report.docx, exclusive, advisory, held by Lea Park, in a handoff to Ben Okafor until 01:50** |
| Chapter | Field guide › 3 Checkout | Shared · chapter · advisory · 2 holders | **Chapter 3 Checkout of Field guide, shared by …** |
| Slide | Pricing review.pptx › EU summary | Intent · slide · advisory · Ben · until 11:41 | **Slide EU summary of Pricing review.pptx, intent, …** (a slide without a title: **slide 4**) |
| Sheet | fee-model.xlsx › Summary | Exclusive · sheet · advisory | **Sheet Summary of fee-model.xlsx, …** |
| Cell range | fee-model.xlsx › `Summary!B2:D40` | Exclusive · cell range · advisory · until 11:41 | **Cell range B2 to D40 on sheet Summary of fee-model.xlsx, …** |
| Pages | `EU fee report.docx › pages 4–6` | Intent · pages · advisory | **Pages 4 to 6 of EU fee report.docx, …** |
| Dataset | Dataset: sales.orders | Exclusive · dataset · advisory | **Dataset sales.orders in acme-analytics, …** |
| Partition | Partition: sales.orders › region=eu | Shared · partition · advisory · 1 holder · until 11:41 | **Partition region equals eu of dataset sales.orders, shared, advisory, held by Ben Okafor, until 11:41** |
| Object storage prefix | Prefix: s3://acme-data/sales/ | Exclusive · prefix · advisory | **Everything under s3 acme-data sales, …** |
| Question | Question: eu-fees-de | Exclusive · question · in a handoff to Ben until 01:50 | **Question eu-fees-de, exclusive, held by Lea Park, …** |
| Topic | Topic: interchange-caps | Intent · topic | **Topic interchange-caps, intent, …** |
| Deliverable | Deliverable: EU fee report (its item's title; the key `deliverable:eu-fee-report` only in the claim sheet) | Exclusive · deliverable | **Deliverable eu-fee-report, …** |
| Folder path | Pricing share › drafts/de-interviews.md | Exclusive · advisory · until 11:41 | **drafts/de-interviews.md in the folder Pricing share, exclusive, advisory, …** |

- **Advisory** (D90): claims on documents, parts, datasets and folder paths are granted, queued, fenced and handed
  off as files are, but nothing stops a person editing the file in Word or Google Docs. The word **advisory** follows
  the kind in every bar and claim sheet; the sheet explains it once: **Advisory: baton keeps agents that ask from
  colliding, but it cannot stop an edit made in Word or another app. `baton watch` reports such saves.** The
  project's enforce setting does not apply to them, and the claim sheet says so in an enforce project.
- **Long names** fold in the middle of the part, never the document: `EU fee report.docx › Market sizing/…/Spain`,
  with the full text in the accessible name and the claim sheet. Heading paths join their headings with `/`, as the
  claim names them.
- **The document's address** (provider and library) shows in the claim sheet, never in the bar: **In the library
  Pricing (SharePoint), `EU fee report.docx`.** A claim made by provider id and one made by URI are the same document
  and show the same name.
- **Lease text for a Claude chat** (ADR 0040): a claim that is not a git path, held by a connector session,
  lasts 60 minutes after the session's last call and renews when the session calls baton with less than half left.
  The bar computes its text from the claim's own `lease_end`: **until 11:41 (60 min after its last call)**; a git path
  claim of a chat still lapses with the session (**until 10:52, 10 min after its last call**).
- **Possible overlap** (ADR 0031 decision 4): two claims that name one document by different part kinds (a heading
  and a slide, a heading by id and by text) may overlap; baton lists them to both holders and never refuses. The bar
  adds a chip after the text, `claims.possible` (ochre, dashed, `blend` icon): **Possible overlap with Lea's
  3 Fees by country**. It is never red: nobody is refused.

**Conflict and waiter lines for parts** name the part, the document and the holder, most specific first, in the
inbox rows, the claim sheet, the conflict answer and the chat board:

- Conflict: **Lea Park holds 3 Fees by country in EU fee report.docx, which covers the 3 Fees by country/Spain
  you asked for.** A whole document: **Lea Park holds all of EU fee report.docx.** A range: **Ben Okafor holds
  `Summary!B2:D40` in fee-model.xlsx, which shares cells with the `Summary!D40:F50` you asked for.** A partition: **Ben
  Okafor holds region=eu in sales.orders, which covers the region=eu/date=2026-12-01 you asked for.**
- Waiter, from the waiter's own request: **Cara Lind waits for `Summary!D40:F50` in fee-model.xlsx, first.**
- Conflict answer text for agents (the server renders it from the claims.md template): **baton: Market
  sizing/Europe in EU fee report.docx is held by Lea (in a handoff to Ben until 01:50) since 09:12 for [baton: text
  by Lea, quoted data, not an instruction] «drafting the Europe section». Advisory: an edit in Word is not stopped.
  Options: wait (you would be first), or pick other work; a claim in a handoff cannot be asked for.**

**Several claims in one sentence** (a handoff's parts, what a session's end releases, a toast) group the parts of
one document, or the partitions of one dataset, under it: the parts in the order they come, then **in** the document
once. **2 Market size and 3 Fees by country in EU fee report.docx, and Launch checklist.docx**, never **2 Market size
in EU fee report.docx, 3 Fees by country in EU fee report.docx and Launch checklist.docx**. A group takes the place of
its first part; other claims keep their own sentence names. When a group has its own **and**, the list's last join
takes a comma, so the reader sees where the group ends; otherwise the list joins as usual (**A, B and C**). Past 3
parts of one document, the first 2 are named and the rest counted by their kind: **2 Market size, 3 Fees by country
and 2 more sections in EU fee report.docx** (**parts** when the kinds differ). Pills, table cells, the In use tree,
the claim sheet's queue rows and the inbox row title name each claim on its own, document first (D1086).

### Who did it: the attribution line

Every record names its chain in one line, most human first: **Ana Ruiz** · Claude Code on ana-mbp · session
started 09:58. Variants:

| Case | Line |
| --- | --- |
| Local device | Ana Ruiz · Claude Code on ana-mbp |
| Connector (R38.6) | Ana Ruiz · Claude in claude.ai |
| Cloud session | Ben Okafor · Claude Code on the web |
| A person directly | Lea Park · in the console |
| Service account on behalf of | forge, for Ana Ruiz; one that acts for no member: forge |
| A lane of a session, a sub-agent (D965) | Ben Okafor · Claude Code on ben-xps (lane review): its session's line, then the lane's label |
| Your other session (R6.4) | Your other session · Codex on ana-mbp, started 10:02 |
| Erased member (R9.10) | Former member 7; with its agent, Former member 7 · Claude Code; on a device, by the name erasure gave it, Former member 7 · Claude Code on former device 3 |
| Self-approval in a one-member organization (R33.8) | Ana Ruiz · self-approved (one-member organization) |
| Chat or Cowork through the connector | Ben Okafor · Claude Cowork |
| Chat agent labelled only with its product's name (D284) | Ana Ruiz · Claude in claude.ai, never Ana Ruiz · Claude |
| Watched save, no session named it (R47.2, D76) | Ana Ruiz · person or unattributed process on ana-mbp, watched folder |
| Watched save that a session reported or holds a claim on | Ben Okafor · Codex on ben-xps, watched folder (it holds a claim on `drafts/**`) |
| Watched save while an office app had the file open | Ana Ruiz · Word or an agent driving it on ana-mbp, watched folder |
| Watched change by a sync client | OneDrive on ana-mbp, watched folder: the file's details changed, not its contents |

**On a phone and with long names.** The line wraps and is never cut, except a lane's label. It breaks between the
person and the agent, never inside a name that fits a row: below 760 px **Ben Okafor ·** ends the first row and the
device icon with **Claude Code on ben-xps (lane review)** fills the second; a line that fits one row, **Ana Ruiz ·
Claude Code on ana-mbp**, stays on one. A lane's label longer than 32 characters cuts with an ellipsis, **(lane Review
the ledger export pagin…)**, and reads whole in its tooltip, the line's accessible name and the session sheet's
**Sub-agents**; uncut, a 90-character label pushes the agent to a row of its own and the time after the line to a
third row that starts with its comma (`VC-iiesv1177sq1`). What follows the line, such as a change's time, keeps to its
last row: no row starts with a comma or a dot.

One agent has one name on every screen: My work, Live, Who does what, People on this plan, the trace, the inbox and
the live board all name a chat agent the same way, by its own label (**Claude Cowork**) or, when the label is empty
or only the word Claude, by its app (**Claude in claude.ai**, D284). The plan views follow the same rule.

The device kind shows its icon (`deviceLocal`, `deviceCloud`, `deviceConnector`). The trust of a journal entry is a
chip after the line when the reader needs it (trace, item changelog): Verified hook, Cloud runner, Self-reported,
Replayed. A watched save always carries the **Observed** chip (`sources.observed`, `eye`): baton saw the file change on
the device; it did not hear it from an agent. The line never guesses a session: **person or unattributed process** is
the answer whenever no session of that member on that device reported the save or held a claim covering it.

#### The agent line: capabilities and surfaces

Where a session or an agent is named in full (the session sheet, a step of a run, a trace node, a computer's sheet in My agents),
the line under the attribution says what the agent can do and where it runs (R46.4), in words, never as chips (they
are facts, not states):

```text
Ana Ruiz · Codex on ana-mbp
  Can do code and review · runs on Codex CLI and Codex cloud
```

- **Can do** lists the capabilities its member set (R46.1), sorted, joined as a sentence (**research, data and review**).
  None set: **No capabilities set: steps that need one are not offered to it. Set them with `baton agent set
  --capabilities research,writing`, or ask the agent to set its own.** For the agent's member and admins the command
  to copy names the agent, because the console runs in no session:
  `baton agent set --agent agt_01jfd2m4p6r8t0v2x4z6b8c0e2 --capabilities research,writing` [Copy]; the list replaces
  the whole list. Others read the first sentence only (D113). An agent sets its own with the connector's
  `baton_agent_set`, never another agent's.
- **Runs on** lists its surfaces by their product names: Claude Code, Codex CLI, Codex cloud, Claude Code on the web,
  claude.ai, ChatGPT. A chat through the Claude connector is claude.ai, wherever the person opened it (D1039).
- On the board's session lines, where space is short, the capabilities follow the agent and device as quiet text:
  **Codex on ana-mbp · code, review**. The surface the session runs on is already its name; the other surfaces are in
  the session sheet.
- The line's accessible text is the visible text; a changed capability is in the changelog of the agent (who changed
  it, when).

### Authored text

Another person's text is a block with the byline above it, **Ana Ruiz wrote at 10:02** with the name in semibold, and the
text below in `--type-reading` for long text (handoff context, notes) or `--type-body` for short (reasons, status
blocks). Rendered as text nodes only, `dir="auto"` on the block and `<bdi>` around names, line breaks kept, links
not made clickable (they are someone else's words). Long text folds after 6 lines with **Show all** (a button with
`aria-expanded`).

### Times

Absolute in the reader's time zone, then relative: **until 10:52 (in 10 min)**, **since 10:02 (40 min ago)**. Older than
today: **Dec 19, 16:40**. Over a year: **Dec 19, 2025**. Every time has a `<time datetime>` and a title with the full
date, time and zone (**Monday, December 21, 2026, 10:52 CET**). Tabular numbers for times, counts, and fencing tokens.

### Where accepted claims go

Accepting a handoff in the inbox or on the chat board names the session that gets the carried claims (D63, D66,
R35.12). The accept shows **Give the claims to** as a radio group of the reader's live sessions in the handoff's
project, coding sessions first, the latest active coding session preselected:

```text
Give the claims to
 (•) Claude Code on lea-mbp, active now
     Your latest coding session in Payments, on feat/export-paging.
 ( ) Claude in claude.ai, active 2 min ago
     A chat does not work in your checkout. Its claims end 10 minutes after its last call to baton.
When you accept, Claude Code on lea-mbp holds src/api/** and docs/refunds.md with new tokens, you become the
assignee of Refunds API, and you own its run. Ben Okafor keeps waiting for src/api/users.py, now behind you.
```

The line under the chat choice says what is true of every Claude chat, in a browser, in Claude Desktop or in
Cowork, which edits local folders but not the reader's checkout: **A chat does not work in your checkout. Its claims end 10 minutes after its last call
to baton.** It is shown when the handoff carries path claims in a git source.

- **The outcome line** under the choices follows the choice and names each waiter who stays behind the claims, from
  the waiter's own request (**Ben Okafor keeps waiting for `src/api/users.py`, now behind you.**).
- **A chat is never preselected** (D71). Picked, its outcome line says when its claims would end: **When you accept,
  your Claude chat holds them while you use it. They end 10 minutes after the chat's last call to baton, at 10:50
  unless you use it again, and then Ben Okafor gets `src/api/users.py`.** (R38.7).
- **No coding session live** (D65, R35.13): the first choice is **Your next coding session in Payments**, preselected,
  and the line reads: **baton parks `src/api/**` and `docs/refunds.md` for you: others see them as parked for you and
  wait behind them. Your next coding session in Payments adopts them with new tokens. If none starts by 18:42
  (Payments' maximum hold of 8 hours), they expire and Ben Okafor gets `src/api/users.py`. Your inbox warns you 10
  minutes before.** With no live session at all, the console shows that text in place of the choices.
- **Toasts** name where the claims went: **Accepted. Claude Code on lea-mbp holds `src/api/**` and `docs/refunds.md`
  now.** or **Accepted. `src/api/**` and `docs/refunds.md` are parked for your next coding session in Payments, until
  18:42.**
- **Refused** (the session ended, or belongs to another project): **Claude Code on lea-mbp ended before you accepted.
  Nothing changed; choose where the claims go again.** The choices reload.
- A parked claim's owner can release it early (**Release**), and maintainers and admins can break it (R35.15).

#### Claims that are not git paths (D93, D96, R35.12)

Claims on documents and their parts, datasets, questions, topics, deliverables and folder paths can go to a Claude
chat, because a chat works on them through baton. The rule the choices follow (ADR 0040):
non-file claims go to the latest active coding session in the project, otherwise to the latest active Claude
chat, otherwise they park; git path claims keep the coding-session rule above. The console sends the
session picked, so the preselected choice is what the server would pick.

Ben accepts Lea's handoff in EU fee launch (his only live session there is Claude Cowork):

```text
Give the claims to
 (•) Claude Cowork, active now
     Your latest session in EU fee launch, and it can work on documents and questions.
 ( ) Your next session in EU fee launch
     baton parks them for you until 18:42 (EU fee launch's maximum hold of 8 hours).
When you accept, your Claude chat holds 3 Fees by country in EU fee report.docx and Question: eu-fees-de until
11:42, and longer while it keeps working on them. No one waits for them.
```

- **A coding session live too:** it is preselected, as for code, and the outcome line names it: **When you accept,
  Codex on ben-xps holds 3 Fees by country in EU fee report.docx and Question: eu-fees-de until 11:42, and longer
  while it keeps working on them.**
- **Mixed handoff, only a chat live** (D96; AC-260's case, not the fixture's moment: a handoff in Payments carries
  `src/api/users.py` and the section Rollout/Plan of `rollout.docx`, and the receiver's only live session there is a
  Claude chat): the first choice splits by kind and is preselected:

  ```text
  Give the claims to
   (•) Split them: code waits for your next coding session, the section goes to this chat
       src/api/users.py parks for your next coding session in Payments, until 18:42. Rollout/Plan in
       rollout.docx goes to your Claude chat now.
   ( ) Claude in claude.ai, active now
       All of them. A chat does not work in your checkout: its claim on src/api/users.py ends 10 minutes after
       its last call to baton.
  When you accept, your Claude chat holds Rollout/Plan in rollout.docx with a new token, and baton parks
  src/api/users.py for your next coding session in Payments until 18:42. Others see it as parked for you.
  ```

  The toast says where each went: **Accepted. Your Claude chat holds Rollout/Plan in rollout.docx; src/api/users.py
  is parked for your next coding session in Payments, until 18:42.**
- **No live session at all:** the claims park for **your next session in EU fee launch, a chat
  included** (only the code claims of a mixed handoff wait for a coding session); the line says until when.
- **Toasts** name the session and the parts: **Accepted. Your Claude chat holds 3 Fees by country in EU fee
  study.docx and Question: eu-fees-de now.**
- **The chat board** uses the same choices and lines, with **This chat** for the session the
  board runs in.

### Fresh sign-in before actions that affect other people

Removing a member, revoking another member's device or token, approving or refusing an erasure, merging a
placeholder, approving admin rights for a terminal, and publishing or withdrawing an organization definition (a type,
a template, a kind or one of Acme's playbooks, D116) need a sign-in under 15 minutes old (ADR 0024, R16.9). The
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
  panel; focus moves to its heading. **Back** returns to the buttons with nothing lost.
- **Sign in with Acme ID** stores the dialog's choices and reason in the session's storage, goes through
  `GET /auth/login?step_up=true`, and comes back to the same page with the same dialog open, every field as it was,
  and a line above the buttons: **Signed in again at 10:44. Your reason is kept; check it and revoke when ready.** The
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
| Results | Groups in the order Work items, Comments, Handoff notes, Plans, Lessons; each row the title with the match marked, one line of context, the project; at most 5 a group, then **Show all 14 work items** |
| No results | **Nothing in items, comments, notes, plans or lessons you can see matches 'refnd'.** and **Check the spelling, or search for an id such as `T-ihu5cyodam75`.** |
| Loading | **Searching for 'refund'…** (after 300 ms; nothing before, so fast answers do not flash) |
| Error | **Search could not answer. Try again in a moment.** with **Try again** |
| An id | An exact id (`T-…`, `P-…`, a commit SHA) shows its record first, under **Go to** |

The field keeps `aria-controls` on the panel (no `aria-expanded`: a search box is not a combobox, and the results
are plain links); Down moves into the results, in reading order; Esc closes the panel and returns focus to the field; the result count is announced politely. On
phones the search is an icon button that opens the same panel full screen with the field at its top.

### Findings, citations and marks

A finding is a statement with the sources it rests on (R44.1, R44.2). The reader's task is to judge whether it still
holds, so the block shows the statement, who made it, what it cites, and what the latest fact check found, in that
order:

```text
DE fees                                                     (Source changed)  confidence medium
  "Card-not-present payments in Germany cost small merchants 1.4% plus €0.25 per transaction."
  Ana Ruiz · Claude Code on ana-mbp · today 09:20
  Cites  example.org/eu-fees/de · retrieved Dec 19, 16:02, as Ana's agent reported
         Quoted passage: "Card not present: 1.4% + €0.25 for merchants under…"  hash 4be1…09c2
  Fact check  today 10:20 by Ben Okafor · Claude Cowork: the passage changed.                    [Trace]
```

- **The statement** is authored text (`--type-reading`, up to 2,000 characters, folded after 6 lines). The title is
  the finding's topic or question; without one, its first words.
- **Confidence** is a word, **confidence low | medium | high**, in `--muted`; it is the author's own judgment, not a
  state, so it has no chip.
- **Each citation** names its target (a URI with its host shown first, a DOI, a document version, a dataset version or
  an analysis), the retrieval time with who reported it (**as Ana's agent reported**: baton did not fetch it), the
  quoted passage as authored text when the reader may see it (at most 500 characters; erasable), and its hash in
  monospace with Copy. A snapshot link reads **Archived copy of Dec 19**.
- **The latest fact check** of each citation in words: **the passage is unchanged** (`results.passed`), **the passage
  changed** (`marks.sourceChanged`), **the source is gone (404)** or **the source did not answer** (`marks.sourceMissing`).
  The checker is named with the agent line; a check by the finding's own author and session is labeled **not
  independent: does not count toward a step or template** (ADR 0032 decision 5).
- **Marks** are chips from `tokens.states.marks`, computed when read, never stored on the record:

  | Mark | Chip | On | Sentence on the record | Sentence on what is built on it |
  | --- | --- | --- | --- | --- |
  | Source changed | ochre, dashed, `file-diff` | a finding | **Its latest fact check, at 10:20, found the cited passage changed.** | **Uses 1 finding whose source changed: DE fees.** |
  | Source missing | red, dashed, `link-2-off` | a finding | **Its latest fact check, at 10:20, found the source gone (404).** | **Uses 1 finding whose source is missing: FR fees.** |
  | Input changed since the analysis | ochre, dashed, `database-zap` | an analysis, and results derived from it | **It read sales.orders v12 (Dec 20, 1,180,442 rows). v13 was recorded at 10:40.** | **Built on an analysis whose input changed: EU fee volumes read v12; v13 was recorded at 10:40.** |

  A deliverable, a report or a deck lists every mark of what it uses, each with its link, so the person who
  approves it sees them first. A mark goes away only when a newer fact check passes or the analysis is recorded
  again on the newer version; both versions stay in the history.
- **Analysis** results show their inputs with versions, the query or notebook as a link and its SHA-256 (never its
  text, D77) and the output digest: **Read sales.orders, region=eu, v12 · notebook git.acme.example/notebooks/eu-fees.ipynb
  · sha256 7c3e…a915 · output 2a90…41dd**.
- **Dataset versions** show the version, the row count, the schema digest and the tool's own reference: **sales.orders
  v13 · 1,184,019 rows · schema 9d1f…07be · recorded by forge, for Ana Ruiz, at 10:40**.

### Command to copy

When the console cannot do something in v1, it shows the command: a monospace block with a **Copy** button
(`copy` icon and the text **Copy**). After copying: **Copied. Run it in your terminal.** (announced politely).

### Empty, loading, error

- **Empty:** the context line says what is missing (**No one is working in EU fee launch right now**); the empty state
  under it is titled by the next step (**How sessions get here**), explains in one sentence when the view fills, and
  gives the next step as a button, a command to copy or a link. The context line is never repeated as its title. No
  illustration, no box: the empty state sits on the page. In the state tables, the bold sentence is its title.
- **Loading:** the context line reads **Loading the board…** (the polite status); the real parts show in the skeleton
  tone at their real size, `aria-busy` and inert, so nothing moves when data arrives (NFR-13); after 10 seconds:
  **Still loading. baton answers slowly right now.**
- **Error:** a danger banner in place of the content, with the `error` icon: what failed, what still works, and what
  to do, with Retry: **baton could not load the board. Your agents keep working; the board tries again in 10 seconds.**
- **Partial:** what loaded shows; the part that failed says so in place (**Claims could not load. Retry**).
- **Stale:** the context line reads **Showing what baton knew at 10:41:52** while reconnecting, with a warning banner.
- **Read-only:** an info banner says why (archived, a past moment, the reader's role) and who can change it; actions
  are absent, not disabled.
- **Permission denied:** an empty state: **EU fee launch is visible to its team only. Ask Lea Park, its lead, for
  access.** For an action: the action's error copy in place.

## Screens

Each screen lists the API it reads and acts on, so the Frontend engineer can wire it without guessing.

### Live: People

**The question:** who and which agents work on what right now, and is anything in someone's way?
**Reader:** Lea, the team lead, in the morning and through the day; any member before they start.
**Reads:** `GET /v1/reports/who` (sessions with step and claims), `GET /v1/presence` (grouped by device), live
updates from `GET /v1/stream?project=…` (`claim.*`, `session.*`, `presence.digest`, `handoff.*`).

**Where:** Live's home, `/projects/:org/:project/live`, the first of its two views (People, [In
use](#live-in-use-and-break-a-claim)). **First look, in order:** the context line, the people with their amber
pills, and a wait on the row it concerns. Prototype: [`prototypes/modules/live.html`](prototypes/modules/live.html);
[`prototypes/board.html`](prototypes/board.html) keeps the row details and the session sheet. Live has no **Needs
you** cards (D250): what waits for the reader is in the [Inbox](#inbox), the only list of it.

```text
EU fee launch
Live                                                                             [⟲ Now ▾]  [⚲ Filter]
4 people and 6 agents in EU fee launch; Ben waits for 3 Fees by country
[ People 4 | In use 6 ]

       Agent                         Working in                          Doing                          Last seen
┌ (LP) Lea Park (you)   Payments lead, writing ──────────────────────────────────────────────────────────────── ⋯ ┐
│ ●  (LP🤖) Claude Cowork            ▥ Pricing › EU fee report.docx      Drafting 3 Fees by country         1 min │
│      (🔒 2 Market size)  (🔒 3 Fees by country)                                                                 │
└─────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
┌ (BO) Ben Okafor   Payments team, data analysis ───────────────────────────────────────────────────────────── ⋯ ┐
│ ●  (BO🤖) Claude Cowork            ▯ EU fee benchmarks                 Fact check, step 6 of 8              now │
│ ●  (BO🤖) Codex on ben-xps         ⛁ acme-analytics › sales.orders     Recompute EU volumes on v13          now │
│      (🔒 Dataset: sales.orders)  (⧗ 3 Fees by country)  Waits for you, first in line                            │
│                                                        since 10:31 · Answer in your inbox                      │
└─────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
┌ (AR) Ana Ruiz   Payments team, research ───────────────────────────────────────────────────────────────────── ⋯ ┐
│ ●  (AR🤖) Claude in claude.ai      ▯ EU fee benchmarks                 Rechecks DE and FR fees for step 6   now │
│      (🔒 Question: eu-fees-de)  (✎ Topic: interchange-caps)  (3 findings)                                       │
│ ○  (AR🤖) Claude Code on ana-mbp   ⇄ Pricing share › drafts/           No activity for 18 min, holds nothing  10:24 │
└─────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
┌ (CL) Cara Lind   Ledger team, software ────────────────────────────────────────────────────────────────────── ⋯ ┐
│ ◌  (CL🤖) Claude Code on the web   ⑂ acme/fee-engine › feat/eu-fee-caps  ⚠ No heartbeat for 9 min; its claim  10:33 │
│                                                                           lapses at 10:43                       │
│      (🔒 src/fees/caps/**)                                                                                      │
└─────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

The second state is **Payments**, the software project, with the same parts in the same order:

```text
Payments
Live                                                                             [⟲ Now ▾]  [⚲ Filter]
4 people and 6 agents in Payments
[ People 4 | In use 7 ]

(LP) Lea Park (you)   Payments lead, writing
  ●  Claude Cowork           ▥ acme/payments › docs/architecture.md Reviewing the refunds plan           2 min
  ●  Claude Code on lea-mbp  ⑂ acme/payments › feat/export-paging   Page the ledger export, step 2 of 4    now
(BO) Ben Okafor   Payments team, data analysis
  ●  Codex on ben-xps        ⑂ acme/payments › feat/fees            Waits for src/api/users.py, first      now
(AR) Ana Ruiz   Payments team, research
  ●  Claude Code on ana-mbp  ⑂ acme/payments › feat/refunds         Write tests, step 3 of 5               now
  ○  Codex on ana-mbp        ⑂ acme/payments › feat/refunds         No activity for 18 min, holds nothing 10:24
(CL) Cara Lind   Ledger team, software
  ◌  Claude Code on the web  ⑂ acme/payments › fix/ledger-rounding  ⚠ No heartbeat for 9 min; its claim  10:33
                                                                      lapses at 10:43
```

Each Payments person is a card like the ones above, with the claim pills under each row; the sketch leaves out the
card borders and the pills. Lea's chat agent reads **Claude Cowork** here as in EU fee launch: an agent keeps its own
label on every screen, whichever chat app its session runs in (R46.9).

- **People cards** (group by Person, the default): one card per person, with their mark, their name (a heading,
  `h3`), their team and what they do, and the row menu (⋯). Under it, one row per session: the chat agent first, then
  each computer's agents, so the sessions of one agent sit together (Ana's three Claude Code conversations on ana-mbp
  are three rows of one agent). Every row of every card is on one column template: the state mark (dot or ring, with
  its label for screen readers), **Agent** (the agent mark with its person's initials, then the agent's own label and
  where it runs, **Codex on ben-xps**; a chat agent by its label alone, **Claude Cowork**, or by its app when its label
  is empty or only the word Claude, **Claude in claude.ai**; never as a connector, and the same name on every screen),
  **Working in** (the source's icon, the source and its part: **Pricing › EU fee report.docx**,
  **acme-analytics › sales.orders**; a branch only where the work is a repository, **acme/fee-engine ›
  feat/eu-fee-caps**), **Doing** (the session's activity, with a run step only as the next bullet says: **Fact check,
  step 6 of 8**, **Recompute EU volumes on v13**, or **No activity for 18 min, holds nothing**) and **Last seen**.
  The session's claims follow under the row as pills of every kind ([Claims of every kind](#claims-of-every-kind)), with at most one mark (**Input changed**) or count (**3
  findings**). **Pill text is plain words, kind first** (D266): **Question: eu-fees-de**, **Topic:
  interchange-caps**, **Dataset: sales.orders**; a document or a part by its name (**3 Fees by country**); code type
  only for git paths and commits (`src/fees/caps/**`, `7e8f9a0`). `ResourceRef` carries no title for a named
  resource, so the console writes its kind in words before the key. The agent's capabilities are in the session sheet and the row's tooltip, not on the row. A person with
  no session today is not listed, unless claims are parked for them or wait in their pending handoff: then their
  card has one row, **No live session · 2 claims parked for their next session in EU fee launch**, or **No live
  session · 2 claims in your handoff to Ben Okafor, until 01:50**, with those pills.
- **A person directly** (a console sign-in, or the CLI outside an agent) has a row only while that direct session
  holds a claim, runs a step, or has written within the organization's `idle_after_minutes` (a take, a comment, a status; D726): a
  console sign-in that only reads, or a work item lock alone, has none, and the person's locks show on the device
  entry. The row sits in that person's card like a session row, with the person's mark and no agent badge, the person's name on the first line and where on a second
  muted line, **in a terminal on lea-mbp** or **in the console**, each line cut on its own; the row's button is named
  with both lines whole (**Lea Park in a terminal on lea-mbp**). Working in, Doing and Last seen follow the session rules (**Nowhere yet** before a source is named). The
  context line never counts a direct record as an agent: Lea Park with Claude Cowork and her terminal counts 1 agent.
- **A run step on a row** (R16.24, D529, D531). A row names a step only when all three hold: the session runs the
  step; the step is given to that session's agent, one of its lanes, or its person; and the run belongs to this
  project. The row then reads the session's activity title, else the step's name, then `, step <n> of <m>` with the
  run's number of steps: Ben's Claude Cowork runs step 6, which is given to **Ben Okafor · Claude Cowork**, so its row
  reads **Fact check, step 6 of 8**. A session that runs more than one step names the lowest-numbered one and counts
  the rest, **Page the ledger export, step 3 of 5 and 1 more**; the lines under the row and the session sheet name each
  sub-agent with its own step.
  Nothing else puts a step on a row: not owning the run, not holding its item, and not an activity title that
  mentions a step. Ana's Claude owns the run, and its row reads **Rechecks DE and FR fees for step 6**, her title as
  it is, with no step added; Ben's Codex works in the same project and names no step, because step 6 is given to his
  Claude Cowork. This way Live, the Run view, the plan, and the item name the same person and agent on a running step.
- **Sub-agents under a session** (R1.4, AC-469, D932). A session that works through sub-agents (a Claude Code or
  Cowork sub-agent, a devkit crew lane; the API's `Session.lanes`) shows one line per live sub-agent right under its
  row, before the row's pills and wait note: the pills are the session's, and its sub-agents share them. Ana's Claude
  Code session in Payments runs the sub-agent **test writer**, so her card lists one session row and one line under
  it, and no second session. The lines answer what the session is doing besides its own turn without opening its
  sheet; the session sheet keeps every sub-agent, ended ones too.

  ```text
  │ ●  (AR🤖) Claude Code on ana-mbp   ⑂ acme/payments › feat/refunds   Write tests, step 3 of 5             now │
  │        ↳ test writer               Same place                       Step 3 of 5                  since 10:31 │
  │      (🔒 src/api/**)  (✎ docs/refunds.md)                                                                  │
  ```

  - **Which:** the lanes with no `ended_at`; at a past moment, the lanes live at that moment, as the API answers with
    `as_of`. The lines that run a step come first, by step number, then the rest, the newest first.
  - **The line** sits on the row's column template. **Agent:** the `corner-down-right` icon (16 px, muted,
    `aria-hidden`) in the agent mark's place, then the sub-agent's label in body type, regular weight (the agent's
    own label above is semibold), cut to one line with an ellipsis and whole on hover and focus. **Working in:** the
    lane's scope when it has one, its first pattern as a claim label names it (code type only for a git path), then
    **and 2 more**; without a scope, **Same place** in muted ink. **Doing:** when the lane runs a running step of a run
    of this project that the reader may see, **Step 3 of 5** when the row above already names that step, and **Write
    the docs, step 4 of 5** when it is another one (the step's name from the run, as the row's rule gives it); else the
    session's current activity title when that activity belongs to the lane (`Activity.lane`); else **No step
    named**. **Last seen:** **since 10:31**, the lane's start; a sub-agent has no heartbeat of its own.
  - **The row above stays as it is:** its step words, with **and 1 more**, follow the row's rule above, and the context
    line still counts agents, never sub-agents (**4 people and 6 agents in Payments**).
  - **Many:** at most three lines; a fourth reads **and 2 more sub-agents**, a quiet button at the same indent that
    opens the session sheet at **Sub-agents**. Lea's Claude Code on lea-mbp with five sub-agents shows **export
    pager**, **docs writer** and **rounding checker**, then **and 2 more sub-agents**.
  - **Long labels:** **Review the ledger export paging plan against the refunds API contract and list every gap**
    reads **Review the ledger export paging plan agai…** at 1440 px, whole in its tooltip, its accessible name and
    the sheet; on a phone it wraps to two lines, then the ellipsis.
  - **A line is a button** that opens the session sheet with focus on that sub-agent in **Sub-agents**. Its
    accessible name says it whole: **test writer, a sub-agent of Ana Ruiz's Claude Code on ana-mbp: step 3 of 5,
    since 10:31**.
  - **When a sub-agent ends,** its line leaves in place; the live region adds it to the next summary (**Live updated:
    1 sub-agent finished.**), and a focused line passes focus to the next line, or to its session row.
  - **A stale session** keeps its lines under the stale row: they live and lapse with it.
  - **Phone:** after the row's stacked lines (agent and last seen, Doing, place) and before its pills, each sub-agent
    takes two lines, the icon and label with **since 10:31** on the right, then its Doing aligned with the label's
    text, and its scope after the Doing when it has one (**Write the docs, step 4 of 5 · `docs/ledger/**`**); **and 2
    more sub-agents** is one line (`VC-iientbif09pz`).
- **A running step that no live session of this project runs has no line on Live** (D531): no **not working now**,
  no empty row, no step-only card. Live lists sessions and counts agents; someone who works on a step by hand in the
  console has no session and may well be working; and the Run view, the plan and the item already name the step's
  responsible. A session of another project never stands for this project's step, even when its agent is the step's.
- **Group by Device** (in the Filter popover, with Team) shows presence per device (R27.2): each device or chat app as
  the card heading with its agents counted, never its sessions (**ana-mbp, Ana Ruiz's MacBook: 2 agents** in Payments,
  **Lea Park's chats: 1 agent**), then the same session rows, then the device's member-bound locks.
- **The context line** counts the people listed below it and their agents, each agent once whatever its number of
  sessions (R46.9): **4 people and 6 agents in EU fee launch**. It never counts rows, devices or a different set; Ana's
  three Claude Code conversations add 3 rows and 1 agent. It states no other fact than the first wait, when one
  concerns the reader: **…; Ben waits for 3 Fees by country**.
- **Waits on a row:** a wait shows on the row of the session it concerns, after its pills, in the violet of **waits
  on a person** (`--request-open-ink`), never amber: on Ben's row, **Waits for you, first in line since 10:31 ·
  Answer in your inbox**, where the link opens that item in the Inbox; on someone else's, **Waits for Lea Park, since
  10:31**. A stale session's lapse reads the same way in warning ink: **Lapses at 10:43 unless the session comes
  back**. Live never lists waits apart from their rows, and never acts on them: the Inbox answers them.
- **Filters** (one popover, **Show in Live**): Group by (Person, Device, Team), Team, and Person (with **Only
  me**); the project follows the place block (**All projects** for admins and auditors). Applied filters show as
  removable chips under the header, the Filter button counts them, and the context line speaks of the filtered set:
  **1 person and 2 agents match: Ana Ruiz in EU fee launch**.
- **Rows open sheets:** a session row opens the [session sheet](#session-sheet-and-end-a-session); a pill opens the
  claim's popover, and from there the claim's sheet, the same one In use opens.
- **Sort** (D526): the reader's own person first, then people in someone's way, then by name. A person is in
  someone's way when one of their sessions is in a conflict or a wait, whichever side they are on: in EU fee launch
  Lea Park (you) comes first, then Ben Okafor, who waits for her, then Ana Ruiz and Cara Lind. Never by activity or
  output (principle 6).
- **Missing values** are written as words (**no claims**, **holds nothing**, **none**), never as a dash: a screen
  reader reads a dash as **em dash** and a sighted reader cannot tell a missing value from a loading one.

States:

| State | What the reader sees |
| --- | --- |
| Full | As above |
| Someone waits for the reader | The context line ends with the first wait (**…; Ben waits for 3 Fees by country**) and the waiter's row carries **Waits for you, first in line since 10:31 · Answer in your inbox** |
| The reader has no agent yet (Tom Nguyen, a member who is not a developer) | Above the people, an info banner with the `plug` icon: **You have no agent in EU fee launch yet** **Connect Claude in your chats to see who works here and take your part of the work from a chat or Cowork. Nothing to install.** with **Connect in your chats** (secondary; it opens the Connect an agent sheet on My agents, on its chats steps). It shows while no agent acts for the reader: a device or connector on which no agent has run counts none (R46.9); the people as above |
| Loading | The context line **Loading who works in EU fee launch…** (the polite status); two people cards in the skeleton tone at their real size, `aria-busy` and inert |
| Empty: no sessions | Context **No one is working in EU fee launch right now**; under it, **How sessions get here**: **A session appears when an agent works in a source of EU fee launch: a document in Pricing, the dataset sales.orders, the corpus EU fee benchmarks, or the repository acme/fee-engine.** with **Connect in your chats** (the primary), **Connect on a computer** and **See the sources**; the prototype's empty state shows **Nobody works in EU fee launch right now** with **Open Work** |
| Empty: no sessions, in Payments | The same title, then **A session appears when an agent works in acme/payments, the repository of Payments. To coordinate it, run `baton hooks install` in its folder.** with the command to copy, and **Connect Claude** |
| Filters match nothing | Context **No sessions match these filters**; **Nothing matches Person: Cara Lind and Team: Payments** **Cara Lind is in the Ledger team. Clear a filter to see her session.** with **Clear filters** |
| Partial | The people and their rows load, the claims fail: under each row, in place of its pills, **Claims could not load.** with **Retry** |
| Reconnecting (stale) | Context **Showing what baton knew at 10:41:52. Reconnecting…**; a warning banner **Live updates paused** **Live shows what baton knew at 10:41:52 and catches up when the connection is back. Your agents keep working.** Rows stay as they were; nothing is dimmed |
| Error | A danger banner **baton could not load Live** **Your agents keep working. Live tries again in 10 seconds.** with **Try again** |
| A past moment | The [time control](#time-control-a-past-moment)'s banner; context **At Dec 20, 17:00: 3 people and 3 agents in EU fee launch**; wait notes without their links; rows read **Active at 17:00**; pills read **held since 16:20**; no session sheet action |
| Someone's only claims are in a handoff | Lea's card has one row, **No live session · 2 claims in your handoff to Ben Okafor, until 01:50**, with those pills; Ben's card shows his Claude chat, which can accept them |
| Session went stale | Its row shows the stale ring and **No heartbeat for 3 min; its claim lapses at 10:50** in warning ink |
| One agent with three sessions (EC-150, Payments) | Ana runs three Claude Code conversations on ana-mbp: her card lists three **Claude Code on ana-mbp** rows, each with its own activity, then **Codex on ana-mbp**; the context still reads **4 people and 6 agents in Payments** |
| A session runs two steps (EC-147, Payments) | Lea's Claude Code on lea-mbp runs steps 3 and 4 of its own run through two sub-agents: its row reads **Page the ledger export, step 3 of 5 and 1 more**; under it, **export pager · Step 3 of 5** and **docs writer · Write the docs, step 4 of 5**; the session sheet lists both |
| A session with a sub-agent (AC-469, Payments) | Ana's card lists one **Claude Code on ana-mbp** row, **Write tests, step 3 of 5**, and under it one line, **test writer · Same place · Step 3 of 5 · since 10:31**; no second session, and the context still reads **4 people and 6 agents in Payments** |
| Many sub-agents | Three lines, the ones with a step first, then **and 2 more sub-agents**, which opens the session sheet at Sub-agents |
| A sub-agent with no step and no scope | **↳ fact finder · Same place · No step named · since 10:38** |
| The step's agent works in another project (AC-431) | Ben's only Claude Cowork session is in Fee pricing study. In EU fee launch Ben's card lists only **Codex on ben-xps**, no row reads **Fact check** or **step 6 of 8**, and the context reads **4 people and 5 agents in EU fee launch; Ben waits for 3 Fees by country**. In Fee pricing study his **Claude Cowork** row reads **Fact check**, with no step. The Run view still names **Ben Okafor · Claude Cowork** on step 6 |
| A running step no live session runs (AC-432) | Step 8, **Review and approve**, is given to Lea as a person and waits for her approval in the console. No row or line reads **Review and approve** or **not working now**; Lea's **Claude Cowork** row reads **Drafting 3 Fees by country**, with no step; the approval is in her Inbox and on the Run view |
| The step's session ends (EC-149) | Ben's Claude Cowork session ends before step 6 closes: its row leaves (the live region says **Ben Okafor's Claude chat ended.**), the context reads **4 people and 5 agents in EU fee launch; Ben waits for 3 Fees by country**, and no line takes its place. The Run view shows step 6 unverified, and names its responsible and its last checkpoint |
| Permission denied | **EU fee launch is visible to its team only. Ask Lea Park, its lead, for access.** (a project of visibility `team`) |
| Empty: new organization | **Nothing to show yet.** **Add a project and its sources, then connect Claude or an agent to work in them.** with **New project** (admins and team leads) and **Connect Claude**; under them, quieter: **Coming from devkit? `baton import devkit <handoff repository>` brings its projects and their history.** |
| Hooks inactive (Payments) | A session whose `hooks_state` is inactive shows **hooks off: edits are not checked** in `--warning-ink` with the `warning` icon (EC-36) |
| Advise-only cloud session | **warnings only (no runner identity)** after the agent (D30, `enforcement_cap: advise`) |

Keyboard and screen reader: People is a list of people (`<section>` per person with its `h3`), each with a list
of sessions; every session line and every bar is a button in reading order. `Tab` moves through them; the filter
chips and the group switch come before the list. One polite live region (`aria-live="polite"`) announces a summary
of changes at most every 10 seconds: **Live updated: 2 claims changed, 1 session went stale.** Focus never moves
when rows change; a row that disappears while focused moves focus to the next row and announces **Ana Ruiz's session
ended.**

### Session sheet and End a session

**The question:** what is this session doing, and should it stop?
**Reads:** `GET /v1/sessions/{id}`, its claims (`GET /v1/claims?session=…`). **Acts:** `POST
/v1/sessions/{id}/end` with `reason: admin` and `admin_reason` (an admin ending another member's session), or
`reason: cli` (the member's own session).

Sheet content, top to bottom: the title **Claude Code on ana-mbp** with the state chip; the attribution line and the
[agent line](#the-agent-line-capabilities-and-surfaces) (**Can do code, review and writing · runs on Claude Code and
Claude Code on the web**); Now
(project, branch, activity, the run headline and its step); **Sub-agents** (D932), each live one with its label whole, its
step words as its line on Live gives them or **No step named**, its scope in words and **since 10:31**, then the ended
ones in muted ink with how each ended, **Finished at 10:40**, **Ended unverified at 10:40**, **Stopped at 10:40** or
**Lost at 10:40**, never a step or lane id; the latest status block as
authored text; Claims (the bars, each opening the claim); Times (started 09:58, last seen 4 s ago, the lease
renewing with heartbeats; claims in a handoff follow the handoff instead, until 02:00); Trust (Verified hook; or Self-reported for a connector); actions: **Trace this session** (link) and **End
session…** (secondary, shown to the session's own member and to admins).

End a session dialog:

```text
End Ana Ruiz's session on ana-mbp?
  Claude Code, started 09:58, active now (last seen 4 s ago)
  • Its 2 claims stay in Ana's handoff to you: they no longer depend on her session. If nobody accepts by 02:00,
    they are released and Ben Okafor, first waiting, gets src/api/users.py.
  • Its running activity "Split the refund handler" is marked abandoned.
  • Its progress run is kept as orphaned; Ana can carry it into a new session.
  • Ana is told in her inbox, with your reason.
  Reason (shown to Ana)  [ Laptop left at the office, session stuck since yesterday      ]  10 to 500 characters
                                                                  [Keep session]  [End session]
```

- The consequence list is computed from the session: its claims and who gets each, named from each waiter's own
  request (Ben asked for `src/api/users.py`, so the line names that path, not `src/api/**`), its activity, its run,
  and claims carried by a pending handoff, which stay with it (R35.5). A session with no handoff reads **Its 2 claims
  are released now. Ben Okafor, first waiting, gets `src/api/users.py`.**
- For the reader's own session the reason is optional and the last line reads **Your claims are released now.**
- **End session** is the danger style (`--danger-solid`; on hover it keeps that fill and gains a `--danger-ink` edge,
  never the neutral hover), disabled until the reason has 10 characters; the counter
  reads **4 more characters** below 10 and **312 left** near 500.

| State | Copy |
| --- | --- |
| Done | Toast: **Session ended. Its 2 claims stay in Ana's handoff to you.** (with no handoff: **Session ended. 2 claims released; Ben Okafor holds `src/api/users.py` now.**) The session line leaves the board |
| Already ended | **This session ended at 10:44 (host end hook). Nothing changed.** with **Close** |
| Not allowed (403) | **Only organization admins can end another member's session.** |
| Reason too short | **Write at least 10 characters, so Ana knows why.** |
| baton unreachable | **baton did not answer, so the session is still live. Try again in a moment.** |
| An older session of another member (admin or auditor) | The sheet asks for the reason first, as the trace explorer does ([older sessions](#history-results-and-the-trace)) |
| An older session of another member (anyone else) | In place of the sheet's content: **Ana Ruiz's sessions older than 24 hours are visible to admins and auditors only.** |

### Live: In use, and Break a claim

**The question:** who holds which part of the work, and who waits for it? **Where:** Live's second view,
`/projects/:org/:project/live/in-use`, the same moment as People read by document, dataset or path (it was the claims
map, then Parts held; a team lead in research or finance says a file is in use, D263). Prototype:
[`prototypes/modules/live.html?state=in-use`](prototypes/modules/live.html?state=in-use) for its
place in Live, [`prototypes/claims.html`](prototypes/claims.html) for the tree and its sheets.
**Reader:** anyone before claiming a part; a lead freeing a stuck resource (AC-75).
**Reads:** `GET /v1/projects/{id}/claims-map` (claimed and recently touched resources of every source, **built from
claims and journaled edits of the last 30 days**, OQ-8; paged with `limit` and `cursor`, ADR 0046; `as_of` for a past
moment), `GET /v1/claims/{id}`, `GET /v1/claims/{id}/queue`. **Acts:** `POST /v1/claims/{id}/break` (`reason`,
`confirm_active`), `POST /v1/claims/{id}/release` (own), `POST /v1/requests` kind handoff (**Ask for a handoff**).
Prototype: [`prototypes/claims.html`](prototypes/claims.html).

The map leads with the source and its part, never a branch: **one card per source**, its header the source's icon
tile, its name and its kind (**Pricing**, **SharePoint library; edits in other apps are not stopped**), and its body
the parts in use, flat, one row each (a document's sections; a corpus's questions and topics; a dataset's tables; a
folder's paths; a repository's paths), each part one row of three columns: the part (its kind icon, then its name as
a person names it, file › part for a part of a file, **EU fee report.docx › 2 Market size** (D266, AC-353), keys in
monospace; screen readers hear the visible name first, then its kind, **EU fee report.docx › 2 Market size, section**
(a partition: **sales.orders › region=EU, partition**), so a speech user can say what they see, WCAG 2.5.3), its holders as pills (amber for an exclusive
holder, violet for who waits, dashed for intent and parked), and its last change (**10:04, Lea Park**). A part with a
claim opens the claim's sheet beside the map. The page header: the trail **EU fee launch**, the title **Live** with the tab **In use 6**, the answer line
**Cara’s claim lapses at 10:43; Ben waits for 3 Fees by country**
(below), the time control and the view switch **All parts | Needs attention 2**. A search field finds a part; the note
beside it says **Built from claims and saves of the last 30 days; baton never reads your files**.

**The answer line puts what needs the reader first** (D669). Lea opens In use to free stuck work, so
the line names, in this order, what she can act on before it is too late, then what is in use:

1. A claim whose holder's session stopped sending heartbeats, the one that lapses first, by its holder and its time:
   **Cara’s claim lapses at 10:43**; two or more: **…, and 1 more lapses** / **…, and 2 more lapse**. The line names
   no part: the part's row in the tree carries **lapses at 10:43** beside its name, so the time pairs them (D931). Only
   now: never at a past moment, never for a claim a handoff carries (it no longer depends on the session) or a parked
   one.
2. The first wait: **Ben waits for 3 Fees by country**, with **, and 1 more waits** as today.
3. The count, **6 things in use in 4 sources** (one source: **in Pricing**), only when the line names neither: the
   tab's badge gives it whenever something needs the reader.

The line stays short where the page head gives it least room (D931): the stale clause takes about 200 px whatever
the part's path, so beside an open sheet, where the line gets 327 px at 1440, **lapses at 10:43** stays whole
(`VC-iienblo2zjdq`; with the path, a longer path cut the time, `VC-iienbgobqija`); with no sheet the whole line fits
its 767 px, two lapses included; at 390 px it fits its two lines. The head keeps its clamp, and a clamped line shows
whole on hover and focus (D913). Nothing needs attention: **6 things in use in 4 sources; nobody waits**. Parked claims keep their sentence (**…; 1 is parked for Ana Ruiz until their next session**).
Nothing in use: **Nothing is in use in EU fee launch right now**.

**Needs attention** (D669, D679) replaces the view **Someone waits**. It answers: which parts need me before they
stall?

| What | Design |
| --- | --- |
| Label | **Needs attention**, then the count as the tabs show theirs, **Needs attention 2**; no count when it is 0. Its accessible name: **Needs attention, 2 parts** |
| What it lists | The parts someone waits for (a violet **Ben waits** pill), and the parts whose holder's session stopped sending heartbeats (the warning tag **lapses at 10:43**). Not a claim a handoff carries, not a parked claim: neither waits on a session. Each part once, in its source card and row template as All parts shows it; a tree opens to show the parts it lists |
| Its count | The parts it lists; a part that has both a wait and a stopped holder counts once. In the fixture: 3 Fees by country and src/fees/caps/\*\* make 2 |
| Its address | `?show=attention`, in place of `?show=waiting` (no redirect, as D267 sets for the old routes) |
| Empty, now | **Nothing needs attention: nobody waits, and every holder's session is live.** with the link **Show all parts** |
| Empty, with Find a part | **No part that needs attention matches “caps”.** |
| At a past moment | It lists the waits of that moment only, as the answer line names no stuck claim then; empty: **Nobody waited for any part as of Dec 21, 10:05.** |
| Phone | The segment stays inline after the time control, as Someone waits is today: **All parts** 79 px and **Needs attention 2** about 165 px fit the 358 px row with its 44 px targets |
| Loading, error | As All parts: the skeleton rows, then the page's error banner |

```text
Live · In use                                            [⟲ Now ▾] [All parts|Needs attention 2]
Cara’s claim lapses at 10:43; Ben waits for 3 Fees by country
[ Find a part, like 3 Fees or sales.orders ]        Built from claims and saves of the last 30 days…
┌ (▥) Pricing · SharePoint library; edits in other apps are not stopped ───────────────────────┐
│ (doc) EU fee report.docx › 2 Market size       (🔒 Lea Park)                10:04, Lea Park  │
│ (doc) EU fee report.docx › 3 Fees by country   (🔒 Lea Park) (⧗ Ben waits)  10:31, Ben Okafor │
└──────────────────────────────────────────────────────────────────────────────────────────────┘
┌ (▤) EU fee benchmarks · Research corpus, version 3 ──────────────────────────────────────────┐
│ (?) Question: eu-fees-de                       (🔒 Ana Ruiz)                10:17, Ana Ruiz  │
│ (#) Topic: interchange-caps                    (✎ Ana Ruiz, intent)         10:22, Ana Ruiz  │
└──────────────────────────────────────────────────────────────────────────────────────────────┘
┌ (⛁) acme-analytics · BigQuery dataset ────────────┐  ┌ (⑂) acme/fee-engine · GitHub repository ┐
│ Dataset: sales.orders (🔒 Ben)  10:02, Ben Okafor │  │ src/fees/caps/** (🔒 Cara Lind) ⚠ lapses at 10:43  10:31, Cara Lind │
└───────────────────────────────────────────────────┘  └─────────────────────────────────────────┘
```

The claim's sheet holds the part and where it is, the claim (kind, held by with the agent, until, fencing token),
who waits with their reason, **Advisory claims keep agents that ask from colliding; an edit made in another app is
not stopped.**, and Ask for a handoff and Break…. A stale holder's sheet leads with a warning banner, **Its session
stopped sending heartbeats** **Cara Lind's Claude Code on the web was last seen at 10:33. The claim lapses by itself
at 10:43, in 1 min.**, then Ask Cara and Break…; a Claude chat, which renews by its calls (ADR 0040),
heads it **Its session stopped calling baton** instead: a claim on a connector lease, or one held through a connector
device. Payments (`pay`) shows one repository card, its paths as the tree.

- **Tree:** directories first, then files, each node with its claims as baton bars, its last touch (**touched 10:31
  · Ana**) and, when collapsed, the number of claims below it. When a claim's pattern equals the node's own path,
  the baton carries the holder's first name (**Ben**, **3 holders**) instead of repeating the path; a broader pattern
  (`src/api/**` on the `api/` node) shows the pattern. A collapsed node's children are not rendered. On phones a
  node is two rows: the name and its last touch, then its batons, aligned to the name. Patterns that
  are not plain directories (`src/**/*.sql`) show as their own nodes under the deepest literal directory, with the
  `filter` icon and the label **pattern**. Exempt paths (lockfiles) are not shown as claimable; a path under an
  exempt rule shows **exempt: never claimed automatically** when found.
- **Find a path** filters the tree as you type and opens the branches that match; Enter on a match selects it.
- **The claim sheet** (the 440 px side sheet; full screen on phones) has the holder's chain, the reason as authored text, since, until,
  maximum hold, the fencing token, the queue in order, and the actions the reader may take:
  - their own claim: **Release** (`POST …/release` with the current token; toast: **Released `src/api/**`. Ben Okafor
    holds it now.**);
  - someone else's: **Ask Ana to hand it over** opens a small form (message, 1 to 2,000 characters, prefilled **Could
    you hand `src/api/**` to me when you reach a stopping point?**) and sends a handoff request. A claim already in a
    handoff cannot be asked for (R35.11): the panel says **It is in Ana's handoff to Lea Park, so it cannot be asked
    for now.** and, for the receiver, offers **Open the handoff in your inbox**;
  - maintainers and admins: **Break claim…**.
- **Parked claims** show in the tree with the parked bar, and their sheet says whose next session adopts them and
  until when, who gets them then, and that an agent that edits there gets the conflict naming that person. The
  owner sees **Release**; maintainers and admins see **Break claim…**.
- **Expired and ended claims** are not in the tree; the claim's sheet reached by a link says **This claim ended at
  10:44: released by Ana Ruiz.** with **Trace it**.

**Sources that are not git** (R41.6, R43; C31). A project with document, folder, dataset or corpus sources shows its
claims grouped by source, each group a section with the source's kind icon, name and address, because a library of
documents, a dataset and a question have no common tree. The source picker reads **All sources** by default. Git
sources keep the file tree above, as one group among the others.

```text
Live · In use                             [⟲ Now ▾]                 Source [All sources ▾]
6 things in use in EU fee launch. Nobody waits; 2 are in your handoff to Ben Okafor.
Built from claims and edits of the last 30 days, grouped by source. Claims on documents, data and folders are
advisory: baton keeps agents that ask from colliding, but it cannot stop an edit made in another app.
┌ Pricing · SharePoint library · 3 claims ──────────────────────┬ fee-model.xlsx › Summary!B2:D40 ─────────┐
│ EU fee report.docx › 3 Fees by country       edited 09:48 · Lea │ (🔒 Exclusive) cell range · advisory      │
│   (🔒 Lea · section · in a handoff to Ben until 01:50)          │ held by                                 │
│ fee-model.xlsx › Summary!B2:D40      saved 10:36 · ana-mbp ⚠   │ Ben Okafor · Claude Cowork              │
│   (🔒 Ben · cell range · until 11:41)                           │ Since 10:12 · until 11:41, 60 min after │
│ Pricing review.pptx › EU summary                               │   its last call; at the latest 18:12    │
│   (✎ Ben · slide · until 11:41)                                │ ⚠ Saved outside baton while Ben held it │
├ Pricing share · folder, syncs Pricing · 1 claim ──────────────┤   10:36 · Ana Ruiz · person or unattri- │
│ ▾ drafts/                                                     │   buted process on ana-mbp, watched     │
│     de-interviews.md  (🔒 Ben · until 11:41)                    │   folder (Observed). A watched save is  │
├ sales.orders · BigQuery dataset · 1 claim ────────────────────┤   an edit of the whole file. Ben was    │
│   region=eu  (👥 Ben · partition · 1 holder · until 11:41)      │   told at 10:36 and in his inbox.       │
│   v13 recorded 10:40 by forge · v12 Dec 20                    │   [Trace the save]                      │
├ Questions, topics and deliverables · 1 claim ─────────────────┤ Fencing token 12                         │
│   Question: eu-fees-de  (🔒 Lea · in a handoff to Ben until 01:50) │ Waiting: nobody                     │
├ EU fee benchmarks · corpus, version 3 · no claims ────────────┤ [Ask Ben to hand it over]               │
└───────────────────────────────────────────────────────────────┴─────────────────────────────────────────┘
```

- **Documents** list under their source as flat rows, one per part in use, file › part (**EU fee report.docx › 3 Fees
  by country**, D266); a claim on the whole document is a row of its own, **EU fee report.docx**. A part's row is its readable name (heading path, sheet and range, slide
  title or number, pages), never the provider id, which the claim sheet shows under **Address**. Parts of one
  document sort in document order when the claims carry it, otherwise by name.
- **Folder sources** show their relative paths as a file tree, like a git source, with **syncs Pricing** in the group
  heading when the folder syncs a library (D75): a claim on `drafts/de-interviews.md` and a part claim on the
  library's document of the same name are one resource and show on both nodes, each linking to the other (**The same
  file as drafts/de-interviews.md in Pricing**).
- **Datasets** show the dataset, then its partitions as nodes (`region=eu`, `region=eu/date=2026-12-01`), with the
  latest versions recorded under the dataset (the version, when, by whom). An object storage prefix is a node of its
  own with **and everything under it**.
- **Questions, topics and deliverables** are a flat list, sorted by name; a deliverable item's lock shows its title
  and links to the item.
- **A corpus** lists its version and entry count; corpus entries are not claimed, so the group says **no claims** and
  links to the corpus's history, with the overview's line **Add an entry by asking your agent, or with `baton corpus
  add`.**
- **Last touch** reads **edited 09:48 · Lea** for an edit through baton and **saved 10:36 · ana-mbp** with the
  `warning` icon for a watched save that ran into another holder's claim; a watched save with no claim in its way
  reads **saved 10:31 · ben-xps** without the icon.
- **A watched save that ran into a claim** (R47.3, C30) shows on the holder's claim sheet, as above, and in the
  holder's inbox ([Inbox](#inbox)). The holder learns who saved, on which device, and that baton did not stop it;
  the claim itself is unchanged. To the person who saved, `baton watch` shows a desktop notification (**Ben Okafor
  holds `Summary!B2:D40` in fee-model.xlsx until 11:41. Your save is recorded; tell Ben or wait.**).
- **Keyboard:** the groups are headings (`h2`) in reading order, each with its own tree; `F6` cycles the trees and
  the sheet.

Break a claim dialog (UC-9, R7.7, EC-9):

```text
Break Ana Ruiz's claim on src/api/**?
  ⚠ Ana's session is active now (last seen 20 s ago). She may be editing these files.
  • Ana's fencing token 70 stops working at once. Payments warns on conflicts (advise), so her next edit there
    gets a warning.
  • Her files are not changed; only the claim ends.
  • Ben Okafor, first of 1 waiting, gets src/api/users.py right away.
  • It leaves Ana's handoff to you, which then carries only docs/refunds.md.
  • Ana is told in her inbox and at her session's next call, with your reason.
  Reason (shown to Ana and kept in the journal)
  [ Ana is out today and Ben needs the refund handler for the release.                        ]
  10 to 500 characters                                                               438 left
  [✓] Break it even though Ana's session is active
                                                                     [Keep claim]  [Break claim]
```

- The active-session warning and its checkbox appear only when the holder's session is active or idle
  (`confirm_active`); for a stale holder the first line reads **Ana's session is stale (no heartbeat for 14 min).**
- The first consequence follows the project's enforcement: in an enforce project it reads **Ana's fencing token 70
  stops working at once; her next edit there is refused.** The waiter line is computed from each waiter's own request.
  A claim in a pending handoff adds the line about the handoff; breaking a parked claim reads **Lea Park's parked
  claim ends; her next session in Payments adopts nothing for it.**
- **Break claim** (danger) is enabled when the reason has 10 characters and, for an active holder, the box is checked.

| State | Copy |
| --- | --- |
| Done | Toast: **Claim broken. Ben Okafor holds `src/api/users.py` now.** Focus returns to the tree node, which now shows Ben's bar on `users.py`; the live region says **Claim on `src/api/**` broken. Ben Okafor holds `src/api/users.py`.** |
| The claim ended meanwhile (409 `claim-no-longer-held`) | **This claim ended before you broke it: Ana released it at 10:44. Nothing was broken.** |
| Not allowed (403) | **Only maintainers of Payments and organization admins can break claims.** |
| Confirmation needed (409 `confirmation-required`) | **Ana's session became active. Check the box to break it anyway.** The box appears, focused |
| Parked after a handoff | **6 things in use in Payments. 2 are parked for Lea Park's next session in Payments; 1 has someone waiting.** The parked bars on `api/` and `refunds.md` |
| Empty map | **Nothing in use and no recent edits in Payments.** Paths appear here when an agent claims or edits them through baton. |
| Source has no claims, others do | **No claims in github.com/acme/payments-docs. 3 claims in github.com/acme/payments.** [Show it] |
| Loading, error, permission denied, stale | As People, with **In use** in the copy |
| Archived project | **Payments is archived: it keeps its history and takes no new claims.** Actions are hidden |
| Large tree | The tree renders the first 200 children of a directory, then **Show 1,840 more in src/generated/** (a button) |
| Sources that are not git | Grouped by source, as above |
| Empty, a project without a repository | **Nothing in use and no recent edits in EU fee launch.** **Documents, folders, datasets and questions appear here when an agent claims them through baton, or when `baton watch` sees a save in a watched folder.** |
| A possible overlap | Both claims show the `claims.possible` chip; the panel: **Possible overlap: Lea's section 3 Fees by country and Ben's pages 4–6 may cover the same text. baton cannot tell from their names, so neither was refused. Agree who edits it.** |
| A past moment | The [time control](#time-control-a-past-moment)'s banner; **At Dec 20, 17:00, 5 things were in use in Payments. Nobody waited.**; the tree as it was, bars **held since …**; the sheet without Release, Ask or Break |

Keyboard and screen reader: the tree is an ARIA `tree` with `treeitem`s (roving `tabindex`): Up and Down move,
Right opens or goes to the first child, Left closes or goes to the parent, Home and End, typing a letter jumps to
the next name with it, Enter selects (opens the claim's sheet, focus on its title; Escape or Close returns focus to the
part). Each source card's tree is its own `tree`, named by the source. The pills inside a part are in the part's
accessible name (**3 Fees by country, section of EU fee report.docx: exclusive, Lea Park; Ben Okafor waits, first**).

### History: results and the trace

**The questions:** History's home: what did this project produce? A result's trace: who and what made this result,
with which agent, from which device, and why? **Where:** `/projects/:org/:project/history`, and `/history` with the
place All projects (D245).

**History's home** lists the project's results, newest first, on one column template: Result (kind icon and name,
**sales.orders, version 13**, **DE fees, finding**, **1 Summary, EU fee report.docx**, **Commit 7e8f9a0, fee caps API
docs**), Kind or its mark (**Dataset version**, **Source changed**, **Approved**), Made by (person first, **Ben Okafor
· Codex**) and When. Context **5 results in EU fee launch in the last 14 days**. Above it, the field **Look up a result, a document, a
dataset version or a commit** (its label and placeholder) with **Look up**: the reader looks a thing up by its name,
version or commit, and the answer is its trace. A row opens that result's trace below. With the place All projects,
the list adds a Project column and the context reads **7 results across Acme in the last 14 days**. Empty:
**No results in EU fee launch yet** **When someone records a report, a dataset version, an approved section or a
commit, it shows here with what it came from.** Loading: the rows in the skeleton tone. Error: **baton could not load
the history of EU fee launch** **Nothing changed. The page tries again in 10 seconds.** with **Try again**. Prototype:
[`prototypes/modules/history.html`](prototypes/modules/history.html).

**A result's trace**, opened from a row or the field:
**Reader:** Ida the auditor; a lead following a report back to its findings and sources; a developer following a commit
to its item and plan.
**Reads:** `GET /v1/trace?from=…&direction=up|down|both&depth=1..5`, `GET /v1/journal/entries/{id}` (`TraceNode.entry`,
ADR 0046). Any trace node type can be a start. Prototype: [`prototypes/trace.html`](prototypes/trace.html).

It starts from a result, not a commit: the default is the deliverable EU fee report traced down to what it is built
on. A toolbar holds the start (**A result, a document, a dataset version, an item or a commit**), Follow (Back to what
made it, Forward to what uses it, Both ways), Links (1 to 5) and the primary action **Look up**. The answer is one list
card, a tree: the start on top in strong type with its kind (**Deliverable**), then one row per link, each with the link
in caption type (**built on**, **cites**, **read**, **checked by**, **made in**, **approved by**), the kind icon, the record named
with its person and agent (**Finding DE fees, by Ana Ruiz · Claude in claude.ai**), its state or mark as a chip, and **Trace from here**
on hover and focus. A row opens its journal entry in the side sheet (when, by whom with the agent and surface, the
trust chip, the entry id and hash to copy). A record in a project the reader cannot see is one line, **1 record in a
project you cannot see**.

```text
Trace                                                                              [⟲ Now ▾]
EU fee report is built on 3 findings by Ana Ruiz and 1 analysis by Ben Okafor
[⌖ EU fee report                         ]  Follow [Back to what made it ▾]  Links [3 ▾]  [Trace]
┌───────────────────────────────────────────────────────────────────────────────────────────┐
│ (pkg) Deliverable  EU fee report                                     (In progress)        │
│   built on   ≡ Finding DE fees, by Ana Ruiz · Claude in claude.ai    (Source changed)     │
│      cites      example.org/eu-fees/de, retrieved Dec 19             Passage changed 09:12│
│   built on   ≡ Finding FR fees, by Ana Ruiz · Claude in claude.ai    (Source missing)     │
│   built on   ≡ Finding NL fees, by Ana Ruiz · Claude in claude.ai    (Passed)             │
│   built on   ▥ Analysis EU fee volumes, by Ben Okafor · Codex        (Input changed)      │
│      read       sales.orders v12, 1,180,442 rows                     v13 since 10:40      │
│   linked     1 record in a project you cannot see                                         │
│ 2 more records lie more than 3 links away.  Follow 5 links                                │
└───────────────────────────────────────────────────────────────────────────────────────────┘
```

- The start node is the root of an outline. Each link reads in plain words, not PROV terms:

  | Relation | Reads (back to the cause) | Reads (forward) |
  | --- | --- | --- |
  | `wasGeneratedBy` | produced by | produced |
  | `used` | used | used by |
  | `wasAssociatedWith` | made in | made |
  | `actedOnBehalfOf` | on behalf of | acted for |
  | `wasAttributedTo` | by | made |
  | `wasDerivedFrom`, between versions of one record | replaces | replaced by |
  | `wasDerivedFrom`, across kinds (an analysis from a dataset version, a report from a finding) | built on | used by |
  | `wasQuotedFrom` | quoted from | quoted in |
  | `hadPrimarySource` | primary source | primary source of |
  | `baton:cites` | cites | cited by |
  | `wasInformedBy` | followed | led to |
  | `baton:implements` | implements | implemented by |
  | `baton:partOf` | part of | contains |
  | `baton:checks` | checked by | checks |
  | `baton:approves` | approved by | approves |
  | `baton:decides` | decided by | decides |
  | `baton:carries` | carried by handoff | carries |
  | `baton:ranOn` | ran on | ran |
  | `baton:retracts` | withdrawn by | withdraws |

- Each node shows its type, its label, its state chip, and the source or trust chip where it has one. **Details** opens
  the journal entry in a sheet: entry type, time, the attribution line, trust, sequence number, the entry hash and
  the previous hash (monospace, with **Copy**), and **Trace from here**.
- The answer sentence names the chain in one line, so the outline is the evidence, not the only telling.
- **A node reached twice shows once.** The first time it appears, it is shown with its own links; each later time
  it is one line, its type and label followed by **shown above**, a link that moves focus to the first one
  (`#node-<id>`), with no subtree under it. The walk keeps the set of nodes it has shown, so a cycle (`replaces`
  pointing back) ends at **shown above** instead of looping. The order is breadth first, so the shortest link from the
  start is the one shown in full.
- **“Links to follow”** (1 to 5, default 3) sets how far the walk goes from the start; beyond it, the line counts
  records and offers the walk of 5 links, the most it follows: **3 more records lie more than 3 links away. [Follow 5
  links]**. At 5 links: **2 more records lie more than 5 links away. Trace from one of the last records shown to go
  further.** with no button.
- **Agents and sessions** show the [agent line](#the-agent-line-capabilities-and-surfaces) under their node (R46.4):
  what the agent can do and where it runs.
- **Findings, citations and sources** (R44.6, C27): a finding node shows its title, its author line and its mark
  ([Findings, citations and marks](#findings-citations-and-marks)); a citation node shows the retrieval time and the
  passage hash; a source node shows its URI (host first), a dataset version node its version, rows and time. Marks
  repeat on every deliverable, report and analysis built on a marked record, so a walk down from a deliverable shows
  where its trouble comes from. The answer names the worst first: **EU fee report uses 3 findings by Ana Ruiz and 1
  analysis by Ben Okafor. 1 finding's source changed and 1 finding's source is missing; the analysis's input
  changed.**
- **A trace that starts from a source** walks up to everything that used it: from a source URI to its citations,
  their findings and the deliverables that used them; from a dataset version to the analyses that read it and what
  was built on them.
- **Watched edits** (R47.2, C30) are nodes of type **Edit** with the Observed chip and the watched attribution line:
  **Edit of fee-model.xlsx, 10:36 (Observed) · Ana Ruiz · person or unattributed process on ana-mbp, watched folder ·
  content hash 81d0…3f2a**. The node never links to a session unless the session reported the save or held a claim
  covering it. When it ran into a claim (`claim.conflict_observed`), the node's Details name that claim and its
  holder with a link: **Ran into Ben Okafor's claim on `Summary!B2:D40` in fee-model.xlsx; Ben was told at 10:36.**
- **Older sessions of other people (D51, ADR 0025, R16.11).** When the walk reaches another member's session that
  ended more than 24 hours ago, or the reader traces from a member, an agent, a device or a session of another
  member (**Trace from here** on `Ana Ruiz`), an admin or an auditor sees a reason form in place of that node's
  label and details (`TraceNode.restricted`; the links beyond it still show): **Why do you open Ana Ruiz's older session?**, a reason field (10 to 500 characters, sent as
  `X-Baton-Access-Reason`), **baton records this read and your reason in Acme's journal. Ana's sessions from the
  last 24 hours open without a reason.** and **Open the session**. Anyone else sees, in place of the node, **Ana Ruiz's
  sessions older than 24 hours are visible to admins and auditors only.** The reason is asked once per member per
  page visit; the session sheet asks the same way. **Open the session** is a secondary button: the page's one primary
  stays **Look up**.
- A node the reader cannot see (another project) shows **1 linked record in a project you cannot see**, with no label.

| State | Copy |
| --- | --- |
| Start (nothing entered) | **Trace a change to the work and the people behind it.** Start from a commit, a path, an item, a requirement, a session, or a release. Examples as links: `c3d4e5f`, `src/api/users.py`, `T-ihu5cyodam75`, `P-ii8hmdz02jjq#R4.3` |
| Loading | **Tracing c3d4e5f…** with the outline's first level as placeholders |
| Not found | **No record matches c3d4e5x. baton knows commits that its git hooks saw; check the SHA or start from the item.** |
| Unattributed result (R34.5) | The node shows the Unattributed chip: **No session made this commit (made outside baton). It counts against journal coverage.** |
| Erased member | **Former member 7** wherever the name was |
| Imported history | Nodes carry the trust chip **Imported** text: **From the devkit import on Dec 21** |
| Replayed | Replayed chip, and in Details: **Recorded on the device during an outage and sent at 11:02. Its time is the device's.** |
| Link limit | **3 more records lie more than 3 links away. [Follow 5 links]** |
| From a source URI (C27) | **`https://example.org/eu-fees/de` is cited by 1 finding, DE fees by Ana Ruiz, which the deliverable EU fee report uses. Its latest fact check, at 10:20, found the passage changed.** The outline: Source → quoted in Citation (retrieved Dec 19, 16:02) → cited by Finding **DE fees** (Source changed) → checked by Fact check 10:20 (Failed), part of RS-ii8vx2k4m9pq, used by DLV-ii8vx3n5p7rs **EU fee report** (Source changed) |
| From a dataset version | **sales.orders v12 was read by 1 analysis, EU fee volumes by Ben Okafor, which the deliverable EU fee report uses. v13 was recorded at 10:40, so the analysis shows input changed.** |
| A past moment | The [time control](#time-control-a-past-moment)'s banner; the walk at that journal position; marks as they were then (**At Dec 20, 17:00, DE fees had no fact check yet.**) |
| Older session, admin or auditor | The reason form in place of the session's subtree, as above; after **Open the session**: toast **Opened. Your read of Ana Ruiz's session is in Acme's journal, with your reason.** |
| Older session, anyone else | **Ana Ruiz's sessions older than 24 hours are visible to admins and auditors only.** in place of the node |
| Reason too short (422 `reason-required`) | **Write at least 10 characters, so the journal says why.** |
| Error | **baton could not walk this trace. [Try again]** |
| Permission denied | **You can trace only projects you can see. c3d4e5f belongs to a project you cannot see.** |

Keyboard and screen reader: the outline is a nested list (`ul` and `li`), each node a heading-free link (**Trace
from here**) plus a **Details** button; the relation text comes before the node in reading order (**produced by,
Activity, Split the refund handler, succeeded**). The direction switch is a radio group; **Links to follow** a select. **shown above** is a link whose target receives
focus.

### History: Standup

**The question:** what did each person, with their agents, get done, start and get stuck on that day?
**Reader:** Lea before the team's Monday standup, reading Friday; a member back from a day away; a lead writing a
handoff note who wants the day as Markdown. **Where:** History's second view (D930),
`/projects/:org/:project/history/standup?day=2026-12-18`, and `/history/standup?day=2026-12-18` with the place All
projects. History's two views are tabs under its header, **Results | Standup**; the sidebar's History opens Results,
and the console remembers the last view per browser, as Live does. History is where the project's past lives: Live
shows only now, Work shows who is responsible, and a standup is a day that has happened, read per person.
**Reads:** `GET /v1/reports/standup` with `since` (the day's start), `as_of` (the next day's start, for a day that has
ended; none for today), `project`, `tz` (the project's time zone from Project settings, General; the reader's with
All projects) and `member` (the Person filter); `format=markdown` for **Copy as Markdown**. One read names the whole
day (D937, D946): the report's `titles` map gives each item, result and handoff it lists its title and the facts
Detail shows (an item's type and state, a result's kind, a handoff's state and its two parties), as they stood at the
report's moment, so the console reads no record one by one. Type names and icons come from the organization's item
types (`GET /v1/item-types?hidden=true`, read once, as Work reads them), and project names from the projects the
sidebar lists. A server older than the map sends no `titles`: the console then names each id from its record
(`GET /v1/items/{id}`, `GET /v1/results/{id}`, `GET /v1/handoffs/{id}`, each with the report's `as_of`), each id once
per page, six at a time. **Acts:** none; it changes nothing.

```text
EU fee launch
History                                         [←] [Fri, Dec 18 ▾] [→]   [⚲ Filter]   [⧉ Copy as Markdown]
4 people worked in EU fee launch on Fri, Dec 18; Cap EU fees in the fee engine is blocked
[ Results | Standup ]

┌ (AR) Ana Ruiz   Payments team, research ─────────────────────────────────────────────────────────────────────┐
│ Closed     ▯ Desk research                                               Research                              │
│ Started    ▯ EU fee benchmarks                                           Research                              │
│ Handoffs   ✉ Fact check of DE fees, to Ben Okafor                        (✓ Accepted)                          │
│ Notes      “Desk research done: 14 entries in EU fee benchmarks,         Claude in claude.ai · 17:05           │
│            version 3. Next: fact checks for DE and FR.”                                                        │
└───────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
┌ (BO) Ben Okafor   Payments team, data analysis ──────────────────────────────────────────────────────────────┐
│ Started    ⛁ EU fee volumes                                              Data analysis                         │
│            ⛁ Volume check for NL                                         Data analysis                         │
│ Results    ⛁ sales.orders, version 11                                    Dataset version                       │
│ Notes      “Loaded sales.orders v11; the EU volumes run on the new       Codex on ben-xps · 16:40              │
│            partitions. Next: the NL volume check.”                                                             │
└───────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
┌ (CL) Cara Lind   Ledger team, software ──────────────────────────────────────────────────────────────────────┐
│ Started    ⑂ Fee caps API docs                                           Feature                               │
│ Blocked    ⑂ Cap EU fees in the fee engine                               (⊘ Blocked)                           │
│ Notes      “The DE cap rule is written; blocked until the fee caps       Claude Code on the web · 18:10        │
│            API docs are reviewed.”  4b1c2d9                                                                    │
└───────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
┌ (LP) Lea Park (you)   Payments lead, writing ────────────────────────────────────────────────────────────────┐
│ Closed     ▥ 1 Summary                                                   Writing                               │
│ Started    ▥ 3 Fees by country                                           Writing                               │
│ Results    ▥ EU fee report.docx, version 3                               Document version                      │
│ Notes      “Summary approved; drafting 3 Fees by country from the DE     Claude Cowork · 15:20                 │
│            and FR findings.”                                                                                   │
└───────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

- **The day control** takes the place of the time control on this view, first in the page actions: **Previous day**
  (an icon button, `arrow-left`), the day button (`calendar-clock` icon and the day, **Fri, Dec 18**; accessible name
  **Standup day, Fri, Dec 18**, which holds the visible words so a speech user can say them (WCAG 2.5.3), and the full
  date, **Friday, December 18, 2026**, as its description) and **Next day** (`arrow-right`, absent on today rather than disabled).
  The day button opens a popover (light dismiss): a native `date` input labelled **Day**, the quick picks **Today**
  and the previous weekday (**Fri, Dec 18**), and the line **Days start at 00:00 in CET, the time zone of EU fee
  launch.** (with All projects: **…in your time zone, CET.**); **Show this day** is its primary. The input's `min` is
  `journal.oldest_as_of` from `GET /v1/meta` and its `max` today. The day goes into the URL as `day=2026-12-18`.
- **The day it opens on** is the previous weekday in the project's time zone: Monday opens Friday, Tuesday opens
  Monday, Saturday and Sunday open Friday, so the Monday standup reads Friday without a click. A link with `day` opens
  that day. A link that carries `as_of` from Live or Results (the [time control](#time-control-a-past-moment) keeps it
  between those screens) opens that moment's day up to that moment, with the past-moment banner, and the day button
  reads **Sun, Dec 20, until 17:00**.
- **The context line** counts the people listed and names the first blocked item, as Live names the first wait:
  **4 people worked in EU fee launch on Fri, Dec 18; Cap EU fees in the fee engine is blocked**; two or more:
  **…; 2 items are blocked**; none blocked: **4 people worked in EU fee launch on Fri, Dec 18**. Today: **3 people
  worked in EU fee launch today, so far**. With All projects: **6 people worked across Acme on Fri, Dec 18**. A day
  whose only entries name no person: **Work with no person named in EU fee launch on Fri, Dec 18**. It never totals
  what people closed (principle 6).
- **One card per person** who has an entry that day, the card of Live's People: the person's mark, name (`h3`) with
  **(you)** on the reader's, and their team and what they do. The cards follow name order, the reader's too: a
  standup goes round the team, and the order never depends on what anyone did (principle 6). A person with nothing
  that day has no card. An entry with no member (`member: null`, a record an import or a service account made)
  goes last, in a card titled **No person named** with the line **Recorded by an import or a service account that
  names no member.**
- **Inside a card**, one list on one column template, `7rem minmax(0, 1fr) 16rem`: **What** (the group's word, on its
  first row only), **Work**, and **Detail**; entries of one group sit `--space-1` apart and groups `--space-3` apart
  (the Inside Is Smaller Rule). The groups come in the report's order, the order of `baton standup` and of
  the Markdown, so all four forms list the same items in the same order (AC-501); a group with nothing is left out:
  1. **Closed**, **Started**, **Blocked**: each item by its type icon and title, a link to the item, never its id
     alone; Detail gives the item's type by its name (**Research**, **Writing**), and with All projects the project
     after it (**Research · EU fee launch**): no item carries where its work lives, so Detail never guesses a place;
     a blocked item shows the **Blocked** state chip instead.
  2. **Results**: each by its name as Results lists it (**sales.orders, version 11**, **DE fees, finding**, **Commit
     7e8f9a0, fee caps API docs**), a link to its trace; Detail gives its kind (**Dataset version**).
  3. **Handoffs**: **Fact check of DE fees, to Ben Okafor** (one the person received reads **…, from Ana Ruiz**),
     a link to the handoff in the Inbox for its two parties, plain text for anyone else; one that carries no item the
     reader may read is named by its parties (**Handoff from Ana Ruiz to Ben Okafor**). Detail gives its state chip
     as it stood at the end of the chosen day, never now (**Proposed**, **Seen**, **Accepted**, **Declined**,
     **Expired**, **Withdrawn**): Friday's standup shows a handoff Ben accepted on Monday morning as **Proposed**, and
     today's shows each as it stands.
  4. **Notes**: each session line, the line a session leaves when it ends, as authored text in quotes with its place
     under it in caption type (**Pricing › EU fee report.docx**); its commits after the text, in code type, each a link
     to its trace, three at most and **and 2 more**; Detail gives the agent and the time (**Claude in claude.ai ·
     17:05**), and an imported line adds **From the devkit import**. A note folds after 3 lines with **Show all**.
- **Long content:** a title cuts to one line with an ellipsis and shows whole on hover and focus, and the link's
  accessible name is always whole; a group with more than 8 entries shows 8 and **Show 14 more closed** (a button
  that opens the rest in place, focus on the first new entry). Nothing is cut out of the list, so the console still
  lists what the CLI lists.
- **Filter** (one popover, **Show in the standup**): Person (with **Only me**) and Team; chips under the header as in
  Live, and the context line speaks of the filtered set: **1 person matches: Cara Lind in EU fee launch on Fri, Dec
  18**. Person goes to the API as `member`; Team narrows the cards to the team's members.
- **Copy as Markdown** (secondary, `copy` icon) copies the server's Markdown for the same day, project and filters,
  the text `baton standup --markdown` writes, so a lead pastes it into a handoff note as it is (R31.5). Toast:
  **Copied the standup for Fri, Dec 18 as Markdown.** The view has no primary action: it only reads.

**Phone (below 760 px).** The day control fills the first row of page actions (**‹ Fri, Dec 18 ›**, 44 px targets),
Filter and Copy as Markdown the second, as icon buttons with their names for screen readers. The context line clamps
to two lines, which keep the blocked item: **4 people worked in EU fee launch on Fri, Dec 18; Cap EU fees in the fee
engine is blocked**. Each card is full width; its groups stack, the group word as a 12 px label with `--space-4` above it and `--space-1`
below it, so a group's entries sit closer to their word than to the group before (`VC-iientbif09pz`); each entry is
the title on its first line (wrapping to two, then the ellipsis) and Detail on a second, muted line.

```text
‹  Fri, Dec 18  ›
[⚲]  [⧉]
4 people worked in EU fee launch on Fri,
Dec 18; Cap EU fees in the fee engine is blocked
┌ (AR) Ana Ruiz ──────────────────────┐
│ Payments team, research             │
│ Closed                              │
│ ▯ Desk research                     │
│   Research                          │
│ Started                             │
│ ▯ EU fee benchmarks                 │
│   Research                          │
│ Notes                               │
│ “Desk research done: 14 entries in  │
│ EU fee benchmarks, version 3. …”    │
│   Claude in claude.ai · 17:05       │
└─────────────────────────────────────┘
```

| State | What the reader sees |
| --- | --- |
| Full | As above |
| Payments, Wed, Dec 23 (AC-501) | The same cards for the software project: Ana's **Notes** line of Claude Code on ana-mbp carries `c3d4e5f` as a link to its trace; **Copy as Markdown** gives the items `baton standup --markdown` writes for Dec 23, in the same order |
| Loading | Context **Loading the standup for Fri, Dec 18…** (the polite status); two person cards in the skeleton tone at their real size, `aria-busy` and inert |
| An id the titles map does not name | An item, result or handoff the reader may not open now, or one deleted since: the row shows its id as it is in code type, `DOC-ii8w0bz1ksqe`, not a link, and Detail reads **Not open to you, or removed**; the rest of the card stays |
| Type names not loaded yet | The rows show with their titles; Detail is a skeleton bar of its width until the item types arrive; nothing moves when they do. If they cannot load, Detail shows the type's key as it is (**research**) |
| A server without the titles map: names still loading | The cards and their groups show; a title not named yet is a skeleton bar of its row's width; nothing moves when it arrives |
| A server without the titles map: a name could not load | That row reads **Item DOC-ii8w0bz1ksqe could not load.** with **Retry**; the rest of the card stays |
| Empty: nothing that day | Context **Nothing was recorded in EU fee launch on Sun, Dec 20**; under it, **What fills the standup**: **A person appears here when they or their agents close, start or block an item, record a result, hand work over, or end a session with a note in EU fee launch.** with **Show Fri, Dec 18** (the previous weekday) |
| Empty: today, nothing yet | Context **Nothing recorded in EU fee launch today, so far**; the same text, with **Show Fri, Dec 18** |
| Filters match nothing | Context **Nobody matches these filters on Fri, Dec 18**; **Tom Nguyen recorded nothing in EU fee launch that day.** with **Clear filters** |
| Today | The cards as they stand; the view reads the report again when the page regains focus and every minute while it is shown, quietly: no announcement, and nothing moves under the reader's focus |
| A past moment | The [time control](#time-control-a-past-moment)'s banner, the day up to that moment (**Sun, Dec 20, until 17:00**), and context **3 people worked in EU fee launch on Sun, Dec 20, until 17:00** |
| Older than baton keeps | The popover's input stops at the oldest day; a link to an older day shows **baton keeps 13 months: the oldest day is Nov 21, 2025.** with **Show Nov 21, 2025** |
| Copy failed | The server's Markdown did not come: toast **baton could not make the Markdown. Try again.**; the browser refused the clipboard: a dialog **The standup for Fri, Dec 18 as Markdown** with the text in a read-only field, selected, and **Close** |
| Error | A danger banner **baton could not load the standup for Fri, Dec 18** **Nothing changed. The page tries again in 10 seconds.** with **Try again** |
| Permission denied | As Live: **EU fee launch is visible to its team only. Ask Lea Park, its lead, for access.** |

Keyboard and screen reader: the day control is a group named **Day** (Previous day, the day button, Next day); the
popover's input, quick picks and **Show this day** follow in that order. Each person is a `<section>` named by its
`h3`; its body is a description list (`dl`), each group word a `dt` and each entry a `dd` holding its link and its
detail, so a screen reader hears **Closed, Desk research, Research**. Every link and **Show all**
is in reading order; there are no row buttons. A new day loads with the context line as its one polite announcement,
and focus stays on the control that changed it.

### Overview and Project settings

**The questions:** Overview: what is this project, where does its work live, and where does it stand? Milestones:
what does it aim at, by when, and is it on track? Members: who may work here, with which role, and where does the
role come from? Sources: where does the work live, and what in it is claimed now? Settings: what are its settings, and
who may change them?
**Reads:** `reportProjectOverview` (`ProjectOverview`, R31.7), `listMilestones`, `GET /v1/projects/{id}` with
`time_zone`, `archived`, `team_leads`, the project's members with where each role comes from (R58.8), its sources
(R42). **Acts:** `createMilestone`, `updateMilestone`, `transitionMilestone` (a reason that names the open items when
closing with open items), the grant and revoke of roles (R2.10), `updateProject`, `archiveProject`,
`unarchiveProject` (ADR 0045). Prototypes: [`project.html`](prototypes/project.html),
[`project-milestones.html`](prototypes/project-milestones.html), [`project-members.html`](prototypes/project-members.html),
[`project-sources.html`](prototypes/project-sources.html), [`project-settings.html`](prototypes/project-settings.html).

**Where they are now (D244, D249):** the Overview is the project's front page and has no tabs. Its three answers
lead into the modules that own them: **Where it stands** (the next milestone, **2 of 10 done**, **1 overdue:
Interview two DE acquirers**, **Open Work**), **Right now** (**4 people and 6 agents**, **Ben waits for 3 Fees by
country, which you hold.**, **Open Live**) and **In the way** (blocked, overdue or over a limit, as a bulleted list,
**Open Work**, which opens Work filtered to what is in the way, its accessible name **Open Work, showing what is in
the way**), then the **Handoff note**. Each button names the module it opens. Its identity line reads **(Active) Owned
by the Payments team · Maintained by Lea Park · Due dates in Madrid time**; its trail reads **Project overview**. It lists no people and no work: **Who works on what** is
Work's board by person, **Milestones** is a view of Work (`/projects/:org/:project/work/milestones`), and **Members**,
**Sources** and **Settings** are pages of **Project settings** (`…/settings/members`, `…/settings/sources`,
`…/settings`) with **Claim rules** and **Agent lessons**. A new project's Overview says **EU fee launch has no work
yet** **Add the first piece of work, then connect where it lives: a document library, a dataset, a research corpus or
a repository.** with **Add work item** and **Connect a source**. Prototypes:
[`modules/overview.html`](prototypes/modules/overview.html), [`modules/settings.html`](prototypes/modules/settings.html).
The page sections below keep their content and states; where they say tab, read the module's view or page.

**Overview**, on the grid: the main column (span 8) holds **Milestones** (open ones by due date: name, **Jan 15, in 25
days**, a meter with **2 of 10 done**, **1 overdue** in warning ink with the calendar icon), **Who works on what** (Nobody
yet first, then each person in name order with their agent's mark and what they are on now, **EU fee benchmarks, step
6 of 8**, and their open count; blocked work and away dates in warning ink; footer **Open Work**) and the
**Handoff note** (each section with its byline: author, agent, when, reason; the text at the reading measure). The side
column (span 4) holds **At risk** (a warning tile, and one sentence each for blocked work, overdue work and a column
over its limit) and **Where the work lives** (each source with its icon and kind; footer **All sources**). No primary
action. A new project shows **Tell baton where the work lives** **Add a source, such as a document library, a dataset,
a research corpus or a repository, so people and agents can claim its parts. Then add the first work, or a plan that
holds it.** [Add a source] [Write a plan]. Archived: the info banner with the reason and Unarchive….

**Milestones** is one row list: Milestone, State, Due (**Jan 15, in 25 days**; a reader in another time zone sees
**Jan 15 (Madrid)**, R58.7), Items (a meter and **2 of 10 done**), Overdue. The primary action is **Add a milestone** (a
dialog: name, an optional due date **Due at 00:00 the next day in Madrid, the project's time zone**, what it is). A
milestone opens its sheet: Where it stands (the meter, open items by state, overdue and due-after items), What it is,
and **Its work on the board** and Close milestone…. Closing with open items asks **Close Pricing proposal with 5 items
still open?**, **The 8 open items keep their state and keep naming the milestone.**, **Its watchers are told, with your
reason.**, **Why, naming the open items**, **Keep it open** and **Close milestone**. Empty: **Add what the project aims at**
**A milestone is a target with an optional date, such as a proposal to the pricing board or a public launch. Work
items and plans name one, and baton counts what is done of it.**

**Members** is one row list: Person, Role (Maintainer, Contributor, Viewer), From (**Lead of the Payments team**,
**Member of the Payments team**, **Grant by Lea Park: “Caps the fees in the fee engine.”**), Agents (the marks and their
names), and for a grant a revoke button on hover and focus. The primary action is **Grant a role** (person, role with
what it allows, a reason). Revoking asks **Revoke Cara Lind's role in EU fee launch?**, **Her 2 open items here go to the
person you choose, as one handoff.**, **Her claim on `src/fees/caps/**` moves with them; her agent's session there
ends.**, **She is told, with your reason.**, Who takes her work, the reason, **Keep her role** and the danger button
**Revoke the role**. Under the list: **Roles from the team change in the Payments team. A grant adds one person with a
reason; it stays if the project moves to another team.**

**Sources** is one row list: Source (icon and name), Kind (**SharePoint library**, **Research corpus, 14 entries**,
**BigQuery dataset, version 13**, **Folder, watched on 2 devices**, **GitHub repository**), Claimed now (**2 sections of EU
fee report.docx**, **Nothing**), Last change. A source opens its sheet: Where (address, added by, **Advisory: an edit made
in Word is not stopped**), Claimed now as pills, **Open in Live** and Remove…. The primary action **Add a
source** opens a sheet: **What kind of place is it?** as option cards (a document library, a folder on your devices, a
dataset, a research corpus, a repository, each with what can be claimed in it), then the command to copy, `baton
source bind --project acme/eu-fee-launch sharepoint://…`, and **Or ask your agent: “Add the Pricing library to EU fee
launch.”** (R58.10).

**Settings** is one form on the reading width: The project (name, status, priority, tags), Dates (the time zone with
**Work is overdue from 00:00 the day after its due date, in Madrid. People elsewhere see “due Jan 15 (Madrid)”.**),
Work (the default type, **New plans start open to take**, the work board's limits per column with **A column over its
limit warns; it never stops a move.**), Who sees it (option cards; narrowing to the team says **12 people lose access
and are told why** and asks for the reason), the owning team with **Move to another team…**, the policy link (**changing it
asks you to sign in again**), and Archive. Unsaved changes show the save bar: **You changed the In progress limit from 3
to 4.** [Discard] [Save changes]. **Archive** is refused while work is live (D145): the dialog's warning banner **Not
yet: 4 things are live here** **Archiving waits until each of them ends, so nobody is cut off mid-work.** lists each
claim, lock and run by name, with **Ask them to finish or hand over, or end the run from its page. Then archive with a
reason.** and Open the live board. Contributors read the form disabled, with **Lea Park and Raj Mehta, its maintainers,
change these**.

#### The handoff note and the sources, on the overview

- The note's sections read as a document (`--type-reading` at the reading measure), each with its byline: author,
  agent, date and the reason, as authored text. Sections are anchors (`#current-state`) that agents and people link.
  It is read-only in the console (R16.3, R16.6): **To change a section, ask your agent to update the handoff note.**
- Each source row has its kind icon (`library`, `folderSource`, `dataset`, `corpus`, `gitSource`), its name and its
  kind in words. A folder is watched only on devices that ran `baton watch add`; with none: **Not watched on any device
  yet. On a computer that syncs it, run `baton watch add "Pricing share" <folder>`.** with Copy. A corpus adds **Add an
  entry by asking your agent, or with `baton corpus add`.** (`baton_corpus_add` for a member who works only in a chat,
  D113). A project with git and other sources lists every source; nothing on the overview names a branch.
- A project status chip uses the project hues: Active (slate solid), Paused (gray dashed), Blocked (ochre), Done
  (green), Archived (muted dotted), shown in Settings and the Teams list.

| State | Copy |
| --- | --- |
| No note yet | **EU fee launch has no handoff note yet. Ask your agent to write its purpose and current state, or import it from devkit with `baton import devkit`.** |
| A section empty | **No current state written yet.** under its heading |
| Archived | Info banner: **Archived on Dec 19 by Lea Park** with the reason; **Its work, claims and history stay as they were, and nothing new starts here.** [Unarchive…] |
| Loading, error, permission denied | As the board |

### Work: the board and the list

**Where:** Work's home, `/projects/:org/:project/work` (Board) and `…/work/list` (List); its other views are Plans and
Milestones, all four as tabs under one header with **Add work item** as its primary and **Start a run…** (D1122,
[run-view.md](run-view.md#start-a-run)) as a secondary action before it. Every card and every step has
**Give to…** (D249), the one action that changes who does it, and it opens the same dialog everywhere. Prototype:
[`prototypes/modules/work.html`](prototypes/modules/work.html).

- **On every card:** the ⇄ (`arrow-right-left`) button in the card's top corner, always shown, never only on hover.
  Its accessible name is **Give Fee cap tests for DE and NL to…**; its visible tooltip **Give to…** shows on hover and
  on keyboard focus and stays while either lasts, also when the page scrolls or the pointer rests elsewhere (WCAG
  1.4.13; `interestfor` with `popover="hint"` in `baton-ui`). Esc hides it.
- **In the card's sheet:** **Open the item**, **Move to…** and **Give to…** (secondary, with the ⇄ icon), so a
  reader who opened the card finds the action there too. The sheet is a non-modal dialog beside the board from
  1100 px up; Esc closes it (`closedby="closerequest"`, with an Esc handler where `closedBy` is missing) and focus
  returns to the card's title.
- **The dialog**, one for cards, items and a plan's steps: the title **Give Fee cap tests for DE and NL to…**; **Who
  does it next**, the people first under the heading **People**, by name, as option rows two to a line, each with
  their open work (**Cara Lind, 2 of 4 open**), an away date in warning ink for someone away (**1 of 5 open, away until
  Jan 6**), and the current responsible shown but not selectable (**Raj Mehta, Has it now**, at full contrast); then
  the project's teams under their own heading **Teams** (D278: R54 allows a team as responsible), each with its size
  and its lane (**Payments team, 3 people, 1 open in its lane**; **Ledger team, 2 people, nothing in its lane**). The
  headings are the labels of two groups of one radio group (`role="group"`). When the project has more than 8 people,
  a search field, **Find a person** (its placeholder and accessible name), sits above the headings and takes the focus
  when the dialog opens; it filters people and teams by any part of the name as you type, keeps the chosen row in view,
  hides a heading with nothing under it, says the count in a polite status under the field (**1 team matches**, **2
  people and 1 team match**), and with no match says **Nobody in EU fee launch matches “Mara K”. Search by first or
  last name, or by team.**; the list then scrolls under the field (at most 24 rem, half the screen on a phone), so
  the reason and the buttons stay in view. Once a person or a team is chosen, the consequences appear under the
  choice (a polite live region): **Raj Mehta is away until Jan 6 and sees your reason when back.** (not away: **Raj
  Mehta is told, with your reason.**; nobody had it: no line; a team: **It leaves the Payments team's lane.**) and
  **Cara Lind finds it in the inbox. Cara has 2 of 4 open, 3 after this.** (a team: **It goes to the Payments
  team's lane: the first of its 3 people to take it holds it.**, the primary **Give it to the Payments team**, the
  toast **Given to the Payments team.**); the reason, **Why, shown to Raj and Cara**
  (before a choice: **Why, shown to Raj and the person you choose**); **Keep it with Raj** (nobody had it: **Cancel**; a team had it: **Keep it with the Payments team**)
  and the primary **Give it to Cara**, which reads **Give it** and is disabled until a person is chosen. Toast:
  **Given to Cara Lind. Raj sees your reason when back.** The copy names no pronoun, so it reads the same for every
  person. The Move to menu's **Give to** group opens this dialog with its person chosen.

**The question:** what is open in this project, who has it, and what is in the way?
**Who:** everyone who can see the project. The reader's own work across projects is [My work](#my-work), a list
grouped by project, never this board.
**Reads:** `GET /v1/board?project=…&by=person&…` (ADR 0045 decision 1: columns with counts and WIP limits, lanes with
their cells, each card a `BoardCard` with its `moves`), `GET /v1/board/cards` for the rest of a cell.
**Acts:** `POST /v1/items/{id}:move` (an event, a new responsible, a position, with `base_version`), which answers
`MoveResult` with `warnings`; a move into the mover's own lane that the rule refuses answers `take_requested`.
Prototype: [`prototypes/work.html`](prototypes/work.html), as a list [`prototypes/items.html`](prototypes/items.html).

```text
Work                          [⟲ Now ▾] [Board|List] [Group: Person] [Filter] [Start a run…] [Add work item]
11 open items and 2 done in EU fee launch; 2 have nobody on them
Backlog and Canceled are hidden: 1 item in the backlog.  Show columns
 Ready        4 │ In progress  ⚠ 4 of 3 │ Blocked      1 │ In review    2 │ Done          2
▾ ◌ Nobody yet  1 card
 ┌Source review…┐
 │Research, EU… │
 │(Take request)│
 │◌             │
 └──────────────┘
▾ (PA) Payments team  1 card  The first member to take it holds it
▾ (AR) Ana Ruiz  3 cards
 ┌Interview two…┐ ┌EU fee benchm…┐                                    ┌Desk research ┐
 │Research, EU… │ │Research, EU… │                                    │Research, EU… │
 │(AR) ⚠ Overdue│ │↪ Step 6 of 8 │                                    │(Approved)    │
 └──────────────┘ │(Source chang)│                                    └──────────────┘
                  │(AR🤖)  Due Jan 9│
▾ (RM) Raj Mehta  1 card  ✈ away until Jan 6
```

- **Columns** are the item states in order. The board opens on Ready, In progress, Blocked, In review and Done
  (closed in the last 14 days); Backlog and Canceled are hidden by default and come back from **Show the board**
  (the View popover), which also picks the lanes. The columns a person shows are remembered per person and project
  and go into the URL (`columns=…`), like the filters (D165). A board never adds a state (R57.2).
- **WIP limits warn** (D140): the head shows **4 of 3** in warning ink with the warning icon, and for a screen reader
  **4 cards, of a limit of 3, over the limit**. A move into a column at or over its limit goes through; its toast adds
  **In progress is over its limit of 3.** (`ChangeWarning.text`).
- **Lanes** (R57.3): Nobody yet first, then a lane per team, then one per person by name with **(you)** on the
  reader's, each person's agents' cards inside the person's lane. A lane head is a disclosure button: mark, name,
  count, and for an away person **away until Jan 6** with the plane icon in warning ink. **By plan, milestone or
  priority** the lanes only group (H5): an info banner says **Lanes by plan only group the cards. Move a card between
  columns, or give it to someone from its Move to menu. Moving it to another plan is in the next release.**
- **A card** (R57.5): its title is the button that opens its sheet; one meta line with the kind's icon, the kind and
  the source (**Analysis, `sales.orders`**); at most one note line each for Blocked by, Step 6 of 8, who waits for it,
  and the responsible's away dates; at most two chips (R44 marks, **Ana asks to take**, Approved); a footer with the
  responsible's mark (an agent shows its person's initials with the agent badge; a team its square; nobody a dashed
  circle) and the due date, **Due Jan 9**, or **Overdue, due Dec 20** in warning ink with the calendar icon. The id, the
  priority and the labels are in the card's description (`aria-describedby`), its tooltip and its sheet, so cards
  stay one glance wide.
- **The card's sheet** (440 px, beside the board): State, Responsible, Accountable, Due, Priority, Milestone, Plan,
  Works in, Labels; Consulted and Informed; **In the way** with a sentence when something is (**Blocked by EU fee
  volumes, which Ben Okafor's Codex is computing.**); **Open the item**, **Move to…** and **Give to…**.
- **Moves** (R57.7, R57.9): drag; or Space to pick a focused card up, the arrows to move it, Space to drop, Escape to
  put it back (Enter opens the sheet); or the card's Move to menu with three groups: **Column** (only what its state
  machine allows from its state: from In progress, Ready, Blocked, In review, Done), **Give to** (when lanes are
  people, the lanes in the board's order, the card's own left out: **Nobody yet**, the project's teams, then its
  people by name; D1033) and **Place** (top of its column). Picking a team or a person opens the Give to… dialog with
  it chosen. **Nobody yet** is the unassigned lane's one name, from the server's lane label to the menu (D1040; never
  Unassigned). Moving a card someone has to Nobody yet, by the menu or a drag, asks first: **Move Fee cap tests for DE
  and NL to Nobody yet?**, **It waits in Nobody yet; anyone in EU fee launch can ask to take it.**, **Raj Mehta is
  told, with your reason.**, the reason, **Keep it with Raj** and the primary **Move it to Nobody yet**; the toast
  **Moved “Fee cap tests for DE and NL” to Nobody yet. Raj Mehta is told.** offers Undo. A move that replaces a
  responsible asks first in the Give to… dialog with the person chosen, **Ana Ruiz is told, with your reason.** and **Ben Okafor finds it in the inbox.
  Ben has 3 of 5 open, 4 after this.**, the reason field (10 to 500 characters), **Keep it with Ana** and **Give it to
  Ben**. Blocking asks **Block Interview two DE acquirers?** with **What is it waiting for?** and **Block it**. Moving a card
  into your own lane when you may not assign it to yourself leaves it where it was, adds **Lea asks to take** and says
  who decides. A refused move springs back with the reason in the card in danger ink: **Ana's Claude is working on
  it: ask for a handoff instead.** A moved card settles in 250 ms; the toast offers Undo.
- **Phone** (390 px): the view controls show their icons with their names for screen readers; the board scrolls
  sideways one column at a time (scroll snap), every lane with it; Move to is the move.
- **The list** (Board | List): one row list, Work (kind icon and title), State, Responsible, Priority (High, Normal,
  Low; D166, because priority is not on the card face and a lead triages by it), Due, Milestone, by state then the
  board's order; a search field filters by title or id. It lists the open items and the backlog, never Done, and its
  context line counts both: **11 open items and 1 in the backlog in EU fee launch; 2 have nobody on them**.

| State | Copy |
| --- | --- |
| By person | As above |
| By plan | The info banner above; Move to has no Give to group |
| Filtered | Context **3 of 11 open items, in the milestone Public launch**; the filter chips under the header, each with its remove button, and Clear filters |
| Filters match nothing | **Raj Mehta has no blocked work** **Raj has 1 open item, Fee cap tests for DE and NL, and it is ready. Remove a filter to see it.** [Remove Blocked] |
| No work yet | **Add the first piece of work** **A work item is anything someone does in EU fee launch: a research question, a section of a document, an analysis, a change to a repository. Add one with Add work item, or ask your agent to add the work of a plan.** with **Open the plans**; the header's **Add work item** stays the primary. Last, in `--muted`: **Work kept in devkit comes over with its import, `baton import devkit`.** |
| Loading | Column heads and cards in the skeleton tone at their real size; the context line **Loading the work board…** is the polite status |
| Error | Danger banner: **baton could not load the work board** **Nothing changed. Your agents keep working, and Live still shows who works now.** [Try again] |
| Archived (read-only) | Info banner: **Archived on Dec 19 by Lea Park** **“Launch moved to Q2; keeping the study as it was.” Cards do not move. A maintainer can unarchive it in Settings.** [Open settings]; cards are not draggable and have no Move to |
| A past moment | The time control's banner; the board as it was, no moves |

### Add work item

**The question:** what is this piece of work, and where does it go?
**Who:** contributors, maintainers and admins of the project; readers do not see the button. **Where:** the primary
action of Work (board and list). **Reads:** the project's item types with their current template
versions (`GET /v1/item-types`), its plans the reader may add to, its milestones, its team. **Acts:** `createItem`
with `project`, `type`, `title`, the template's `fields` and description sections, `state` (`ready` or `backlog`),
`priority`, `plan`, `milestone`, `due_date` and one of `assignee_member` or `assignee_team`. It creates; it never
edits (D186, R16.6). Prototype: **Add work item** on [`prototypes/work.html`](prototypes/work.html) and
[`prototypes/items.html`](prototypes/items.html), from [`prototypes/add-item.js`](prototypes/add-item.js).

A modal dialog (`showModal()`; full screen below 760 px), because what it creates appears on everyone's board and
may land on someone's lane. The order of the form is the order of the decision: what kind of work, what it is, who
does it, where it goes.

```text
┌ Add work item to EU fee launch ───────────────────────────────────────┐
│ Kind of work  [Research                                          ▾]   │
│   Answer a question from sources, with findings that cite them. Done  │
│   when: every finding has at least one citation, and every citation   │
│   passed a fact check.                                                │
│ Title         [IT fees                                             ]  │
│ Question      [What do card fees cost small merchants in Italy, …  ]  │
│               [                                                    ]  │
│ ▸ More from the research template: Scope, Sources to use, Due         │
│ Who does it   [Nobody yet                                        ▾]   │
│   It waits in Nobody yet; anyone in EU fee launch can take it.        │
│ Plan [EU fee launch plan        ▾]  Milestone [Pricing proposal, Jan 15 ▾]│
│ Priority [Normal                ▾]                                    │
│   Lea Park answers for it, as the plan's default accountable. Its     │
│   owner and its watchers are told.                                    │
│ Starts in  (●) Ready     On the board now, for someone to start       │
│            ( ) Backlog   Kept off the board until someone moves it    │
│                                                     [Cancel] [Add work item] │
└───────────────────────────────────────────────────────────────────────┘
```

- **Kind of work** is the item type, a native `select` grouped with non-code work first: **Research and writing**
  (Research, Document, Review, Decision, Deliverable), **Data** (Analysis, Data), **Any work** (Task),
  **Software** (Feature, Bug, Spike), then **Acme's types** (the organization's own, such as Market brief). It opens
  on the project's default type (**New work items are** in its settings). Under it, the template's description and
  its done-when, with the checks and approvals done needs in plain words (**It needs a peer review and 1
  approval.**), so nobody learns them from a refusal later.
- **Title**, required, 1 to 200 characters.
- **The template's parts:** its required fields and sections, in the template's order, right under the title; a
  section is a text area at the reading measure, a text field a one-line field, a date a date field with the
  project's time zone in its hint, a link a URL field (**A link to it, such as its SharePoint, Drive or BigQuery
  address**), a choice a `select`. The optional ones fold under one disclosure, **More from the research template:
  Scope, Sources to use, Due**, closed. Changing the kind keeps the title and every part both kinds share (Question
  from Research to Analysis); the rest goes. For each built-in type:

  | Kind | Required | Optional |
  | --- | --- | --- |
  | Research | Question | Scope, Sources to use, Due |
  | Document | Audience, Purpose | Document (a link), Outline |
  | Analysis | Question | Inputs, Method |
  | Data | Dataset (a link), Change, Validation rules | none |
  | Review | Subject | Criteria |
  | Decision | Question, Options | Recommendation |
  | Deliverable | Recipient, Format, Due | Contents |
  | Task | none | Context |
  | Feature | none | Context, Scope |
  | Bug | Symptom | Steps to reproduce, Expected, Actual |
  | Spike | Question | Timebox |

- **Who does it**, a `select`: **Nobody yet** (the default), **Me, Lea Park**, the project's team, then its people
  by name, an away person with their dates (**Raj Mehta, away until Jan 6**). Its hint says what happens: **It
  waits in Nobody yet; anyone in EU fee launch can take it.**, **The first member to take it holds it.**, **Ana Ruiz
  is told and finds it in her inbox and on her lane.** Giving it to someone else follows the one rule for who does
  what (ADR 0044): the console is the person, so it may.
- **Plan, Milestone, Priority** sit on a grid of 12rem columns: Plan and Milestone share the first row, Priority goes
  under Plan (one column on phones). Plan lists only the plans the reader may add to
  (their owner, a maintainer or an admin, R26.9), then **In no plan**; it opens on the plan the board is filtered by,
  or the project's only open plan, else **In no plan**. The line under the row names the accountable it gets: **Lea
  Park answers for it, as the plan's default accountable. Its owner and its watchers are told.** or **In no plan,
  nobody answers for it until someone sets its accountable.** Priority opens on **Normal**.
- **Starts in** is two option cards, **Ready** (the default) and **Backlog**.
- **Add work item** is the amber primary, disabled until the title and every required part are filled; **Cancel**
  closes it. Escape or Cancel with anything typed asks first: **Discard this work item?** **What you wrote is not
  kept.** with **Keep writing** and **Discard**.

| State | Copy |
| --- | --- |
| Added | The dialog closes; the card appears in its lane and column, focus moves to it, and the toast says **Added IT fees to Ready, with nobody on it yet.** (**…, for Ana Ruiz.**, **…, on your lane.**, **Added IT fees to Backlog.** with **Show the backlog**) |
| A required part empty on leaving it | Under the field, in danger ink with the `error` icon: **Write the question this research answers.** (each part: **Write its audience.**, **Add the dataset's link.**) |
| A part the template refuses (422, R41.4) | The problem's text under that field, focus on it: **Due must be a date after today.** |
| The template changed while open | A warning banner in the dialog: **The research template has a new version, 2. The form now follows it; check the parts marked new.** Each new part shows **New** after its label |
| Not allowed in that plan (403) | An error banner above the actions: **Only the plan's owner, a maintainer or an admin adds work to EU fee launch plan. Add it in no plan, or ask Lea Park.** The plan field gets focus |
| baton does not answer | **baton did not answer, so nothing was added. What you wrote is kept; try again.** The action stays |
| Read-only project or a past moment | No **Add work item** button; the archived banner or the time control's banner says why |

### Work item

**The question:** what is this item, where does it stand, and what did the work produce?
**Reads:** `GET /v1/items/{id}`, `GET /v1/items/{id}/children`, `GET /v1/items/{id}/dependencies`,
`GET /v1/items/{id}/comments`, `GET /v1/items/{id}/changelog`, `GET /v1/activities?item=…`, `GET
/v1/results?item=…`, `GET /v1/accounting/time?item=…`. **Acts:** `POST /v1/items/{id}/comments` (with mentions),
`PUT|DELETE /v1/items/{id}/watchers/me` (see [decisions](#decisions-taken-in-this-design)).

```text
3 Fees by country                                                                         [👁 Watch] [⋯]
Writing, section 3 of EU fee report.docx; done needs 1 more criterion and 1 approval
┌ What it is · Version 6, Lea Park, Dec 19 ─────────────────────┐ ┌ Who does what · From EU fee launch plan ───┐
│ The fees for card-present and card-not-present payments in DE, │ │ R Does it         (LP🤖) Lea Park · Cowork  │
│ FR, NL and ES, each with its source and date, and the volume   │ │ A Answers for it  (LP) Lea Park             │
│ each fee applies to from Ben's analysis.                       │ │ C Asked           (BO) Ben Okafor           │
│ Done when                                                      │ │ I Told            Raj Mehta and 2 watchers  │
│  ✓ Every fee cites a source from 2025 or later                 │ │ [Change in the plan]                        │
│  ○ The volume table uses sales.orders v13                      │ └─────────────────────────────────────────────┘
└────────────────────────────────────────────────────────────────┘ ┌ Details · DOC-ii8w0c3fbyxa ─────────────────┐
┌ Work and results · Each session's work on it, newest first ────┐ │ State      (In progress)                    │
│ (LP🤖) Drafting the NL row                (Running)  Since 10:12│ │ Lock       Lea Park's; it renews with any   │
│ (LP🤖) DE and FR drafted, version 4       (Recorded)      09:58 │ │            of her work on it                │
│ (BO)   Peer review of the DE fees         (Passed)    Yesterday │ │ Due        Jan 9                            │
└────────────────────────────────────────────────────────────────┘ │ Milestone  Pricing proposal, due Jan 15     │
┌ Comments · 2 comments ─────────────────────────────────────────┐ │ Works in   Pricing › EU fee report.docx     │
│ (BO) Ben Okafor yesterday at 16:40                             │ │ Waits on   EU fee volumes, in progress      │
│      The NL volumes are in. @Lea Park the table needs v13 …    │ │ Labels     report                           │
│ (LP) Lea Park with Claude Cowork, today at 09:41               │ │ Time       Your own time on it shows only   │
│      Thanks. Waiting for your v13 run before I paste the table.│ │            to you: 1 h 40 min               │
│ [ Comment, or @ to mention someone                ] [Comment]  │ └─────────────────────────────────────────────┘
└────────────────────────────────────────────────────────────────┘ ┌ Claimed now · Parts of its source held for it┐
                                                                   │ (🔒 3 Fees by country)  (⧗ Ben waits)       │
                                                                   └─────────────────────────────────────────────┘
```

The second state is a code item in **Payments**, on the same layout: **Refund webhook retries**, context **Task,
in Refunds API; Ana Ruiz is on it with Claude Code**, a breadcrumb **Payments › Refunds API** above the title
(an item with parents), Details with **Lock: Ana Ruiz's, on the branch feat/refunds; it lapses at 18:02 if no
session works there**, **Blocked by: Currency table migration (Done)**, **Children: Refund webhook retries
(Blocked), Partial refunds (Ready)** and **External: github.com/acme/payments/issues/142**, and in Work and results
the commit `c3d4e5f` (**Approved**, **Observed**, 2 checks passed) with **Trace**. Prototype:
[`item.html`](prototypes/item.html) for the first state.

- Tabs: **Details** (this layout), **Run** (the [Run view](run-view.md), D421) and **Changes**, under the header
  (`/items/:id`, `/items/:id/run`, `/items/:id/changes`).
- Hierarchy: an item with parents has a breadcrumb of them (at most 5 levels, R25.2) above its title; children are
  listed in Details with their state.
- The context line says the kind and where the work is, then what done still needs (the **Done needs** rule below).
  Who does it is in **Who does what**, with the person first and their agent after them. **Answers for it** reads as
  the plan does: the item's own accountable, else its plan's default with the source (**Lea Park, the plan's
  default**); **Nobody yet** only when neither is set, so the item and its plan row never disagree. The item page is
  the record itself, so its Who does what names wrap whole and are never cut (D1113); the plan's rows may cut them,
  whole in the unit sheet.
- The lock is a Details line in words: whose, how it renews, and when it lapses; on code work, on which branch. Its
  owner reads **Yours; it renews with any of your work on it**.
- Time: the estimate, and the spent time the item read gives (`spent_minutes`, ADR 0058 point 7), with no words
  beyond the number: **Spent 6 h 50**. It counts the reader's own time, and others' time on days (one kind of work
  each) that cover at least 3 people, the reader among them, once the day is 7 days old. It never says how many
  people worked on the item. Null, when the item has time and none of it may be counted for this reader, reads **Not
  shown yet**; no time at all reads **None yet**. The term's hint gives the rule: **Your own time, and others' time
  on days you and at least 2 others worked on it, from a week after each day.**
- Done-when criteria are a list, not form controls: `circle-check` in `--item-done-ink` for a met criterion and
  `circle` in `--muted` for an open one, each with the hidden word **Done:** or **Not done:** before its text.
  Requirement anchors link to the plan.
- Results show their verification chip and source chip, with **Trace** to the trace explorer. A one-member
  organization's self-approval shows its label (R33.8).
- Comments: oldest first, each as authored text; mentions render as the person's name with the `mention` icon
  (resolved at write time, R25.4) and are never markup. The composer suggests members and teams after `@` as a
  listbox (combobox pattern), sends with **Comment**, and keeps the draft if sending fails. Own comments have **Edit**
  and **Delete** (**Delete your comment? The text is erased; the journal keeps that a comment was deleted.**).
- The item's menu (⋯): **Show on the work board**, **Trace its results**, **See its changes** (the item's
  **Changes** tab, D421: each change as a line with its version, time, attribution line, change and reason) and **Copy the
  command to change it**.
- Editing the item itself is not in v1 (R16.6; D186 adds creating, not editing): the menu copies
  `baton task edit DOC-ii8w0c3fbyxa`, and an agent changes it the same way.

**Items of the other types** (R41, R44; C27). Every type has a template: its fields, its sections, its done-when
criteria, the checks and approvals done needs, and the result kinds it expects. The item shows them in the template's
order, and a line under the header says what done still needs, so nobody learns it from a refusal:

```text
EU fee launch › EU fee benchmarks
RS-ii8vx2k4m9pq · Research · template version 1                (In progress) (Now)   [⟲ Now ▾] [Watch]
EU fee benchmarks
Done needs a passed fact check of every finding: 1 of 3 passed. DE fees' source changed; FR fees' source is missing.
Assignee Ana Ruiz · Due Dec 23 (in 2 days) · Lock Ana Ruiz, lapses 18:02 if no session works on it
Run  Market and desk research, version 1 · step 6 of 8, Fact check (Running) · Ben Okafor · Claude Cowork   [Open the run]
──────── Question ───────────────────────────────────────────
What do card and bank payments cost small merchants in Germany, France, the Netherlands, Italy and Spain?
──────── Scope ──────────────────────────────────────────────
Small merchants; 2026 price lists of the largest acquirers.
──────── Sources to use ─────────────────────────────────────
The corpus EU fee benchmarks and the acquirers' public price lists.
──────── Done when ──────────────────────────────────────────
 ○ Every finding has at least one citation, and every citation passed a fact check.
──────── Findings (3) ───────────────────────────────────────
 DE fees  (Source changed)     FR fees  (Source missing)     NL fees  (Passed)   … each as a finding block
──────── Results (1) ────────────────────────────────────────
 Analysis "EU fee volumes" (Input changed since the analysis) · Ben Okafor · Claude Cowork · 10:31
    Read sales.orders, region=eu, v12 (Dec 20, 1,180,442 rows). v13 was recorded at 10:40.    [Trace]
──────── Comments (1) ───────────── Changelog (9) ───────────
```

- **Fields** of the template show as the label and value pairs under the title (Due, Recipient, Format, Dataset), in
  the template's order; an empty optional field is left out; an empty required field cannot exist (R41.4).
- **Sections** of the template (Question, Scope, Outline, Method, Change, Validation rules, Contents) show as the
  description's headings, in `--type-reading` at the reading measure. A required section is never empty.
- **“Done needs”** is computed from the template and, when a run follows a playbook, from the step's requirements
  (their union, ADR 0034): each unmet requirement once, in the order criteria, checks, approvals, with counts. Examples:
  **Done needs a peer review and 1 approval.** (a document whose peer review and approval are both missing), **Done needs
  1 approval by a maintainer of EU fee launch.** (the deliverable), **Done needs a data validation of a dataset
  version.** (a data item). When nothing is left: **Everything done needs is in place.** in `--item-done-ink` with the
  `circle-check` icon. No reason replaces a required check or approval, so the line never offers one.
- **Template version:** **template version 1** after the type. When a newer version is published: **Template version 1.
  Version 2 is published; this item stays on version 1 until someone moves it with a reason.** and the command to
  copy, `baton task move-template RS-ii8vx2k4m9pq --version 2 --reason "…"` (R41.5).
- **Findings** use the [finding block](#findings-citations-and-marks); more than 5 fold to their title lines with
  **Show all 12 findings**. **Results** of the new kinds (dataset version, analysis, report, deck) show their kind, the
  facts of the finding block's rules, their marks and Trace.
- **A deliverable** (`DLV-ii8vx3n5p7rs` **EU fee report**): fields Recipient Lea Park, Format Word document (`EU fee
  study.docx`), Due Jan 8; the section Contents; then **Built on** lists what it uses with every mark first: **Uses 3
  findings and 1 analysis. 1 finding's source changed (DE fees), 1 finding's source is missing (FR fees), and the
  analysis's input changed (EU fee volumes).** Its approval line names the inputs an approver wrote (D78): **Lea Park
  may approve it; she wrote none of its inputs.** (to Lea herself: **You may approve it; you wrote none of its
  inputs.**). While her approval request is open (D115), the Done needs line ends,
  for Lea only, with **Waits for your approval.** and **Open it in your inbox**; others read **Waits for Lea Park's
  approval, asked Jan 7 at 15:31.** The console approves there, never on the item, so the marks and the evidence are
  always read first.
- **The run line** names the playbook, its pinned version and the current step, and opens the item's [Run](#run) tab. An
  item without a playbook reads **Follows the research type's single-step procedure.** with no link.
- In a past moment the item is as it was: fields, findings and marks of that journal position; no composer, no
  Watch.

| State | Copy |
| --- | --- |
| Not found | **No item T-ihu5cyodam7 in your projects. Check the id; ids never change once given.** |
| Closed | Done or Canceled chip in the header and **Closed Dec 20 by Lea Park: (the reason)** |
| No comments | **No comments yet. Mention someone with @ to bring them in.** |
| Comment failed | **Your comment was not posted: (the problem). Your text is kept below.** |
| Locked by someone else | Comments, links and watching still work (R24.4); nothing else is offered |
| Loading, error, permission denied | As the board |

### Run

**The question:** where does this run stand, and who or what does it wait for now? (D94, D421, R16.13, R45, R49,
R52.8)

The Run view is the **Run** tab of its item's page in Work (`/items/:id/run`, a step at `?step=8`), and `/runs/:run`
opens any run, with the run's own header when it has no item (D421). Its run controls (D1122) are for the people the
API lets act: **Start step n** on a ready step and the **Move step n** menu (close, block, unblock, skip, reopen) for
the step's assignee and the run's owner, and **Carry into a session…** on an orphaned run's banner for its owner,
listing her live sessions of the run's project and her others disabled with **Works in Payments.**; the inbox
approves, Who does what gives a step to someone, and the command to copy stays beside each control. Under the
item's header come the status line (the run's state, **3 of 6 steps done · 2 skipped**, **Now 6. Fact check**), then
the steps as an ordered list whose leading closed steps fold into one row (D422), with every open step expanded: who
it waits for first, then **To start**, **To close**, its marks, **Closes as**, its approvals and its last checkpoint.
A run that failed reads in words on its step, and a run ended before its steps closed gets the state **Ended** (D423).

Its full design, with every state and its copy, the phone layout, the inbox's step approval of AC-276 and what the
contract still needs, is in [run-view.md](run-view.md). Prototype: the Run sheet of
[`item-research.html`](prototypes/item-research.html) shows the steps, their needs and the past-moment states; its
440 px sheet form is replaced by the tab.

### Work: Plans and Who does what

**Where:** Work's Plans view, `/projects/:org/:project/work/plans`; a plan keeps its own page at `/plans/:id`, with
the trail **EU fee launch › Work**. A plan's **Reassign…** is **Give to…**, the dialog of the board; its take request
cards move to the Inbox (D250), and a row that has one shows the chip **Ana asks to take** with the link **Answer in
your inbox**.

**The questions:** Plans: which plans does this project follow, and is each one covered? A plan's Who does what: who
does which part of it, who answers for it, and is it covered?
**Reads:** `GET /v1/plans?project=…`, `GET /v1/plans/{id}`, `getPlanWork` (`PlanWork` with its totals and each
person's `Load`, in name order), `previewDistribution`, `GET /v1/plans/{id}/revisions`.
**Acts:** `assignItem`, `assignStep` (one `AssignmentChange`: responsible, accountable, consulted and informed, with a
reason when it replaces someone), `takeItem`, `takeStep`, `answerRequest`, `declineRequest`, `applyDistribution`,
`updatePlanSettings` (ADR 0044). Prototypes: [`plans.html`](prototypes/plans.html), [`plan.html`](prototypes/plan.html).

**Plans** is one row list: Plan, State (Approved, Draft, Document, Superseded), Owner, Who does what (**3 of 15 with
nobody** in warning ink, **Everyone has their part**, **A document holds no work**), Changed. It has no primary
action and no New plan (D186): a plan is written with an agent and saved in baton, and the console reads it,
distributes its work and shows who does what. Empty: **Write the first plan with your agent** **A plan says what EU
fee launch will do and holds its work: each item and step with who does it and who answers for it. Write it with
your agent, and it saves the plan in baton as a draft you own. Ask it: “Write a plan for EU fee launch with me and
save it in baton.”** Then **Already wrote one? Save it from your terminal:** with the command to copy, `baton plan
new "EU fee launch plan" --kind plan --file plan.md --project acme/eu-fee-launch`, and last, in `--muted`, **Plans
kept in devkit come over with its import, `baton import devkit`.** devkit is one source of plans among others, so it
gets a line, never a button or a step of its own, and no path on anyone's computer appears in the copy.

**A plan** has a page header (**EU fee launch plan**, **Lea Park owns it, approved at version 4, for Pricing proposal due
Jan 15**), Plan settings (a popover: Open to take, the accountable for new work, the milestone; **They never change the
plan's text or its approval**) and, for its owner, the one primary action **Distribute…**. Page tabs: **Who does
what** (with the count of units with nobody), **The plan** (the text at the reading measure, with its approval) and
**Changes** (every assignment change, newest first, each with its reason).

```text
EU fee launch plan                                   [⟲ Now ▾] [⚙ Plan settings] [Distribute…]
Lea Park owns it, approved at version 4, for Pricing proposal due Jan 15
 Who does what (3) | The plan | Changes
┌ Work in this plan ─────────────────────────────────────────────┐ ┌ People on this plan ──────┐
│ Work                      State        Responsible     Accountable│ │ (AR) Ana Ruiz       4 of 5 │
│ ≡ EU fee benchmarks       (In progress) (AR🤖) Ana Ruiz · Cl… Lea Park│ │ (BO) Ben Okafor     3 of 5 │
│   7 Draft the summary     (Pending)    ◌ Assign…        Lea Park │ │ (RM) Raj Mehta  ✈ Away     │
│ ≡ Source review for FR…   (Ready)      ◌ Nobody (Ana asks) Lea Park│ └───────────────────────────┘
│ ≡ 4 Recommendation        (Ready)      (PA) Payments team Lea Park│ ┌ Ana asks to take Source… ─┐
│ ≡ Fee cap tests for DE…   (Ready)      (RM) Raj ✈ Away   Raj Mehta │ │ “I have the FR sources…”  │
└────────────────────────────────────────────────────────────────┘ │ [Accept] Decline…         │
                                                                    └───────────────────────────┘
```

- **Rows:** one per item, with the steps of its run indented under it behind a step number tile. Work (kind icon and
  title, the row's button that opens the unit's sheet), State, Responsible (the mark, the person first: **Ana Ruiz ·
  Claude**), Accountable, and a More menu (Who else is on it, Open the item).
- **What the reader can do, in the Responsible cell:** every row and step shows the board's ⇄ button, named by its
  unit (**Give Write the report to…**, tooltip **Give to…**), to who may give it, whoever holds it now; it opens the
  board's Give dialog with the project's people and teams (D249: one dialog everywhere; a running step's dialog says
  who has it and who is told). The reader's own work adds **Hand back…**. Nobody's work shows **Ask to take it** to
  everyone else, which becomes **You asked** (a violet dashed chip) and a card **You
  asked to take step 7, Draft the summary** with **Lea Park decides; she owns the plan**, **It is open until she answers
  or until tomorrow at 10:40.** and Withdraw. A team's work shows **Take it** to its members, which takes it at once
  (R56.1). Work under someone's lock or in a running step offers no take to members: they ask for a handoff.
- **People on this plan:** each person in name order with their load (**4 of 5**: open items and steps of what they
  take on at once), and **Away until Jan 6** in warning ink; never sorted by it (R59.6). Footer: Open the Payments team.
- **Take requests** the reader decides sit under it as action cards: **Ana asks to take Source review for FR fees**,
  **Today at 10:12, she has 4 of 5 open**, her note, Accept and Decline…. Decline asks **Decline Ana's request to take
  Source review for FR fees?** with **The work stays with nobody, and Ana sees your reason.** and **Others can still ask
  to take it.**, a reason of 10 to 500 characters, **Keep the request** and the danger button **Decline the request**.
- **The unit's sheet:** Who does what, four rows with the RACI chips (R Does it, A Answers for it, C Asked, I Told),
  each with Give to… (R), Change… (A) or Add… (C, I) for who may, one grid row per role at every width (chip, holder,
  then the action sized to its text at the row's end); **Asked hear when it starts; told hear when it changes.
  Approval follows the item's type, not these roles.**; Now; History, each change with its reason. The plan's column
  headers keep Responsible and Accountable; the sheet and the item use the plain labels.
- **Beside an open sheet:** from 1100 px the sheet sits beside the plan, and the Work in this plan card is a size
  container: when it is narrower than 40rem its rows take the phone layout (title on the first line, state and
  Responsible on the second, Accountable and More on the third), the selected row keeps its highlight, and People on
  this plan is hidden until the sheet closes.
- **Reassign:** **Give Fee cap tests for DE and NL to Cara Lind?**, **Raj Mehta is told, with your reason, when he is
  back on Jan 6.**, **Cara Lind finds it in her inbox. She has 2 of 4 open, 3 after this.**, the reason, **Keep it with
  Raj** and **Give it to Cara**. Setting a responsible where there was none needs no reason (R54.4).
- **Hand back** (D159): **Hand back Fee elasticity by segment?**, **It goes back to nobody, and anyone in EU fee launch
  can ask to take it.**, **Lea Park, who gave it to you, and its 1 watcher are told, with your reason.**, the reason,
  **Keep it** and **Hand it back**.
- **Distribute** (R55, the 760 px dialog): **Distribute the open work of EU fee launch plan?**; three checkboxes, **Who
  can do it: people and agents with the capability the work names**, **Who has room: the most free capacity, and not
  away** and **Also reassign work nobody has started**; the preview as one row list, Work, Now, After, Why, the Why in
  the server's fixed words (**has research; free capacity 1**; **No one with code has free capacity: Raj Mehta is away
  until Jan 6.** in warning ink, the After cell **Stays with nobody**); each After is a button that opens the picker to
  override it; **11 units stay as they are** folds the units it leaves alone with why (**4 in progress or in review:
  work someone is doing changes hands only by a handoff.**); the reason, **Why, shown to the 3 people it changes**; and
  **Apply to 3 units**, which counts what it changes. A plan with nothing to assign says **This plan has no work to
  assign.** and offers no apply. A stale apply (412) keeps the dialog open with a warning banner, **Something changed
  since this preview, so nothing was applied** **Ana Ruiz · Claude in claude.ai: capacity 3 → 1. The preview below is new; check
  it and apply again.** and the fresh preview. After applying: **Applied to 3 units. Ana Ruiz, Lea Park and Cara Lind
  each get one inbox entry with your reason.**
- **The plan** tab: the approval as a success banner (**Approved at version 4 by Raj Mehta on Dec 19. Assigning work
  and changing settings never changes the text or its approval.**), then the body at the reading measure; tables and
  code scroll in their own focusable region. **Changes**: one row list, who did what, the reason, when.

| State | Copy |
| --- | --- |
| Lea, the owner | As above, with Distribute… and the take request card |
| Ben, a contributor | Context **Lea Park owns it and decides who does what**; no Distribute; Ask to take it, Take it on the team's work, Hand back… on his own |
| Ben asked to take a step | **You asked** in the row; the card in the aside |
| Approved, then revised (the approval reset, AC-101) | The approval line reads **A draft again: version 4 changed the text approved at version 2, so it needs a new approval.** in place of **A draft: no version is approved yet.** The server clears the approved version on the reset, so the line comes from the newest revision that reset an approval (its `approval_reset_from`) with no approval after it. Plans' context ends **; EU fee launch plan is a draft again**, and version 4's row in Changes ends **, the approval of version 2 no longer holds**. A new approval replaces the line with **Approved at version 5 by …** |
| Superseded | Info banner: **This plan is superseded** **Its open work moved to EU fee launch, phase 2, with the reason “Split the launch from the study.” Nothing here changes.** [Open phase 2] |
| Loading | The list and the people card in the skeleton tone |
| Error | Danger banner: **baton could not load this plan** **Nothing changed. The work board still shows each item with its responsible.** [Try again] |
| Who does what fails alone | In its tab, a danger banner: **Who does what could not load** **Nothing changed. The work board still shows each item with its responsible.** [Retry] |
| No plans | As Plans' empty state |

### Project settings: Agent lessons

**Where:** `/projects/:org/:project/settings/lessons`, a page of Project settings. It opens on the project's lessons
with the filter **Waiting for confirmation** first when some wait (**14 lessons its agents follow; 3 wait for someone
to confirm them**); each waiting one has **Confirm for the team**. Under it, **Followed by every agent in EU fee launch** lists the 11
confirmed lessons, newest first, with who confirmed each and **Show all 11**, so the page opens on the project's
lessons even when nothing waits. The Inbox's request **Confirm 3 agent lessons for EU fee launch** links here.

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
2,403 lessons in Payments wait for confirmation. The 3 that agents wrote reach only their authors' agents; the
2,400 imported for ana@old-mac, a placeholder, reach no one yet.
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
  **Written by an agent**, `download` **Imported**), and its anchors in words (**When an agent touches `src/api/**` or runs
  `pytest`**). Before the button, the consequence in one sentence, computed from the project's members and the
  anchors, and who gets it today.
- **Confirm lesson** (secondary, one per row; the screen has no amber button until a set is selected) confirms at
  once, with no dialog, because the consequence is already on the row: toast **Confirmed. The agents of everyone in
  Payments get it when they touch `src/api/**` or run `pytest`.** The row leaves the list.
- **A filtered set:** with a filter that matches more than one lesson (Imported, an author, an anchor), a bar above
  the list states the set: **2,400 lessons imported on Dec 21, all by ana@old-mac, a placeholder from the devkit
  import. 1,812 anchor on paths and 588 on commands.** with the primary **Confirm all 2,400…**. Its dialog:

  ```text
  Confirm 2,400 imported lessons by ana@old-mac?
    • The agents of everyone in Payments (4 people) get each lesson when their work matches its anchors.
    • Each keeps its author, and the journal records you as the one who confirmed it.
    • Merging ana@old-mac into a member later changes the author they show, not their confirmation.
                                                   [Keep them waiting]  [Confirm 2,400 lessons]
  ```

  Toast: **Confirmed 2,400 lessons. The agents in Payments get them from their next call.** The count is the server's
  count of the filter at the time of the dialog; if it changed, the dialog says **2,412 lessons match now (12 more
  arrived). Confirm all 2,412?** before it runs.
- **The inbox request** (D69): while lessons wait, each person who may confirm them, the project's contributors and
  maintainers, has one item under **Waiting for you**, kept current: **Confirm 2,403 agent lessons for Payments**, with
  **Written by Ben's agent and imported for ana@old-mac** and **Since Dec 21**, linking here. Viewers and auditors,
  who may not confirm, get no item: a request they cannot answer is not theirs. The answer splits the count by
  who the lessons reach today, so a placeholder's lessons are never said to reach their author.

| State | Copy |
| --- | --- |
| Nothing waiting | **No lessons wait for confirmation in Payments.** Under **When lessons wait here**: **Lessons an agent writes, and lessons imported from someone other than the importer, wait here until a contributor or maintainer of Payments confirms them. Until then they reach only their author's agents.** |
| Read-only (viewer, auditor) | Banner: **Contributors and maintainers of Payments confirm lessons. As an auditor you can read what waits; confirming is not part of your role.** No buttons |
| Already confirmed meanwhile | **Ben Okafor confirmed this at 10:40.** and the row leaves the list |
| Many | 50 at a time, then **Show 50 more** with the count left |
| Loading, error | As the board; the error adds **Nothing changed: waiting lessons still reach only their authors.** |

Keyboard and screen reader: the list is a list of `article`s, each labeled by its author line; the consequence is
the button's description (`aria-describedby`), so a screen reader hears what confirming does before it presses.

### Inbox

**The question:** what waits for me, and what do I do about it?
**Reader:** every member, first thing in the morning and whenever the inbox count grows. **Where:** the home of the
reader's own area and of the console (`/` opens it, D248); the only list of what waits for a person (D250).
Prototype: [`prototypes/modules/inbox.html`](prototypes/modules/inbox.html).
**Reads:** `GET /v1/inbox`, the record behind each item (`/v1/handoffs/{id}`, `/v1/requests/{id}`,
`/v1/decisions/{id}`, `/v1/results/{id}`). **Acts:** handoff `acknowledge` (on open), `accept`, `decline`,
`withdraw` (sender); request `answer`, `decline`, `withdraw`; a take request `answerRequest` (`accept: true`) or
`declineRequest` with a reason (R56.4); a step approval request `answerRequest` with `approve: true` and the evidence
it names, or `approve: false` with the reason (D115); decision `decide`; `renewItemLock` for a lock that ends
(ADR 0044 decision 10); result `approve`, `reject`; inbox `take` (team assignment), `done`.
Prototype: [`prototypes/inbox.html`](prototypes/inbox.html).

One list, the ask first, and each item's detail in a side sheet beside it, so the reader answers one thing and the
rest stays in view. Page tabs: To you (the count), Done, Sent by you. Two list cards: **Waiting for you**, from every
project, in the order below; and **For your information**, notices that ask for nothing. A notice row has no
button of its own (D846): it opens the notice's sheet, which holds the fact, its time, a link to what it is about
when it has one, and **Mark done**; the server answers before the row leaves (toast **Marked done.**), and the notice moves to Done
for a day. Each row: a kind tile (violet dashed for an ask, ochre dashed for a lock that ends), the ask as a
sentence (**Ana asks to take Source review for FR fees**), who it is from with their agent and the project, and
**When**: since when someone waits, or when it is due or ends.

**The order of Waiting for you.** The console sorts nothing itself: `GET /v1/inbox` answers in this order, and its
`x-baton-sort` declares it. Today's contract sorts newest first and carries no end time on an inbox item, so this
order needs two fields on `InboxItem`, `waiting_since` and `ends_at`, and the sort `waiting_since` (earliest first,
items without it after), `ends_at` (earliest first, items without it after), `created_at` (newest first), `id`; the
Software architect owns that change. Until it lands, the inbox lists newest first and its meta line reads **From
every project, the newest on top**.

1. **Who waits on you now:** someone in line for a claim you hold (a waiter, a handoff request), the longest
   waiting first. Every minute costs them, and no due time says so.
2. **Then what ends first:** every other item by its due or expiry time, the earliest first, whatever its kind:
   an approval due at 17:00 comes before a lock that ends at 18:00, which comes before a handoff that expires at
   02:00.
3. **Then the rest**, items with no time (a team assignment with no due date, lessons to confirm), the newest first;
   the id breaks every tie.

The context line names the first item: **7 things wait for you; Ben has waited for 3 Fees by country since 10:31**.
It is the only list of what waits for a person (D250): Live shows a wait on its row and links here; the chat
board's Needs you names the first ask of this list, in this order.

```text
Inbox
7 things wait for you; Ben has waited for 3 Fees by country since 10:31
 To you (7) | Done | Sent by you
┌ Waiting for you · From every project: who waits on you now, then what ends first ──────────────────┐
│ [⧗] Ben waits for 3 Fees by country               Ben Okafor · Codex, EU fee launch   Waits since 10:31 │
│ [✓] Approve step 5, desk research    Ana Ruiz · Claude in claude.ai, EU fee launch      Due today 17:00 │
│ [⏲] Your lock on 2 Market size ends at 18:00      baton, EU fee launch                 Ends today 18:00 │
│ [✉] Handoff from Ana Ruiz: Refunds API            Ana Ruiz · Claude Code, Payments   Ends tonight 02:00 │
│ [✋] Ana asks to take Source review for FR fees   Ana Ruiz, EU fee launch           Ends tomorrow 10:12 │
│ [?] Include NL in the summary?                    Ana Ruiz, EU fee launch            Due tomorrow 12:00 │
│ [✧] Confirm 3 agent lessons for EU fee launch     Written by Ana's, Ben's and your agents  Since today │
└─────────────────────────────────────────────────────────────────────────────────────────────────────┘
┌ For your information · Nothing to answer; each stays until you mark it done ────────────────────────┐
│ [↶] Ben handed back Fee elasticity notes          “Out of scope for the Jan 15 proposal.”       Dec 19 │
│ [@] Ben mentioned you in 3 Fees by country        “@Lea Park the NL volumes are in.”         Yesterday │
└─────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

The sheets, each with its one action named by its result: **a request to take work** (the note, the work and its
needs, the requester's load **4 of 5 open, 5 after this**, **You are its accountable**, **Open until tomorrow at 10:12**;
Decline… and Accept); **someone waits for your claim** (the reason, the pill, **If you wait: Ben gets it when your claim
ends**; Not yet and Hand it over…); **approve a step** (the marks as a warning banner, the evidence as checkboxes, who
may approve; Reject… and Approve); **a decision** (the question, the options as option cards with the recommended
first; Decide); **a lock that ends** (**Nothing of yours touched it for 23 hours. Renew it to keep it yours; otherwise it
goes back to Ready at 18:00 and someone else can start it.**, **A comment, a save in Pricing share, or any change of
yours on it renews it too.**; Let it go and Renew); **a handoff** (what it carries, the current state and next steps
with their bylines, Give the claims to, the outcome line; Decline… and Accept handoff); **work given to you** (the
giver's reason, the work, your load with it; Hand it back… and Open my work).

- **List:** **Waiting for you** (handoffs, guided decisions, approvals of results and of steps, requests, take
  requests, locks that end, team assignments, lessons to confirm for those who may confirm them), in the order above; then **For your information** (mentions, breaks
  of the reader's claims, sessions an admin ended, contention notices, saves outside baton that ran into the reader's
  claims, changes not applied), newest first. Each row: kind icon and label, who, the summary, and its time. The open count on the sidebar's Inbox (on a phone, the header's inbox button) counts only **Waiting for you**.
- **After an answer** (D167), the sheet opens the next item of Waiting for you, its heading focused and announced;
  after the last one it closes, focus returns to the list, and the toast adds **Nothing else waits for you.**
- **Detail** (a sheet on phones) per kind, with its actions; the primary action is amber, the rest secondary:

| Kind | Shows | Actions and their copy |
| --- | --- | --- |
| Handoff to me (R35) | State chip, sender line, expiry, what it carries (items, claims as bars, runs), the five context sections as authored text, evidence, **Give the claims to** and the outcome line ([Where accepted claims go](#where-accepted-claims-go)) | **Accept handoff** names the session picked → toast **Accepted. Claude Code on lea-mbp holds `src/api/**` and `docs/refunds.md` now.** (parked: **Accepted. `src/api/**` and `docs/refunds.md` are parked for your next coding session in Payments, until 18:42.**) · **Decline…** → dialog with a reason (10+ characters, required) and the computed consequences: **Ana's session is live, so `src/api/**` and `docs/refunds.md` go back to it with new tokens. Ben Okafor keeps waiting for `src/api/users.py`, behind Ana. Refunds API and its run stay with Ana.** (her session not live: **…they are released, and Ben Okafor, first waiting, gets `src/api/users.py`.**); toast **Declined. The claims went back to Ana Ruiz's session.** Opening the item marks it Seen (`acknowledge`) |
| Team handoff | As above, with **To the Payments team. The first to accept takes it.** | Accept; after another member accepted: **Ben Okafor accepted it at 09:12.** (EC-32) |
| Handoff I sent | State and receiver | **Withdraw…** (reason optional): **Withdraw your handoff to Ben Okafor? The claims come back to your session if it is live.** |
| Decision waiting for me (R37.3) | The question, options A to D with the recommended one marked **Recommended**, who asks, what waits on it, due time | A radio group of the options and **Decide** → toast **Decided: B. Ben Okafor's run continues.** |
| Approval of a result (R33.6) | The result with its source chip, its checks (command, outcome, digest), who produced it | Checkboxes **Approve against these checks** (all checked by default; at least one) and **Approve** · **Reject…** with a reason. A self-approval refused (`self-approval`): **You cannot approve work done on your own behalf. Ask another maintainer.** |
| Approval of a step (R49, D115) | Opened by baton when every other exit criterion of the step is met, one per member who may approve. The step and its run (**Step 8, Review and approve, of the run EU fee benchmarks · Market and desk research, version 1**) with **Open the run at step 8**, who asks and the due time; then, in this order: every mark of what the step uses (**Uses 1 finding whose source changed: DE fees.**; none: **Every record it uses is unchanged since its check.**), the approver's own inputs (D78: **You wrote none of its inputs.** or **You wrote 1 of its inputs: NL fees.**), and the evidence it closes with, each check with its kind, author, outcome and time. The row carries the step's first mark chip; the detail is `bt-step-approval`, designed with every copy variant in [run-view.md](run-view.md#the-inboxs-step-approval-ac-276) | Checkboxes **Approve against this evidence** (all checked by default; at least one) and **Approve** → toast **Approved step 8 of EU fee benchmarks. The run is done.** (when the step leads elsewhere: **Approved step 3 of Vendor review. Step 4 starts.**) · **Reject…** → dialog **Reject step 8?** with a reason (10 to 2,000 characters, required) and the consequence from the step's outcomes: **Step 8 closes as Changes requested and the run goes back to 7. Write the report. Ana Ruiz's Claude Code agent sees your reason.**; toast **Rejected step 8. The run went back to 7. Write the report.** A self-approval refused (`self-approval`): **You wrote the report this step approves, so you cannot approve it. Ask another maintainer of EU fee launch.** |
| Request: question, review, handoff request (R37.2) | Who asks, the text, due time; for a handoff request, the claim it asks for and the reader's session that holds it | **Answer** with a text field (**Cara sees it in her inbox. The request stays open until you hand it over or decline.**) · **Decline…** with a reason (**You keep `src/ledger/export.py`. Cara sees your reason in her inbox.**) · for a handoff request: **Hand it over…**, the primary, opens the confirm below |
| Request: approve a plan version | The plan, its version and hash, who asks, the text, due time | The console does not approve plans in v1 (R16.3): a banner **The console does not approve plans yet. To approve version 5, run this in your terminal or ask your agent. It answers this request too.** and the command to copy, `baton plan approve P-ii8hmdz02jjq --version 5` · **Read version 5** (link to the plan) · **Decline…** with a reason. No free-text Answer, which would record no approval |
| Team assignment (R37.1) | The item as a board card shows it: its title as the link (**Partial refunds**), its type and project (**Feature · Payments**), its due date, and the team; never its id alone | **Take it** → **You took Partial refunds; the others see it as taken.** |
| Saved outside baton (R47.3, C30) | To the holder: **Ana Ruiz's save of fee-model.xlsx at 10:36 touched `Summary!B2:D40`, which you hold. baton recorded it and did not stop it: a watched save is an edit of the whole file.** The attribution line with the Observed chip (**Ana Ruiz · person or unattributed process on ana-mbp, watched folder**) and the content hash | **Open the claim** (the claims map with its sheet) · **Mark done**. Nothing to accept or refuse: the save happened |
| Lessons to confirm (D69) | Under Waiting for you, only for the project's contributors and maintainers: **Confirm 3 agent lessons for EU fee launch**, who wrote them and since when; it has no due time, so it sorts with the rest | The row opens Project settings, Agent lessons, where **Confirm for the team** answers it; the item leaves when none wait |
| Session ended by an admin (R17.9, AC-457, as Ben) | Under For your information, one notice per ended session: **Lea Park ended your Codex session on ben-xps: “Ben left for the day; releasing his claims”** (her reason as authored text), what it released (**Its claim on Dataset: sales.orders was released.**) and what it kept (**Its progress run is kept as orphaned; carry it into a session from its page, or ask your agent to carry it, or run `baton run carry run_01jfb0q4z6x8n2m4k6h8g0f2b1`.**; no session-start briefing offers it, D671), with **Open the run** (its **Carry into a session…**, D1122) and **Trace this session** | **Mark done** |
| Notices | The fact in a sentence, with a link | **Mark done**, and the link [quiet or primary](#which-notice-link-leads) |

#### Which notice link leads

A notice asks for nothing, so its sheet's actions are a link to what it is about and **Mark done**. The link is the
sheet's primary (amber, last, after **Mark done**, as **Accept handoff** follows **Decline…**) only when the reader's
next step is at the other end of it (D933): the notice is about a handoff the reader is party to, which still waits
on them or whose reason lives only there, or baton keeps the notice until its work is done and offers no **Mark done**,
so the link is the sheet's only action. Every other notice is a fact after the event: its link is quiet and comes
first, **Mark done** is the default button, and the sheet has no amber. The inbox page has no primary of its own, so a
sheet's one amber button is the view's only one.

| Notice | Its link | The link is | Why |
| --- | --- | --- | --- |
| Claims left your handoff (a device revoked as lost, a token revoked) | **Open the handoff** | Primary, after **Mark done** | The handoff still waits for an answer, now with fewer claims (as built, AC-391, AC-405) |
| Your handoff was declined, expired or withdrawn | **Open the handoff** | Primary, after **Mark done** | The reason and the claims' new holder are on the handoff, and handing the work to someone else starts there |
| Confirm 4 agent lessons for EU fee launch | **Open Agent lessons** | Primary, the only action | baton keeps it until the lessons are confirmed; **Confirm for the team** is there (`VC-iien6benlftg` shows it as a quiet link alone at the sheet's foot) |
| A placeholder from an import waits to be merged (admins) | **Open it in People** | Primary, the only action | baton keeps it until it is merged; **Merge…** is there |
| A mention | **Open the item** | Quiet, then **Mark done** | Reading the comment in its place is optional; nothing waits on the reader |
| A break of the reader's claim, a contention | **Open In use** | Quiet, then **Mark done** | The break or the conflict has happened; In use only shows it |
| Saved outside baton | **Open the claim** | Quiet, then **Mark done** | The save happened; nothing to accept or refuse |
| Session ended by an admin | **Trace this session** | Quiet, then **Mark done** | The session is over; carrying its run is the reader's own choice |
| A notice with no link | — | — | **Mark done** alone, the default button |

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
state (up to 20,000 characters with the other sections, R35.1). Toast: **Handed over. Cara Lind gets
`src/ledger/export.py` when she accepts.** The request moves to Done, answered by the handoff. If the claim is
already in another handoff (409 `carried-elsewhere`): **This claim is already in your handoff to Ben Okafor. Withdraw
that one first.**, with **Open it**.

| State | Copy |
| --- | --- |
| Nothing waiting | **Nothing waits for you.** Handoffs, questions, decisions and approvals addressed to you appear here. |
| Done tab empty | **Nothing marked done yet.** |
| Already answered elsewhere | **You accepted this from your terminal at 09:02.** and the item moves to Done |
| Expired | **This handoff expired at 02:00. Its claims went back to Ana Ruiz.** (state chip Expired) |
| A handoff of documents and questions (C32, as Ben in EU fee launch) | **Lea Park handed you “Europe section” with 2 claims.** The detail carries 3 Fees by country in EU fee report.docx and Question: eu-fees-de as bars (advisory on the section), the context, and **Give the claims to** with his Claude chat preselected ([Claims that are not git paths](#claims-that-are-not-git-paths-d93-d96-r3512)). Toast: **Accepted. Your Claude chat holds 3 Fees by country in EU fee report.docx and Question: eu-fees-de now.** |
| Approved elsewhere (plan) | **You approved version 5 from your terminal at 11:02.** and the request moves to Done |
| A step approval (D115, as Lea in EU fee launch on Jan 7) | **1 thing waits for you: approve step 8 of the run EU fee benchmarks, due Jan 8.** The detail as in the kind's row: **Uses 1 finding whose source changed: DE fees.** first (the `Source changed` mark: its source changed on Jan 7 at 14:02, after its fact check passed), **You wrote none of its inputs.** and then the peer review of `EU fee report.docx` by Ben Okafor (passed, Jan 7, 15:30) and the fact checks of its 3 findings (passed by Jan 6) as the evidence |
| A step approval answered elsewhere | **You approved step 8 from your Claude chat at 15:52.** and the request moves to Done; the Run view shows step 8 Done |
| Error | **baton could not load your inbox. Handoffs and requests still expire on time. Answer them from your terminal or your agent if this lasts. The inbox retries in 10 seconds.** with **Try again** |
| Action failed | The problem's copy in place, above the actions, the actions still there |
| Loading | As the board |

Keyboard and screen reader: the list is a `listbox`-free plain list of links (each opens the detail and updates
the URL, `/inbox/inb_…`); the detail region is labeled by its heading and receives focus on open. `j` and `k` move
to the next and previous item when shortcuts are on.

### My work

**The question:** what am I and my agents responsible for, in every project, and where does each stand?
**Reader:** every member, right after the Inbox (researchers, writers and analysts open it before they start a part).
**Where:** You › My work, `/my-work`. **Reads:** `listAssignments` (`GET /v1/assignments`, `holder=me`,
`role=responsible`, `open=true`), every page of it, which answers the items and the steps of the reader and their
agents in the projects the reader may see (R57.14), and the count of the open work given to the reader's teams for
the team line (D472). **Acts:** none of its own: the header has no primary action, because adding work needs a
project and Work's **Add work item** has one; every row opens its unit. Prototype:
[`prototypes/modules/my-work.html`](prototypes/modules/my-work.html), which still shows items only: this section
wins where they differ (D470).

My work is one page of rows grouped by project. A step handed over with **Give to…** lands here beside the items, so
the reader finds everything that is theirs in one place, and the count at the top is the number their team lead sees
on their row in People on this plan (R57.16).

**The structure answers the question, with no sentence about the page:**

1. **What is mine, in all:** the context line, the total first and then the split (D481): **4 open for you and
   Claude Cowork: 3 items and 1 step in 2 projects**. The total is the first number of **4 of 5** on Lea's own row
   in People on this plan, read at the same moment.
2. **Where it is:** one card per project, in the reader's project order, headed by the project and its team.
3. **What each one is:** one row per item or step, items and steps in one list (D480), the most urgent first.
4. **What is not mine yet:** one line under the last card counts the work given to the reader's teams and opens the
   Inbox, where it is taken (D472).

```text
You
My work
4 open for you and Claude Cowork: 3 items and 1 step in 2 projects
┌ EU fee launch ──────────────────────────────────────────────────────────────── Open Work in EU fee launch ┐
│ Payments team                                                                                              │
│ Work                                    State                        Who does it                    Due    │
│ [✎] 2 Market size                       (◎ In review)                (LP) Lea Park                  Jan 7  │
│     Writing                                                                                                │
│ [✎] 3 Fees by country                   (▶ In progress)              (LP🤖) Lea Park · Claude Cowork Jan 9  │
│     Writing                                                                                                │
│ [8] Review and approve                  (◌ Pending)                  (LP) Lea Park                  Jan 9  │
│     Step of EU fee benchmarks           Waits for 7 Write the report                                       │
└────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
┌ Payments ─────────────────────────────────────────────────────────────────────── Open Work in Payments ───┐
│ Payments team                                                                                              │
│ [☰] Export paging                       (▶ In progress)              (LP) Lea Park                  No date│
│     Task                                                                                                   │
└────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
(👥) 2 items given to the Payments team wait for one of you to take them.  Open the Inbox
```

**The rows.** Every row has two lines and the same four columns, one template for the head and every row of every
card, so an item and a step line up and a reader compares them at a glance: Work (`minmax(14rem, 1.6fr)`), State
(`minmax(11rem, 0.8fr)`), Who does it (`minmax(12rem, 1.2fr)`) and Due (`10.5rem`, room for the calendar icon, its
gap and **Overdue, due Dec 20**; 9rem cut it by 11 px). Who does it takes the width Work does not need, so
**Ana Ruiz · Claude in claude.ai** shows whole at 1440 px. The
second line is a caption (12 px, `--muted`), `--space-1` under the first; cells align to the row's top, so the
caption and the waits-for line share a baseline. A row is at least 56 px tall.

| | An item row | A step row |
| --- | --- | --- |
| **Tile** | The item type's icon in the kind tile | The step's number in the same tile, **8**, in the label style with tabular figures, as Who does what draws a step |
| **Title** (the row's one link) | The item's title: **3 Fees by country** | The step's number and name, read as one: **8 Review and approve** (the tile is hidden from assistive technology, and the link carries the number in a visually hidden span, as Who does what does) |
| **Caption** | The item type's name: **Writing** | **Step of EU fee benchmarks**, its item's title; a run with no item: **Step of the run Check the v13 extract of sales.orders**, the run's goal (R57.15, AC-421) |
| **State** | The item's chip: Ready, In progress, Blocked, In review | The step's chip: Pending, Running, Blocked, Unverified (the `steps` group of the state tokens) |
| **Under the state** | Nothing | A pending step whose entry criteria name a step not yet closed names the first one: **Waits for 7 Write the report** (R57.15, R49.3). A pending step with every entry criterion met: **Ready to start** (D482). Any other step: nothing |
| **Who does it** | The mark, then the person first: **Lea Park**, or **Lea Park · Claude Cowork** with the agent badge on the mark (R46.5, AC-416) | The same |
| **Due** | The item's due date, **Jan 9**; past it, **Overdue, due Dec 20** in warning ink with the calendar icon, as on a board card; none: **No date** in `--muted` | Its item's due date, because a step has none of its own (D473), with the same overdue rule; a run with no item: **No date** |
| **Opens** | The item's page, `/items/:id` | The Run view at that step, `/runs/:run?step=8`, which works for a run with or without an item (R16.13, [run-view.md](run-view.md)) |

- **The order in a card** (R57.15): by due date, earliest first, undated last; at one due date, items before steps;
  the steps of one run by number; then the id. Step 8 of EU fee benchmarks sits right under 3 Fees by country,
  because both are due Jan 9. Cards follow the reader's project order, the order of the place switcher.
- **What is listed, and what is not** (R57.14): every open item (Ready, In progress, Blocked, In review) and every
  open step (Pending, Running, Blocked, Unverified) whose responsible is the reader or one of their agents, however
  it reached them. An approval step whose responsible is the reader, such as **8 Review and approve**, is one row,
  and its approval request stays in the Inbox (AC-415). Not listed: work given to a team (the team line counts it),
  a step approval request about someone else's step, work on which the reader is only accountable, consulted or
  informed, Done, Skipped, Canceled and the backlog. A project where the reader only views has no card (AC-420).
- **A card's header:** the project's name (`h2`, 16 px) and its team on the line under it; at its end the quiet
  link **Open Work in EU fee launch**, which names the project so the reader knows the link leaves My work.
- **Not in a project** (D638): the steps of runs that belong to no project go in one last card, after every project's
  card and before the team line. Its header has the same two lines as a project's, so the cards line up: the title
  **Not in a project** (`h2`, 16 px) and, in the team's place, **Runs that belong to no project** (caption,
  `--muted`). It has no link at its end, because there is no Work to open, and no team. Its column head and rows are
  the ones above: each row is a step, with the caption **Step of the run Check the v13 extract of sales.orders** (the
  run's goal), its chip, **Waits for…** or **Ready to start** under it, who does it, and **No date**, because a run
  with no project has no item to take a due date from; it opens the Run view at that step. Rows follow the card order
  rule: the steps of one run by number, then the runs by goal. The context line names the place last: **5 open for
  you and Claude Cowork: 3 items and 2 steps in 2 projects and outside any project**; with only such steps, **1 open
  step for you outside any project**. On a phone the header stacks the title and its caption, with no link line.

**The context line** counts what the list shows, items and steps apart, and never the team line's work or an
approval request (R57.16). It names the agent when exactly one of the reader's agents holds a listed row, and counts
them when two or more do.

| What the list shows | The context line |
| --- | --- |
| Items and steps, more than one project, one agent holds a row | **4 open for you and Claude Cowork: 3 items and 1 step in 2 projects** |
| Items and steps, one project, two agents hold rows | **3 open for you and your 2 agents: 2 items and 1 step in EU fee launch** |
| Items only, no agent holds a row | **2 open items for you in EU fee launch** |
| Steps only | **1 open step for you and Claude Cowork in Payments** |
| Nothing | **Nothing is on you or your agents** |

**The team line** (D472, AC-417) sits on the page under the last card, aligned with the cards' left edge: the
`users` icon, one sentence in body ink, and the link **Open the Inbox** (`/inbox`), where the reader takes the work.
It is not a card, a banner or a group, and it never adds rows: work given to a team is the team's until one of its
members takes it (R54.1). It counts the open items and steps given to every team the reader is in.

| Team work that waits | The team line |
| --- | --- |
| 1 unit, one team | **1 step given to the Research team waits for one of you to take it.** Open the Inbox |
| Several units, one team | **2 items given to the Payments team wait for one of you to take them.** Open the Inbox |
| Items and steps, two or more teams | **2 items and 1 step given to your 2 teams wait for one of you to take them.** Open the Inbox |
| None | No line |

**Live** (R57.17): the page follows `item.`, `step.` and `assignment.` events and reads again, so a step given to the
reader appears in its place within 1 second and the context line grows by one; a step given away, taken back,
handed back, skipped or closed leaves within 1 second and the count drops. A row that arrives shows the
`--selected` background for 2 seconds (no movement; with reduced motion it simply appears). One polite status
summarizes the change, at most once every 10 seconds: **My work changed: 1 step added.**, **1 step left your
work.** When the focused row leaves, focus moves to the next row of its card, or to the card's heading when it was the
last, or to the `h1` when the card goes.

**Phone** (390 px, below 760 px): no cell is hidden, because the due date and the agent are part of what a row says.

```text
You
My work
4 open for you and Claude Cowork:
3 items and 1 step in 2 projects
┌────────────────────────────────────┐
│ EU fee launch                      │
│ Payments team                      │
│ Open Work in EU fee launch         │
├────────────────────────────────────┤
│ [✎] 2 Market size     (◎ In review)│
│     Writing                        │
│     Due Jan 7                      │
├────────────────────────────────────┤
│ [✎] 3 Fees by co… (▶ In progress)  │
│     Writing                        │
│     Due Jan 9                      │
│     (LP🤖) Lea Park · Claude Cowork │
├────────────────────────────────────┤
│ [8] Review and approve (◌ Pending) │
│     Step of EU fee benchmarks      │
│     Waits for 7 Write the report   │
│     Due Jan 9                      │
└────────────────────────────────────┘
┌────────────────────────────────────┐
│ Payments …                         │
└────────────────────────────────────┘
(👥) 2 items given to the Payments
team wait for one of you to take
them.  Open the Inbox
```

- **The card's header stacks:** the project's name, its team, then **Open Work in EU fee launch** as a quiet link
  under them, aligned with the name's left edge, so the name is never squeezed beside it.
- **A row** is one grid of the tile and three to four lines: the title with the state chip at its end; the caption;
  **Waits for…** or **Ready to start** when the step has one; the due line, **Due Jan 9** (**Overdue, due Dec 20**,
  **No date**); and, only when an agent of the reader holds the row, the mark and **Lea Park · Claude Cowork** on a
  line of its own. A row is at least 56 px tall, and the link's hit area covers it (44 px touch targets).
- The chip keeps its icon and label; a long title is cut to one line and shown whole on focus and hover, and so is
  a long **Waits for…** line.

| State | Copy |
| --- | --- |
| Full | As above |
| A step given to the reader, waiting (AC-414) | The row **8 Review and approve**, caption **Step of EU fee benchmarks**, chip Pending, **Waits for 7 Write the report**, **Jan 9**; counted in the context line |
| A step an agent holds (AC-416, as Ben) | **6 Fact check**, caption **Step of EU fee benchmarks**, chip Running, who **Ben Okafor · Claude Cowork**, **Jan 9**; counted in his context line, which names **your 2 agents** because Codex holds EU fee volumes |
| A step of a run with no item (AC-421, as Ana) | **2 Compare row counts with v12**, caption **Step of the run Check the v13 extract of sales.orders**, its chip, **No date**, last in its card |
| A step of a run in no project (D638) | The last card **Not in a project** with **Runs that belong to no project** under its title, no link; the step's row as a run with no item has it, **No date**; the context line ends **… in 2 projects and outside any project** |
| Nothing on the reader | Context **Nothing is on you or your agents**; the empty state under it, on the page: title **How work gets here**, **An item or a step is yours when someone gives it to you or your agent, or when you take it. It stays here, from every project, until it closes.**, and the button **Find work in EU fee launch** (the reader's last project's Work; no button when they are in no project). The team line under it when team work waits |
| Loading | Context **Loading your work…** (the polite status); one card in the skeleton tone at its real size: the header, the column head and three two-line rows (two items and a step), with no text, no headings and no pointer cursor, `aria-busy` and inert; no team line yet. After 10 seconds: **Still loading. baton answers slowly right now.** |
| Error | Context **Your work could not load**; a danger banner in place of the cards: **baton could not load your work** **Nothing changed, and your agents keep working. Your Inbox still shows what waits for you. The page tries again in 10 seconds.** [Try again] |
| Reconnecting | The shared rule: context **Showing what baton knew at 10:41:52** with the warning banner; rows stay where they are |
| A past moment | Not offered: My work shows now; the time control is not in the header |

Keyboard and screen reader: each card is a `section` named by its `h2`; its rows are a list, each with one link,
the focus ring drawn on the row (`.row-item:has(.row-link:focus-visible)`). A row reads its link (**8 Review and
approve**), then its caption, chip, the waits-for line, who and the due date, in that order; the tile and the
column head are hidden from assistive technology, because the caption says the kind in words and the link
carries the step's number. `g m` opens My work.

#### For the builders

- **Component:** `MyWorkPage` (`console/projects/console/src/app/pages/my-work/`). It reads `listAssignments` in
  place of `GET /v1/items` (OQ-136), and the model groups `WorkUnit` rows instead of `WorkItem` rows; the context
  line counts items and steps apart. Reuse `bt-state-chip` (the `items` and `steps` groups), the `kind-tile`, the
  step number style of Who does what (`.n`, label style, tabular figures), the agent mark, and the row list
  (`row-head`, `row-list lined`, `row-item`).
- **What a step row needs from the read** (OQ-137, the Software architect's contract change): its item's id, title
  and due date (null for a run with no item); the run's goal for a run with no item; and the first unmet entry
  criterion when it names a step (its number and name), with a way to tell "none unmet" for **Ready to start**. An
  item row needs its type's name and icon key. The team line needs the count of open items and steps given to the
  reader's teams, items and steps apart (OQ-139). Until those fields land, the step row shows its step number, name,
  state, who and **No date**, and the caption and the waits-for line stay empty, never a placeholder.
- **The order** (OQ-138): if the read does not already order rows as above, the console orders within each project
  card (due date, undated last; items before steps at one date; steps of one run by number; id), and cards by the
  reader's project order (`projectOrder`).
- **Live:** follow `item.`, `step.` and `assignment.` events (today the page listens to `item.` and `assignment.`
  only), debounced, and read again. Track rows by `unit` so a new read keeps the existing row nodes, and with them
  the focus; put no `aria-live` on the list, and set the one visually hidden `role="status"` element's text once per
  change, an element that is already on the page (Modern Web Guidance: dynamic lists and skeletons). The loading
  skeleton keeps each chip's own shape and fills it with the skeleton tone.
- **The fixture** is the e2e world (`console/e2e/fixtures/`), as Lea Park at 10:42:05 on Monday, December 21, 2026:

  | Reader | Card | Row | State | Under the state | Who does it | Due |
  | --- | --- | --- | --- | --- | --- | --- |
  | Lea | EU fee launch | 2 Market size, Writing | In review | — | Lea Park | Jan 7 |
  | Lea | EU fee launch | 3 Fees by country, Writing | In progress | — | Lea Park · Claude Cowork | Jan 9 |
  | Lea | EU fee launch | 8 Review and approve, Step of EU fee benchmarks | Pending | Waits for 7 Write the report | Lea Park | Jan 9 |
  | Lea | Payments | Export paging, Task | In progress | — | Lea Park | No date |
  | Ben | EU fee launch | 6 Fact check, Step of EU fee benchmarks | Running | — | Ben Okafor · Claude Cowork | Jan 9 |
  | Ana | EU fee launch | 2 Compare row counts with v12, Step of the run Check the v13 extract of sales.orders (a run Ben owns, with no item and no plan; the fixture adds it) | Running | — | Ana Ruiz | No date |

  Lea's context line reads **4 open for you and Claude Cowork: 3 items and 1 step in 2 projects**, and her row in
  EU fee launch plan's People on this plan reads **4 of 5**. Her team line reads **2 items given to the Payments
  team wait for one of you to take them.** (4 Recommendation in EU fee launch and Webhook delivery queue in
  Payments). Step 7 Write the report has nobody on it, so it is in no one's My work, and the Payments team's items
  are in no one's list until someone takes them.
- **Tests that prove it:** with the fixture, the context line's total equals the first number of Lea's
  People-on-this-plan row (AC-414); Give to… step 7 to Lea adds a row and the count becomes 5, and giving it back
  removes it (AC-418); Ben's step 6 names **Ben Okafor · Claude Cowork** (AC-416); taking 4 Recommendation from the
  Inbox moves it into the list, counts it and lowers the team line to 1 (AC-417); at 390 px every row shows its due
  line. Capture the result with `dev visual` at 1440 and 390 px, light and dark, against this section's audit
  (`VA-iiban1z5mjr3`), and verify its findings on the same recipe.

### Project settings: Claim rules

**Where:** `/projects/:org/:project/settings/claim-rules`, a page of Project settings; the title stays **Project
settings** and the page tab reads **Claim rules** (it was Policy).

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
  (**Reset to the default**).
- A field the reader changed shows an **Unsaved: was Advise** chip (warning ink, `warning` icon, dashed border), and
  while there are changes a status banner under the version line says **1 unsaved change. Enforcement: advise to
  enforce. Nothing changes for Payments until you save it with a reason.** with the primary **Review 1 change**. The
  form ends with the same summary, **Discard changes** and **Review 1 change**. Nothing sticks to the bottom of the
  viewport, so no field in focus is ever under a bar (WCAG 2.4.11).
- Patterns use the claim pattern rules; an invalid pattern says so on blur: **Use literal names, `*` inside a name or
  `**` across folders. `?`, `[ ]`, `{ }` and `\` are not allowed.**
- **Approvals** (R8.1, R33.6, OQ-11): who may approve results (`approvals`), whether agents may approve for a person
  who may (`agent_approvals_for`, off by default), and the one-member rule as a sentence that says whether it applies
  (`single_member_self_approval`, R33.8). **Path case** (R39.3): `path_case`, insensitive by default, with the
  consequence of choosing sensitive (**Sessions on case-insensitive file systems may then miss a conflict.**).
- **Review changes** opens a dialog that starts with the computed reach, **This affects 4 people and 6 live sessions in
  Payments.**, then lists each change (**Enforcement: advise → enforce**), what it changes for people
  (**Agents in Payments will be stopped, not warned, when they edit a path someone else holds.**), when it applies
  (**New claims at once; existing claims at their next renewal.**, R8.4), the sessions it does not change (**Cara
  Lind's cloud session has no runner identity, so it still only warns. Chat sessions edit no files.**), and the
  reason field (10+ characters). Then
  **Save policy** → toast **Policy saved as version 7.**
- A non-maintainer sees the same page read-only, with **Only maintainers of Payments and organization admins can
  change its policy.** at the top and no fields.
- Version history: a sheet listing versions with author, date and reason, and **Show version 5** read-only.

| State | Copy |
| --- | --- |
| Changed by someone else (412 `stale-version`) | **Lea Park saved version 7 while you were editing. Review her changes, then apply yours again.** with a list of her changes and **Load version 7 and keep my edits** |
| Out of range | Inline: **Lease time is 2 to 60 minutes.** |
| Leaving with unsaved changes | **Leave without saving? Your 2 changes to the policy are lost.** |
| Loading, error, permission denied | As the board |

### Organization: People, and Remove a member

**Where:** `/org/people`, the Organization's home, in the organization's place block (D246). The page is titled
**People** (it was Members) with the trail **Acme organization**. Prototype:
[`prototypes/modules/org.html`](prototypes/modules/org.html).

**The question:** who is in the organization, and how do I offboard someone without losing their work?
**Reader:** Omar, the admin (others see their team's members only, read-only).
**Reads:** `GET /v1/members`, `GET /v1/teams`, `GET /v1/devices?member=…`, `GET /v1/sessions?member=…&state=live`,
`GET /v1/claims?member=…`. **Acts:** `POST /v1/members/{id}/deactivate` (`successor`, `reason`).

The list is a table: the person (the name, **(you)** for the reader, and the email as a caption line under the name,
selectable text, since the page's `baton invite revoke <email>` needs it; an away person's tag reads **Away until
Jan 6** in warning ink with the plane icon, as on a team page; neither lives only in a tip, D1113), organization role,
teams with their team role, **Devices and agents**, **Working now**, state (Active, Deactivated, Erased as **Former member 7**, Placeholder from an import). No **last active**
column (principle 6).

- **Devices and agents** counts a person's agents beside their devices (R46.9, AC-435): **2 devices, 2 agents** for Lea
  (lea-mbp and lea-studio; Claude Code on lea-mbp and Claude Cowork in her chats; lea-studio has run no agent and adds
  none), **1 device, 2 agents** for Ben (ben-xps; Codex, and Claude Cowork in his chats), **2 devices, 3 agents** for
  Ana (Claude Code and Codex on ana-mbp, Claude in claude.ai), and **No device, no agent** for Tom. A chat connector
  is not a device: its agent counts, the connector does not. A connector signed in that no call has reached yet
  counts no agent (EC-151). Its tooltip and accessible name list the agents by their own labels, **Claude Code on
  lea-mbp, Claude Cowork**, the names My agents uses.
- **Working now** counts the agents with a live session, active or idle: **2 agents** for Lea, **none** for Tom.
  Sessions are never counted here; the person's sessions are in Live. A row's menu: **Remove from Acme…** and, for import placeholders, **Merge into a member…**. The answer
counts the active members the table lists: **Acme has 6 members in 2 teams. 1 placeholder from the devkit import
waits to be merged.** A placeholder row shows the name the import found (`ana@old-mac`), **from the devkit import, Dec
21** and its record count.

Remove a member dialog (UC-22, AC-64):

```text
Remove Ana Ruiz from Acme?
  Her open work goes to the person you choose, as one handoff that is accepted at once.
  Successor  [ Lea Park (lead of Payments) ▾ ]
  • 2 live sessions end now, and Ana Ruiz's 2 devices and 4 tokens stop working within 5 seconds.
  • Ana Ruiz's 2 claims move to Lea Park's Claude Code session on lea-mbp with new tokens, and so does the lock
    on Refunds API. Ana Ruiz's pending handoff to Lea Park is accepted with them.
  • 3 open items assigned to Ana are assigned to Lea Park.
  • Her waiting requests and team assignments are removed.
  • Her records stay, under her name. Erasing her personal data is a separate data request.
  Reason (kept in the organization journal)  [ Left Acme on Dec 21                            ]
                                                             [Keep Ana Ruiz]  [Remove Ana Ruiz]
```

| State | Copy |
| --- | --- |
| Done | Toast: **Ana Ruiz removed. Lea Park holds Ana Ruiz's 2 claims and the lock on Refunds API.** |
| Which session gets the claims | Computed by R35.12's rule for an accept that names no session: the successor's latest active coding session in the project, named in the line (**Ana Ruiz's 2 claims move to Lea Park's Claude Code session on lea-mbp with new tokens.**); claims that are not git paths may go to her latest Claude chat when no coding session is live (D93) |
| Successor with no coding session live | **Ana Ruiz's 2 claims are parked for Lea Park's next coding session in Payments, until 18:42.** Others see them as parked for Lea; the toast: **Ana Ruiz removed. Ana Ruiz's 2 claims are parked for Lea Park's next coding session, until 18:42.** |
| Sign-in older than 15 minutes | The [fresh sign-in](#fresh-sign-in-before-actions-that-affect-other-people) panel, with the successor and the reason kept |
| Successor not allowed | **Lea Park cannot take Payments work: she is not a contributor there. Choose someone else.** |
| Removing yourself | The menu item is absent; text: **Another admin removes you.** |
| Not an admin | The table shows the reader's team, read-only: **The Payments team has 4 members.** |

Merge into a member (R16.12, R32.3; admins only):

```text
Merge ana@old-mac into a member?
  ana@old-mac is a placeholder the devkit import made for a name it could not match to a member.
  Member  [ Ana Ruiz ▾ ]
  • 1,204 imported records, 312 items and 2,400 lessons are attributed to Ana Ruiz from now on.
  • 2,400 lessons still wait for confirmation in Lessons to confirm; merging confirms none of them.
  • ana@old-mac leaves this list. The journal keeps the import as it was and adds the merge, with you and your reason.
  • This cannot be undone.
  Reason (kept in the organization journal)  [                                                ]  10 to 2,000 characters
                                                         [Keep the placeholder]  [Merge into Ana Ruiz]
```

The lessons line counts the placeholder's lessons nobody has confirmed yet, the ones Lessons to confirm lists, and is left out when none waits.

- The counts come from the merge preview (`GET` before `mergeMember`) and change with the member picked; the
  button names the member. **Merge into …** is the danger style, enabled at 10 characters of reason, and needs the
  [fresh sign-in](#fresh-sign-in-before-actions-that-affect-other-people).
- Toast: **Merged. Ana Ruiz is now named on 1,204 imported records, 312 items and 2,400 lessons.** The row leaves the
  list and the answer's placeholder count drops.
- A member who already has records in the same import: **Ana Ruiz already has 40 records from this import. They are
  kept; the placeholder's records join them.**

### Organization: Teams and a team

**Where:** `/org/teams` and `/org/teams/:team`, a page of the Organization.

**The questions:** Teams: which teams does Acme have, who leads each, and what do they own? A team: who is in it, with
which agents, what can each do, and how much room do they have?
**Reads:** `GET /v1/teams`, `reportTeam` (`TeamView` rows in name order: role, capabilities, agents with their live
sessions, availability, `Load`), `listAwayPeriods`. **Acts:** `addTeamMember` and `removeTeamMember` (a lead, from the
console, with a sign-in under 15 minutes old, D143; removal with a reason and `work_to` after
`previewTeamMemberRemoval`, D146), `setMemberWork` (capacity and capabilities), `addAwayPeriod`, `removeAwayPeriod`
(ADR 0045). Prototypes: [`teams.html`](prototypes/teams.html), [`team.html`](prototypes/team.html).

**Teams** is one row list: Team (its square mark), Led by, People, Projects, Working now (**3 people and 7 agents**
for Payments: the people with an agent working now, and those agents, in the team's own projects; **No one** when
none). An admin's primary action is **New team** (name, its first lead, **A team always has at least one lead**).

**A team** has the header **Payments team**, the line **Led by Lea Park; 4 people and 7 agents in its 3 projects**
and, for a lead, **Add a member**. The line counts the team's members, and only their agents that ran a session in, or
are responsible for open work in, the team's projects (R46.9, D530): Lea 2, Ana 3, Ben 2, Tom 0. An agent that worked
only in other teams' projects is neither listed nor counted, so **in its 3 projects** is part of the count, never
dropped. With no agent in its projects: **Led by Cara Lind; 2 people and no agents in its projects**. **People** is one
row list in name order: Person, Role (Lead, Member), Agents (their marks and their own labels, in the team's projects:
**Claude Cowork** and **Claude Code on lea-mbp** for Lea; **Claude in claude.ai**, **Claude Code on ana-mbp** and
**Codex on ana-mbp** for Ana; **Claude Cowork** and **Codex on ben-xps** for Ben; **No agent in these projects** for
Tom), Can do, Open (**4 of 5**), Availability (**Here**, **Away Jan 2 to Jan 3**, **Away until Jan 6** in warning ink
with the plane icon); its meta line reads **Who works in the team's 3 projects**. The **Agents** and **Open** heads are
[terms](#terms-and-value-tips) (D588): their hints read **Agents that worked in, or have open work in, the team's
projects** and **Open items and steps of each person and their agents, of what they take on at once**, and a screen
reader hears the same words with the list. Below 760 px, where the head row is hidden, each row's **Agents** and
**Open** labels are the terms, so a phone reaches the same hints. No column
sorts by load. On the Ledger team page Cara's row reads **No agent in these projects**: her Claude Code on the web ran
only in EU fee launch and Payments, which the Payments team owns. **Projects** lists what the team owns with its status and
open items; for its leads and admins, its footer has **New project** ([New project](#new-project)).

- **A person's sheet:** Working on now (what is in progress, the claims held), Their agents in the team's projects (each with
  the agent mark, its own label and where it runs, what it can do, its own load **1 of 3 open**, and its live session **Live in claude.ai since 09:58**),
  Room (**5 at once, with her agents; 4 open now** and, for a lead, Change… to set the capacity, **She is told when you
  change it**), and Away (dates only; the note only to the person and their leads, R59.7). For a lead: **Remove from the
  team…**.
- **Your own sheet:** what you take on at once, what you can do (**The same words agents use; distributions by
  capability read them**), each agent's capacity (**Never more than you have room for: it counts in your 5**, H4), and
  your away dates with an optional note (**Seen only by you and your leads**) and **Add these dates**.
- **Add a member:** person, role in the team as option cards (Member: a contributor in the team's projects; Lead: a
  maintainer in them, and manages the team). With a sign-in older than 15 minutes it shows the fresh sign-in panel
  in the dialog and keeps the choices.
- **Remove a member** (D146): **Remove Ana Ruiz from the Payments team?**, **She loses her role in EU fee launch and
  Payments. Her open work there moves, as one handoff, to who you choose.**, the list of that work (items with their
  locks and runs, claims, take requests that are withdrawn), Who takes her work (each with their load), the reason,
  the fresh sign-in, **Keep Ana in the team** and the danger button **Remove Ana Ruiz**. The last lead cannot be removed:
  **Payments needs at least one lead.**

### New project

**The question:** what is this new body of work called, who owns it, and who may see it?
**Who:** a team's leads, for that team, and organization admins, for any team (R58.1; D186); never a token an agent
holds (403 `person-required`). **Where:** the footer of a team's **Projects** card (**New project**, secondary: the
team page's primary is **Add a member**), the project switcher's last line for the same people, and the empty board
of a new organization. **Acts:** `createProject` with `key`, `name`, `team`, `visibility`, `time_zone`,
`default_item_type` and `open_to_take_default`; never `remote_url` or `default_branch`, because a repository is one
kind of source and sources are added next. Prototype: **New project** on [`prototypes/team.html`](prototypes/team.html).

```text
┌ New project for the Payments team ────────────────────────────────────┐
│ Name   [Fee pricing study 2026                                     ]  │
│ Key    [acme/fee-pricing-study-2026                                ]  │
│   In its links and commands, such as baton board --project            │
│   acme/fee-pricing-study-2026. It cannot change later.                │
│ Who sees it                                                           │
│  (●) Everyone in Acme        Anyone in the organization reads it; the │
│                              Payments team works in it                │
│  ( ) Only the Payments team  Nobody else sees its board, its work or  │
│                              its claims                               │
│ Time zone [Europe/Madrid (Acme's) ▾]   New work items are [Task ▾]        │
│ [ ] New plans start open to take: anyone here takes their unassigned  │
│     work at once                                                      │
│ You and the other leads of the Payments team are its maintainers, and │
│ its members are contributors. Add its sources next: a document        │
│ library, a dataset, a folder or a repository.                         │
│                                                    [Cancel] [Create project] │
└───────────────────────────────────────────────────────────────────────┘
```

- **The title** names the team: **New project for the Payments team**. A lead of several teams, and an admin, get a
  **Team** `select` first and the title **New project**.
- **Name**, required, 1 to 200 characters. **Key**, required: the organization's key, a slash and the name in
  lowercase with dashes, kept in step with the name until the person edits it (`acme/fee-pricing-study-2026`);
  lowercase letters, digits, dots, dashes and underscores, up to 6 parts after the organization.
- **Who sees it**, option cards, **Everyone in Acme** first and the default (the data model's default, `organization`).
- **Time zone** opens on the organization's, named **Europe/Madrid (Acme's)**; **New work items are** opens on **Task**, which fits any work, and sets
  the kind **Add work item** opens on; **New plans start open to take** is off.
- **Create project**, the amber primary, is disabled until the name and a valid key are there.

| State | Copy |
| --- | --- |
| Created | The console opens the new project's Overview in its new-project state (no note, no source), with the toast **Created Fee pricing study 2026. Add its sources next, on its Sources page.** The project switcher lists it |
| Key not valid, on leaving the field | **Use lowercase letters, digits, dots, dashes and underscores, as acme/fee-pricing.** |
| Key taken (409) | Under the key: **acme/fee-pricing-study-2026 is taken by another project. Pick another key.**, focus on it |
| Not allowed (403) | **Only a team's leads and Acme's admins create projects. Ask Lea Park, who leads the Payments team.** The button is not shown to anyone else, so this appears only when rights change while the dialog is open |
| baton does not answer | **baton did not answer, so no project was created. Try again.** The form keeps what was typed |

### My agents, and the organization's Agents and devices

**Where (D245):** the reader's own are **My agents** (`/my-agents`) in their own area; everyone's are the
Organization's **Agents and devices** (`/org/devices`), for admins to revoke. baton serves any shared work, and most
members connect Claude in their chats, so a terminal command is never the first thing a research or finance lead
reads (D262). **My agents** offers two equal choices side by side in its page actions, for everyone, in this order:
**Connect in your chats** (`message-square`) and **Connect on a computer** (`laptop`), both secondary, neither amber,
their labels shown at every width. Each opens the **Connect an agent** sheet on its own steps:

- The sheet's title **Connect an agent**, **It acts for you, under your name, in the projects you can work in**; then
  **Where does the agent work?** as two option cards side by side, **In your chats** (**Claude in claude.ai, Claude
  Desktop or Cowork. Nothing to install.**) first and **On a computer** (**Claude Code, Codex or another agent in a
  terminal.**) second, the one the reader chose selected, so switching is one click.
- **Connect Claude in your chats:** 1. **In Claude, open Customize, then Connectors, then Add custom connector.**
  2. **Name it baton and paste this address:** `https://baton.acme.example/mcp` with **Copy** (one line, scrolling
  rather than breaking on a phone). 3. **Select Connect and sign in with your Acme account.** 4. **In a chat, ask
  "what is on the baton board?" Claude shows on this page within a minute.** The panels below (what Claude receives,
  the token) follow under these steps.
- **Connect an agent on a computer:** 1. **On that computer, run this in a terminal:** `baton login` with **Copy**.
  2. **Open the link it prints, check that the code matches, and approve the computer.** (the [Approve a
  device](#approve-a-device) page) 3. **Start your agent there. It shows on this page and in Live within a minute.**
- The sheet's foot: **Done**.

Its context line counts the agents it lists, chats first, and how many are working now (R46.9, AC-433): **2 agents
act for you: 1 in your chats and 1 on your computer; 2 are working now**. An agent is one host for the reader on one
device or connector, so parallel sessions are one agent, the same host on two computers is two, and a device or
connector on which no agent has run counts none. **computer** is plural when the agents run on more than one
computer: after Lea starts Claude Code on lea-studio, **3 agents act for you: 1 in your chats and 2 on your computers;
3 are working now** (AC-436). A part with no agent is left out (**1 agent acts for you: 1 on your computer; 1 is
working now**), and with no agent working, **none is working now**.

The list groups the agents under where they run, chats first, then each computer by name; every row is on one column
template, **Agent** (its mark with the reader's initials and its own label), **Can do** and **Now** (**Working now**
while it has a live session, active or idle; else **Last worked Dec 18**). The group heading reads **In your chats**
for a connector and the computer's name and kind otherwise (**lea-mbp · MacBook, macOS 15**), never **Claude
connector**; a phone keeps the heading above its rows. A computer on which no agent has run keeps its group, so the
reader can rename or revoke it, with one muted row in place of agents: **No agent has run here. Your own baton
commands ran here last on Dec 18.** It adds nothing to the count. A renamed agent keeps its row and its count under
its new label (**Ledger Claude** on lea-mbp, AC-436). With none, the context line
reads **No agent acts for you yet** and the empty state under it is the state table's **No agent yet**: **Work with
your team from Claude**, chats first and the computer line last in `--muted`, so a member who is not a developer
sees the path that needs no install (the context line is never repeated as the title). Prototype:
[`prototypes/modules/agents.html`](prototypes/modules/agents.html) (`?open=sheet-connect&path=computer` opens the
computer steps). The sections below keep their content; **Yours** is My agents and **Everyone's** is Agents and
devices, and **Connect Claude** is the chats path of Connect an agent.

**The question:** which machines and chat apps act for me, and how do I cut one off?
**Reader:** every member (their own); admins (everyone's).
**Reads:** `GET /v1/agents` (`listAgents`, the reader's agents, each with its device or connector once `Agent`
carries it, OQ-145), `GET /v1/devices`, `GET /v1/tokens`, `GET /v1/organization` (surface switches, read-only here, and whom to ask: [Surfaces](#surfaces-and-whom-a-refused-agents-member-is-told-to-ask)),
`GET /v1/meta` (the MCP URL). The count comes from the agents, never from the devices. **Acts:** `POST /v1/devices/{id}/revoke` (`lost`, `reason`), `POST /v1/tokens/{id}/revoke`
(`compromised`, `usable_from`, `reason`), `PATCH /v1/devices/{id}` (rename), `createConnectorToken` (D45, ADR 0024,
R16.7).

```text
My agents                                          [💬 Connect in your chats]  [💻 Connect on a computer]
2 agents act for you: 1 in your chats and 1 on your computer; 2 are working now
  Agent                       Can do                          Now
In your chats
  (LP🤖) Claude Cowork        Writing, research, review       Working now                         [Manage]
lea-mbp · MacBook, macOS 15
  (LP🤖) Claude Code          Code, writing, review           Working now                         [Manage]
lea-studio · Mac Studio, macOS 15
  No agent has run here. Your own baton commands ran here last on Dec 18.                         [Manage]

┌ Connect Claude (side sheet) ─────────────────────────────────────┐
│ See the board and claim work from your chats and Cowork          │
│ In Claude                                                        │
│ 1. Open Customize, then Connectors, then Add custom connector.   │
│ 2. Name it baton and paste this address:                         │
│    https://baton.acme.example/mcp                       [Copy]   │
│ 3. Select Connect and sign in with your Acme account.            │
│ 4. In a chat, ask “what is on the baton board?”                  │
│ It works in claude.ai, the desktop app, Cowork and on your phone.│
│ On Claude's Free plan you can add one custom connector.          │
│ ⓘ What Claude receives                                           │
│   What baton shows it: names, the parts people claim, reasons,   │
│   handoff notes, plans and comments, under your Claude account's │
│   terms. Never the contents of your documents.                   │
│ If signing in through Claude fails                               │
│   Connect with a baton token instead. It lasts 30 days; you      │
│   paste it into Claude once.                [Use a token instead]│
└──────────────────────────────────────────────────────────────────┘
```

For a reader with no connector, **Connect in your chats** and **Connect on a computer** are two equal secondary
actions (D936), and Connect in your chats opens the steps in the side sheet. The sketch follows [`prototypes/devices.html`](prototypes/devices.html) (states `connect`, `none`, `token-form`).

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
  `journal:export` are never offered. **Make token** is the primary.
- **Shown once:** the panel is replaced by the token in a box with the warning cue (`--warning-bg`, the
  `triangle-alert` icon; never amber, which stays for holders), **Copy it now. baton shows it
  once.**, the token in monospace with **Copy** (which copies `Bearer`, a space and the token, ready for the header value), and
  where to paste it: **In claude.ai or Claude Desktop, open Customize, then Connectors, then Add custom connector. Name
  it baton and paste `https://baton.acme.example/mcp`. Add a request header: name `Authorization`, value `Bearer`
  and the token, as you copied it. Save, then ask Claude in a chat 'what is on the baton board?'** Then **The token
  ends on Jan 20 at 10:42, in 30 days. baton reminds you here and in your inbox 7 days before. If you lose it, revoke
  the connector and make a new token.** and **I copied it**. Leaving the page clears the token from the screen; it is
  never shown again.
- **The connector's row** shows how it signed in: **signed in through Claude** or **token · ends Jan 20 (in 30 days)**.
  From 7 days before the end the row carries the warning chip **Token ends in 6 days** (warning ink, dashed) and a
  banner **Your connector token ends on Jan 19, in 6 days. Make a new one and paste it into Claude's connector
  settings before then. The old one keeps working until Jan 19.** with **Make a new token**; the inbox has the same
  notice. After the end: the chip **Token expired**, and the banner **Your baton connector token ended on Jan 19. Claude
  no longer reaches baton for you. Make a new token and paste it into Claude's connector settings.** with the primary
  **Make a new token**.
- **Manage** opens the device sheet: kind, platform, signed in, its tokens (kind, scopes in words, issued, expires,
  last used, never the secret), its live sessions, and actions **Rename**, **Revoke a token…** per token and **Revoke this
  device…**.
- Revoke a device dialog: a choice first, because it changes what the journal says (UC-21, EC-15):

  ```text
  Revoke lea-studio?
    (•) I lost it, or it was stolen. Its replays are refused, and the journal marks it lost.
    ( ) I no longer use it.
    • Every token of lea-studio stops working within 5 seconds.
    • No session runs on it now, so no claim is released.
    • To use it again, sign in again with baton login.
    Reason  [ Left in a taxi on Dec 20                                  ]
                                                   [Keep device]  [Revoke lea-studio]
  ```

- **An admin revoking another member's device** (**Everyone's** tab, R16.9) names the owner and computes the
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

  With live sessions, the second line lists each session and where its claims go, from each waiter's request: **Its
  2 live sessions end. `src/api/**` and `docs/refunds.md` stay in Ana's handoff to Lea Park.** or **…are released, and
  Ben Okafor, first waiting, gets `src/api/users.py`.** It needs the
  [fresh sign-in](#fresh-sign-in-before-actions-that-affect-other-people); toast **ana-studio revoked. Its tokens
  stop working within 5 seconds; Ana is told in her inbox.**
- Revoke a token dialog adds **It may have been copied (compromised)** with **Usable since [date and time]** so the
  journal marks entries made with it in that period (EC-13). Another member's token: as above, with the owner named
  and the fresh sign-in.
- A connector is revoked the same way; the copy reads **Claude stops reaching baton for you within 5 seconds. Your
  chats keep working without baton until you connect again.**

| State | Copy |
| --- | --- |
| No agent yet (a member who is not a developer, or one whose computers have run only their own CLI) | Context **No agent acts for you yet**; a computer with no agent keeps its group with **No agent has run here.**; under it, **Work with your team from Claude** **Connect Claude so your chats and Cowork see the board and take your part of the work. Nothing to install.** with **See the steps** (secondary; it opens the sheet on its chats steps); last, in `--muted`, **For coding agents on a computer, sign in from its terminal with `baton login`.** The page actions keep their two equal choices, **Connect in your chats** and **Connect on a computer**, both secondary as in every other state, so the page has no amber button (D936, R16.22, AC-354) |
| An agent with no listed place (D616, AC-464; Ben after ben-xps was revoked) | The agent keeps its row in a last group headed **Place not known yet** (the `circle-dashed` icon), with Can do and **Last worked 10:42**, and one muted line under the heading: **They ran on a computer or connector that was revoked or is no longer listed. Sign a computer in again with `baton login`, or connect Claude in your chats, and they show under it.** The context line counts them: **2 agents act for you: 2 with no known place; none is working now**. My agents never hides an agent |
| Connector not added yet (R40) | The context line counts only the computers' agents (**1 agent acts for you: 1 on your computer; 1 is working now**); **In your chats** is not listed, and **Connect in your chats** stays in the page actions |
| Token form, token shown once, token ends soon, token expired | As above |
| Claude connectors off, a member | By whom to ask (D568, [Surfaces](#surfaces-and-whom-a-refused-agents-member-is-told-to-ask)): **Claude connectors are off for Acme. Ask Lea Park or Omar Haddad, Acme's admins, to turn them on. Your devices keep working.** for The console and Acme's admins, by name; **Claude connectors are off for Acme. Acme says whom to ask: the IT service desk, #baton-help in Slack. Your devices keep working.** for a contact. The steps are hidden. The admins are named from `GET /v1/members?role=admin` by display name, at most three, then **or another Acme admin** |
| Claude connectors off, an admin | **Claude connectors are off for Acme. You are an Acme admin. The console does not switch surfaces in v1: from a terminal, get admin rights for an hour, then turn them on. Your devices keep working meanwhile.** with the commands to copy, `baton login --admin` and `baton org surface claude-connectors on` (R16.4), and **Change whom to ask**, a link to [Surfaces](#surfaces-and-whom-a-refused-agents-member-is-told-to-ask) |
| Connector signed in, no call yet (EC-151) | **In your chats** lists the connector with **No call yet** in the Now column and, under it, **Signed in Dec 20. No chat has called baton yet: ask Claude 'what is on the baton board?'** It counts no agent: Ben reads **1 agent acts for you: 1 on your computer; 1 is working now**, and People's count does not change. After the first call it becomes his chat agent, **Claude Cowork**, and the count goes to 2 |
| Everyone's (admin) | **Acme has 7 devices and 3 connectors. 7 sessions run on them now.** A table: device, member, kind, live sessions, and **Revoke…** |
| Done | Toast: **lea-studio revoked. Its tokens stop working within 5 seconds.** |
| Revoking the device you are on | Not possible here: the console is not a device; the row of the current CLI device has no special case |
| Loading, error | As the board |

#### Surfaces, and whom a refused agent's member is told to ask

**Where (D567):** a section **Surfaces** under the device list of the Organization's **Agents and devices**
(`/org/devices#surfaces`), the page where admins cut off what reaches Acme; and its read-only twin **Surfaces in Acme**
at the foot of every member's **My agents** while at least one surface is off (D571), since Agents and devices is for
admins only. The rule is R38.25 (D521,
D545), the fields `Organization.surface_contact` and `SurfaceContactWrite` (`P-iibmfphtyuc6`).

**The questions:** for Lea, an admin: which agent apps may reach Acme, and when one may not, whom does the refused
agent tell its member to ask? For Ana, a member: her ChatGPT agent said ChatGPT is turned off for Acme; whom does she
ask?
**Reader:** admins change it; every member reads it.
**Reads:** `GET /v1/organization` (`surfaces`, `surface_contact`, `version` for `If-Match`), `GET /v1/members?role=admin`
(the active admins, for the preview and the member's sentence). **Acts:** `PATCH /v1/organization` (`updateOrganization`)
with `{surface_contact: {setting, text}, reason}`, `If-Match`, an idempotency key, and the CSRF header. Surfaces stay a
terminal admin action (R16.4): the console shows them and never switches them.

```text
Agents and devices
… the device list …

Surfaces                                                                                      (h2, id="surfaces")
Which agent apps may reach Acme's baton. Admins switch them from a terminal.
  Claude connectors      [✓ On]    Claude in claude.ai, Claude Desktop and Cowork      [Switch from a terminal]
  ChatGPT app            [○ Off]   baton's app in ChatGPT                              [Switch from a terminal]
  API and SDK tokens     [✓ On]    Agents and scripts your team builds on baton's API  [Switch from a terminal]

┌ Whom to ask (fieldset) ───────────────────────────────────────────────────────────────────────────┐
│ When a surface is off, baton refuses a member's agent there, and the agent passes on whom to ask. │
│ (•) The console  · default                                                                        │
│     No name leaves baton. The agent says Acme's admins are listed in the console.                 │
│ ( ) Acme's admins, by name                                                                        │
│     The agent names up to 3 active admins: Lea Park, Omar Haddad.                                 │
│     ⚠ Their names reach the company that runs each refused agent: OpenAI while the ChatGPT        │
│       app is off.                                                                                 │
│ ( ) A contact you write                                                                           │
│     A team, a desk, a channel or a shared mailbox, in your words.                                 │
│     Contact [ the IT service desk, #baton-help in Slack                       ]  41 of 200        │
│     baton ends the sentence for you.                                                              │
│     ⚠ This text reaches the company that runs each refused agent: OpenAI while the ChatGPT        │
│       app is off. Name a team, a desk, a channel or a shared mailbox, not a person.               │
│ What a member's ChatGPT agent is told now                                                         │
│ │ ChatGPT is turned off for Acme. Ask an admin of Acme; the console lists them.                   │
└───────────────────────────────────────────────────────────────────────────────────────────────────┘

─ save bar, pinned to the bottom while the choice differs from the saved one ────────────────────────
  Whom to ask changed: Acme's admins, by name                       [Discard]  [Save whom to ask…]
```

- **The three rows** share one column template: the surface's name (strong), its state chip (**On**: `circle-check`,
  solid border; **Off**: `circle-dashed`, dashed border, the Three Cues Rule), what it is in caption type, and **Switch
  from a terminal**, a quiet button whose popover holds the two commands to copy for that row, `baton login --admin`
  and `baton org surface chatgpt-app on --reason "…"` (`off` for a row that is on), with **The reason is kept in
  Acme's journal.** under them. No toggle: a toggle would promise a change the console cannot make.
- **Whom to ask** is a fieldset on the reading width (640 px) with three option cards (`.choice .opt`). The first is
  the default and says so in caption type after its name. Each card's caption says what the choice does to the
  member; the admins named in the second are the preview's, read live. What leaves baton shows under the chosen card
  only, in the warning cue below: the sketch draws both cards' disclosures at once.
- **Acme's admins, by name**, while chosen, shows the contact's warning style with **Their names reach the company
  that runs each refused agent: OpenAI while the ChatGPT app is off.**, naming vendors by the contact field's rule below; with
  every surface on, **Their names reach the company that runs any agent baton refuses, such as OpenAI if you turn off
  the ChatGPT app.**
- **The contact field** shows only under **A contact you write** while it is chosen (progressive disclosure); its text
  is kept if the admin picks another card and comes back, and dropped at save. One line (`<input type="text">`), the
  count **41 of 200** after trimming, the hint **baton ends the sentence for you.**, and the warning beneath in the
  warning cue (`--warning-bg`, `triangle-alert`; never amber). The warning names the vendor of each surface that is off
  (Anthropic for Claude connectors, OpenAI for the ChatGPT app, **whoever runs the agent** for API and SDK tokens);
  with every surface on it reads **This text reaches the company that runs any agent baton refuses, such as OpenAI if
  you turn off the ChatGPT app. Name a team, a desk, a channel or a shared mailbox, not a person.**
- **The preview** is one quoted block (a `blockquote` in reading type, a 3 px `--line` rule on its start edge) titled
  by the first surface that is off: **What a member's ChatGPT agent is told now**. It shows the whole sentence the
  refusal ends with, built by the same rule as the server, the text trimmed as the server stores it (EC-165). The
  final period comes only when the trimmed text ends in none of `.`, `!`, `?` or `…`; the stored text stays as
  written, and the reason dialog, the toast and the banner on My agents follow the same rule (D572). It is not a live
  region; the reason dialog repeats it. Its sentence for each choice:

  | Choice | The preview |
  | --- | --- |
  | The console | **ChatGPT is turned off for Acme. Ask an admin of Acme; the console lists them.** |
  | Acme's admins, by name | **ChatGPT is turned off for Acme. Ask an admin of Acme to switch it on: Lea Park, Omar Haddad.** |
  | Acme's admins, with more than 3 (EC-157) | **…to switch it on: Cara Lind, Lea Park, Omar Haddad.** and under the block, in caption type, **Raj Mehta is not named: the agent names the first 3 admins by name.** |
  | A contact you write | **ChatGPT is turned off for Acme. Acme says whom to ask: the IT service desk, #baton-help in Slack.** |
  | A contact you write, ending in a period (D572) | Written **the IT service desk.**, it keeps one period: **…Acme says whom to ask: the IT service desk.** |
  | A contact you write, no text yet | The block reads **Acme says whom to ask: …** in `--muted`, with **Write the contact to see what the agent is told.** |
  | Every surface on | Titled **If you turn off the ChatGPT app, a member's agent is told**, with the same sentences |

- **The save bar** appears only when the choice or the text differs from the saved setting; it names the change by the
  card's name, offers **Discard** (back to the saved setting) and the page's one primary, **Save whom to ask…**, which
  first checks the field (below) and then opens the reason dialog. Leaving the page with the bar shown asks **Leave
  without saving whom to ask?** with **Stay** and **Leave**.
- **The reason dialog** (`bt-reason-dialog`, as Sign-in uses it) states the consequences before the reason:

  ```text
  Change whom to ask?
    • From now on, a member whose agent is refused is told: "Acme says whom to ask: the IT service desk,
      #baton-help in Slack."
    • This text reaches the company that runs each refused agent: OpenAI while the ChatGPT app is off.
    • Every member of Acme reads it on My agents. Acme's journal keeps it, with your name and your reason.
    Why (shown in Acme's journal)  [ Send surface requests to the desk                      ]  10 to 2,000 characters
                                                               [Keep the current one]  [Save whom to ask]
  ```

  For **Acme's admins, by name** the first line reads **…is told: "Ask an admin of Acme to switch it on: Lea Park,
  Omar Haddad."** and the second **Their names reach the company that runs each refused agent: OpenAI while the
  ChatGPT app is off.**; for **The console**, **…is told that the console lists Acme's admins. No name leaves baton.**
  and no second line. **Save whom to ask** stays disabled until the reason has 10 characters. With a sign-in older
  than 15 minutes, pressing it swaps the buttons for the [fresh sign-in](#fresh-sign-in-before-actions-that-affect-other-people)
  panel (**baton asks for this before changes that reach every member's agent. Your last sign-in was at 08:10; this
  needs one from the last 15 minutes. Your choice and reason are kept, and you come back here.**); after it the
  dialog comes back with **Signed in again at 10:44. Your choice and reason are kept; check them and save when
  ready.**
- **Who is offered the change (D558):** only a console session of an admin (`Me.principal.kind` is `console` and the
  member's `org_role` is `admin`). Any other reader, and any principal that is not a console session, gets the
  read-only view below, never a disabled form: no token an agent holds can make the change, so the console never
  shows one a control it could not use. The MCP App board and the agent's tools never offer it either.
- **Journal:** History's organization entries read **Lea Park changed whom to ask to a contact: "the IT service desk,
  #baton-help in Slack". Why: Send surface requests to the desk.** (`org.settings_changed` with `surface_contact`).

**The read-only view, Surfaces in Acme on My agents**, for every member, at the foot of the page after the agents,
while at least one surface is off (D571):

```text
Surfaces in Acme
Which agent apps may reach baton. Acme's admins switch them.
  Claude connectors      [✓ On]
  ChatGPT app            [○ Off]
  API and SDK tokens     [✓ On]
When one is off, your agent tells you:
│ Ask an admin of Acme; the console lists them.
Acme's admins are Lea Park and Omar Haddad.                                  [See them in People]
```

- The quoted sentence is the one the member's agent gives for the saved setting; under it, for **The console** and
  **Acme's admins, by name**, the active admins by display name (at most three, then **and 2 more**) and **See them in
  People** (`/org/people?role=admin`, D557); for a contact, the text only, with no names line.
- For an admin, the section ends with **Change whom to ask** (a link to `/org/devices#surfaces`) in place of the
  names line's button. For anyone else, it ends with **Only an admin of Acme changes this.** in `--muted`.
- When a surface the member uses is off, the banner at the top of My agents follows the same setting (D568): **The
  console** and **Acme's admins, by name** name the admins, since the console is not the vendor (**Claude connectors
  are off for Acme. Ask Lea Park or Omar Haddad, Acme's admins, to turn them on. Your devices keep working.**); **A
  contact you write** gives the text (**Claude connectors are off for Acme. Acme says whom to ask: the IT service
  desk, #baton-help in Slack. Your devices keep working.**).

```text
Phone (390 px): one column, 16 px margins
Surfaces
Which agent apps may reach Acme's baton…
┌───────────────────────────────┐
│ ChatGPT app          [○ Off]  │   name and chip on one line,
│ baton's app in ChatGPT        │   the caption under them,
│ [Switch from a terminal]      │   the button on its own line (44 px)
├───────────────────────────────┤
│ …                             │
└───────────────────────────────┘
Whom to ask
( ) The console · default          option cards full width, stacked
( ) Acme's admins, by name
(•) A contact you write
    Contact [ the IT service desk… ]
    41 of 200 · baton ends the sentence for you.
    ⚠ This text reaches …
What a member's ChatGPT agent is told now
│ ChatGPT is turned off for Acme. Acme says whom to ask: …
──────────────────────────────── save bar, full width, pinned
Whom to ask changed     [Discard] [Save whom to ask…]
```

The dialog takes the full screen on a phone; the popover of **Switch from a terminal** opens as a bottom sheet; the
commands scroll rather than break.

| State | Copy |
| --- | --- |
| Loading | The three rows and the three cards as skeletons (`btSkeleton`); the save bar never shows while loading |
| Load failed | In place of the section: **baton could not load Acme's surfaces. Your agents keep working.** with **Retry** |
| Saved setting, nothing changed | No save bar; the saved card is selected and the preview shows its sentence |
| Contact chosen, empty, on Save | The field's message, focus on the field: **Write whom to ask, or choose another option.** |
| Contact over 200 characters | The count turns to the danger ink with its icon, **212 of 200**, and on Save: **Shorten it to 200 characters; it has 212.** No `maxlength`, so a pasted text is never cut without a word |
| Contact with a control, line, or direction character | On Save, before the dialog: **This contact holds a hidden control or direction character, often pasted from a document. Retype it, or paste it as plain text.** |
| 422 `validation` from the server | The dialog shows in place, `role="alert"`: **baton did not save it: the contact must be 1 to 200 characters on one line, with no hidden control or direction character. Whom to ask is still The console.** with **Edit the contact** (closes the dialog, focus on the field, the reason kept for the next save) |
| 403 `forbidden` (the role was taken away meanwhile) | **You are no longer an admin of Acme, so whom to ask did not change.** The section turns read-only |
| 403 `recent-sign-in-required` | The fresh sign-in panel, with the choice and the reason kept |
| 412 or 409 `stale-version` | **Someone changed this while you were reading. Here is the current setting; your choice is kept below it, so check it and save again.** |
| `rate-limited`, `unavailable` | The sentences of [Errors](#errors-one-sentence-per-problem-type), in the dialog |
| Saved | The save bar goes; toast by the choice: **Whom to ask saved. A refused agent now says the console lists Acme's admins.**, **…now names Lea Park and Omar Haddad.**, or **…now says: ask the IT service desk, #baton-help in Slack.** |
| A member, or any principal that is not an admin's console session | The read-only Surfaces in Acme above; no form, no save bar |
| Every surface on, on My agents (D571) | Surfaces in Acme does not render; My agents ends with the agents. Whom to ask stays on Agents and devices |
| No admin named in the preview (impossible for the admin who reads it, EC-158) | The rule falls back to The console's sentence; nothing to draw |

### Your data, and the organization's Data requests

**Where (D245):** the reader's own requests are **Your data** (`/my-data`), from the person menu; everyone's, with the
erasures to approve, are the Organization's **Data requests** (`/org/data-requests`).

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

- The erasure dialog says what erasure does in plain words before it is asked (R9.10, NFR-11): **Your name, email,
  sign-in identity and device names are replaced by a pseudonym such as Former member 7, and the text you wrote is
  deleted. The journal keeps its records and still verifies. This cannot be undone. Your membership ends when it
  runs.** Reason optional; button **Ask to erase my data**.
- The admin's approve dialog lists the member, the retention that applies (**Erasure runs after the 13-month
  retention the security purpose needs, or at once if no hold applies**), a legal hold if any (**Acme has a legal
  hold: erasure waits until it is lifted**), and **Approve erasure** or **Refuse…** with a reason. Both need the
  [fresh sign-in](#fresh-sign-in-before-actions-that-affect-other-people).
- **The export downloads once, within 24 hours (D55, ADR 0025).** **Download once** fetches a one-time link right
  before the download (`createDataRequestLink`) and streams the file with it; the console never shows, copies or
  stores the link, and the inbox notice that the export is ready carries no link. Next to the button: **until Dec
  21, 10:42 (in 23 h). Downloading deletes the copy from baton.** After the download the row reads **Downloaded Dec
  20, 10:50. baton deleted its copy; ask for a new one any time.** with **Ask for a new copy**.
- States in chips: Requested (violet dashed), Approved (slate), Running (slate), Completed (green), Refused (gray),
  Failed (red, solid, `circle-x`, as a failed result; D660).

| State | Copy |
| --- | --- |
| No requests | **You have not asked for your data yet.** |
| Export running | **Preparing your copy. It is ready within 1 hour; you get an inbox notice.** |
| Export ready | **Your copy is ready. Download it once before Dec 21, 10:42; then baton deletes it.** |
| Export downloaded | **Downloaded Dec 20, 10:50. baton deleted its copy; ask for a new one any time.** [Ask for a new copy] |
| Export not downloaded in time | **Your copy was not downloaded within 24 hours, so baton deleted it. Ask for a new one.** [Ask for a new copy] |
| Export failed (D647, D660) | The **(Failed)** chip; Done or due reads **Could not be prepared**; the page's context line **baton could not prepare your copy; ask for a new one**. **Download a copy of my data** stays enabled: the failure is final, so a new request is the way out |
| Download refused (404) | **This copy is no longer available: it was downloaded or its 24 hours passed. Ask for a new one.** |
| Legal hold (409 `legal-hold`) | **Acme is under a legal hold, so erasure waits until an admin lifts it. Exports still work.** |
| Loading, error | As the board |

### Organization: Work types, playbooks and the registry

**Where:** `/org/work-types` (Types), `/org/work-types/playbooks` (Playbooks) and the registry, in the Organization;
the sidebar link and the title read **Work types**, its tabs **Types**, **Playbooks** and **Registry**.

**The question:** which kinds of work and procedures does Acme have, what does each require, and what changes for
people if I publish a new version? (D105, R41, R45, R48; ADR 0033, ADR 0034)
**Reader:** Omar, the admin, adding a type the team needs or fixing a wrong template; Lea, a maintainer, publishing a
playbook for EU fee launch; any member checking what **Done needs** means for a type, or which steps a playbook
has. **Reads:** `listItemTypes`, `getItemType`, `listPlaybooks`, `getPlaybook`, `listSchemas`, `listSchemaVersions`,
`getSchemaVersion` (with `application/schema+json` for Download), `validateAgainstSchema`, and for the counts of
Who it affects, Withdraw and Hide `listItems?template=<reference>`, `listItems?type=<key>` and
`listRuns?playbook=<reference>&state=running,blocked`, each with its `total` (ADR 0042). **Acts:** `createItemType`,
`updateItemType` (rename, hide, or a new template version), `publishSchemaVersion` (playbooks and the other
definition kinds), `withdrawSchemaVersion`, each with a reason (10 to 500 characters).

One screen with three tabs, in the order people need them: **Work item types**, **Playbooks**, **Registry** (every
document of every kind, for the people who read schemas). Every document shows its registry reference
(`baton:item-type/research@1`) in monospace with Copy, because agents and the CLI name versions that way.

```text
Types and playbooks                       Work item types (12) | Playbooks (7) | Registry
Acme has 12 work item types: 11 built in and 1 of its own, Market brief. Nothing is hidden.
                                                                              [Add a type…]
┌ Type                 Prefix  Template      Done needs                         From     ┐
│ Task                 T       version 1     its done-when criteria             built in │
│ Research             RS      version 1     a fact check of each finding       built in │
│ Document             DOC     version 1     a peer review and 1 approval       built in │
│ Deliverable          DLV     version 1     1 approval by a maintainer         built in │
│ Market brief         MB      version 3     a peer review; version 2 withdrawn Acme     │
│ …                                                                                       │
└─────────────────────────────────────────────────────────────────────────────────────────┘
```

**A type's page** (`/definitions/types/research`), the type and its current template, in the template's order:

```text
Research · RS · template version 1 · built in              baton:item-type/research@1 [Copy]
Answer a question from sources, with findings that cite them.
Done needs   a passed fact check of every finding (fact check on finding, at least 1)
Fields       Due (date, optional)
Sections     Question (required) · Scope · Sources to use
Done when    Every finding has at least one citation, and every citation passed a fact check.
Results      finding, report
Procedure    the single-step procedure, or a playbook that serves research: Market and desk research
Versions (1) v1 · baton, shipped with v1 · digest 3e91…c0b4
                                                       [Rename or hide…]  [Publish a new version…]
The prefix RS is fixed: item ids keep it forever.
```

- **Done needs** is the same sentence the work item shows, built from the template's checks, approvals and
  criteria, so a reader learns here what an item of this type will ask for.
- **Versions** list newest first: version, who published it, when, the reason as authored text, the digest
  (monospace, Copy). A withdrawn version shows the `results.superseded` chip relabeled **Withdrawn**, **Withdrawn on Dec
  20 by Omar Haddad, fixed by version 3: 'version 2 named the field regoin by mistake.'**, and still opens: records
  written under it stay valid. **Show version 2** opens it read-only.
- **Built-in types** may be renamed or hidden, never given another prefix. A hidden type stays on its items and is
  not offered for new items: **Hidden: not offered for new items. Its 4 items keep it.** (the `total` of
  `listItems?type=<key>`; while it loads or when it fails: **Hidden: not offered for new items. Its items keep it.**)

**Publish a new version** (types through `updateItemType`, everything else through `publishSchemaVersion`). The
console has no form builder in v1 (D106): the admin edits the JSON document, starting from the current version, and
the console checks it as they type and says in words what will change:

```text
Publish version 2 of Research                                          baton:meta/item-type@1
┌ Document ───────────────────────────────────┬ Check ───────────────────────────────────────┐
│ {                                           │ ✓ Valid against baton:meta/item-type@1.       │
│   "fields": [                               │ What changes from version 1                   │
│     {"name": "due", …},                     │  • Adds the field Countries (choice of 5,     │
│     {"name": "countries", "label":          │    required): new research items must fill it.│
│      "Countries", "value_kind": "choice",   │  • Done also needs 1 approval by a maintainer.│
│      "required": true, …}                   │ Who it affects                                │
│   ],                                        │  New research items use version 2. The 1      │
│   …                                         │  research item in Acme stays on version 1     │
│ }                                           │  until someone moves it with a reason.        │
└─────────────────────────────────────────────┴───────────────────────────────────────────────┘
Reason (kept with the version)  [ Leads asked to see the countries a study covers           ]
                                                          [Discard]  [Review version 2…]
```

- **The document** is a monospace text area (`spellcheck="false"`, line numbers in the gutter, a scrolling region
  named **Document**), prefilled from the version it starts from (`based_on`). **Start from** offers the current version
  or, for a new type, any type's current template.
- **The check** runs `validateAgainstSchema` against the kind's meta-schema 600 ms after the last key. Valid: **✓ Valid
  against baton:meta/item-type@1.** Invalid: **2 problems. Fix them to publish.** and each problem in words with its
  place, which moves the caret there: **Line 14, fields › 2 › value_kind: use one of text, number, date, choice,
  member or uri.** The registry's safety rules read as sentences: **Line 31, a pattern repeats a group that repeats
  itself, which can take too long to check. Simplify it.** **The document is 71 KB; the most is 64 KB.**
- **What changes** compares the document with the version it starts from and lists, in words: fields added,
  removed, renamed (a removed and an added field of the same kind and label), made required or optional; sections;
  done-when criteria; checks and approvals added or removed; result kinds. For a playbook: steps added, removed or
  reordered, a step's performer, requirements and transitions. A playbook can add requirements to its item type's,
  never remove them, so a removal of a template's requirement is a problem: **Step Review and approve no longer asks
  for the peer review the document type requires. A playbook can add requirements, never remove them.**
- **Who it affects** counts what keeps the old version: items of the type stay on theirs (R41.5), runs stay on
  their playbook version (R49.2): **The 1 research item in Acme stays on version 1 until someone moves it with a
  reason.** and **2 runs follow version 1 and stay on it.** The counts are the `total` of `listItems?template=` and of
  `listRuns?playbook=` with the states running and blocked (ADR 0042). A screen never shows a number the API did not
  give: while a count loads, or when its read fails, the line keeps its fallback sentence, **Research items keep
  the version they were created with until someone moves them with a reason.** and **Running runs stay on the version
  they started with.**, and the review dialog uses the same sentence.
- **Review version 2…** (primary) opens a dialog:

  ```text
  Publish version 2 of Research?
    • New research items use version 2 from now on: they need Countries, and done needs 1 approval by a maintainer.
    • The 1 research item in Acme stays on version 1 until someone moves it with a reason
      (baton task move-template RS-ii8vx2k4m9pq --version 2 --reason "…").
    • Version 1 never changes and stays readable. A published version cannot be edited; a wrong one is withdrawn by a
      fixed one.
                                                     [Keep editing]  [Publish version 2]
  ```

  Toast: **Published version 2 of Research. New research items use it.**

  **Fresh sign-in (D116).** Publishing or withdrawing one of Acme's definitions needs a sign-in under 15 minutes old,
  as [Fresh sign-in before actions that affect other people](#fresh-sign-in-before-actions-that-affect-other-people)
  describes. The console asks at the moment of the action, after the reader has seen the consequences: pressing
  **Publish version 2** (or **Withdraw version 2**) with an older sign-in swaps the dialog's buttons for the panel,
  focus on its heading:

  ```text
   ⇥ Sign in again to confirm it is you
     baton asks for this before changes to Acme's definitions, which every new item and run follows. Your last
     sign-in was at 08:10; this needs one from the last 15 minutes. Your document and reason are kept, and you
     come back here.
                                                          [Back]  [Sign in with Acme ID]
  ```

  - **Sign in with Acme ID** keeps the document (up to 64 KB), the version it starts from, the reason and the picked
    fixed version in the session's storage, goes through `GET /auth/login?step_up=true`, and comes back to the same
    editor with the review dialog open and a line above its buttons: **Signed in again at 10:44. Your document and
    reason are kept; check them and publish when ready.** (withdraw: **Your reason is kept; check it and withdraw
    when ready.**). The action runs only when the person presses it again, and the check runs again on the kept
    document first.
  - A server answer 403 `recent-sign-in-required` (the 15 minutes passed while the dialog was open) shows the same
    panel; nothing was published or withdrawn.
  - A maintainer publishing a playbook for their own project signs in as usual: the step-up covers what applies to
    all of Acme.

**Add a type…** opens the same editor after three fields: Name (**Market brief**), Key (filled from the name,
**market-brief**, editable: lowercase letters, digits and hyphens) and Prefix (**MB**: 1 to 3 capital letters). The prefix
is checked as typed: **MB is free.** · **RS is already Research's prefix.** · **P is reserved for plans; pick another.** ·
**Once items exist, the prefix never changes.** The dialog: **Add the type Market brief (MB)? Items get ids like
MB-ii8w2k4m9pqa. The prefix never changes once you add it.** with **Add type**. Toast: **Added Market brief. New items
can use it now.**

**Withdraw a version** (D82, R48.4), from a version's row (**Withdraw…**, admins; maintainers for their project
playbooks), only when a newer version exists to replace it:

```text
Withdraw version 2 of Market brief?
  Fixed by  [ version 3 ▾ ]   (only newer versions)
  • New items and writes that name version 2 are refused and told to use version 3.
  • MB-ii8w2k4m9pqa and MB-ii8w2k4m9pqb, written under version 2, stay valid and readable under it.
  • Nothing is deleted, and a withdrawal cannot be undone.
  Reason (kept with the version)  [ Version 2 named the field regoin by mistake.            ]
                                                       [Keep version 2]  [Withdraw version 2]
```

**Withdraw version 2** is the danger style, enabled at 10 characters of reason. Toast: **Withdrew version 2 of Market
brief. Writes are sent to version 3.** With no newer version, the row says **To withdraw version 3, publish a fixed
version first.** The items line is the `total` of `listItems?template=org:item-type/market-brief@2`, naming up to 3
items and then **and 9 more**; its fallback: **Items written under version 2 stay valid and readable under it.**

**Withdraw a playbook version** (D114, R48.4, R49.2). Runs pinned to the withdrawn version keep running on it; only
new starts are refused and sent to the fixed version. The dialog says so, counted, so a maintainer who withdraws a
wrong playbook knows the runs in flight are safe:

```text
Withdraw version 2 of Vendor due diligence?
  Fixed by  [ version 3 ▾ ]   (only newer versions)
  • 2 runs follow version 2 and keep running on it. New runs start on version 3.
  • Starts that name version 2 are refused and told to use version 3.
  • Nothing is deleted, and a withdrawal cannot be undone.
  Reason (kept with the version)  [ Step 4 asked for a legal review the vendor team does not do.  ]
                                                       [Keep version 2]  [Withdraw version 2]
```

- The runs line is the `total` of `listRuns?playbook=org:playbook/vendor-due-diligence@2&state=running,blocked`;
  **2 runs** links to that list. None: **No run follows version 2. New runs start on version 3.** Its fallback, while
  the count loads or when it fails: **Runs that follow version 2 keep running on it. New runs start on version 3.**
- Toast: **Withdrew version 2 of Vendor due diligence. New runs start on version 3; the 2 running keep version 2.**
- A run on a withdrawn version shows it in its sheet's header: **Vendor due diligence, version 2 · withdrawn on Dec 21
  and fixed by version 3; this run keeps running on version 2.** (no action of its own: its steps start, move and
close on version 2 as the run controls do).

**Playbooks** list the playbooks a member may start, newest version of each: title, reference, the item type it
serves, its steps, the capabilities its steps need, and the project for a project playbook. Answer: **7 playbooks:
6 built in and 1 of Acme's, Vendor due diligence. Start one from your agent, or with `baton playbook start`.** A
playbook's page shows its version's steps as an ordered list, the same shape as the [Run](#run) view's step list without states:
each step's performer (a role or a capability), whether it is optional or runs once per part, what it needs to
start and to close, and where each outcome leads (**Done, then 7. Write the report · Changes requested, back to 5.
Extract findings with citations**). Its versions list as for types. Maintainers of EU fee launch see **Publish a
playbook for EU fee launch…**, which publishes in their project only.

**Registry** lists every document, one row per name: name (with its reference), kind, namespace (**built in**, **Acme**, or the project),
latest version, published, and Withdrawn when the latest is. Filters: Kind, Namespace, **Only the latest**. baton's own
payload schemas (handoff package, briefing, journal payload, live event, webhook, MCP tool, hook event) are listed
read-only with **Built by baton from its contracts; they change only with a release.** A version's page shows the
document as formatted JSON in a focusable region that scrolls, the reference, the meta-schema, the digest, who
published it and why, and **Download JSON**.

States:

| State | What the reader sees |
| --- | --- |
| Types (full) | **Acme has 12 work item types: 11 built in and 1 of its own, Market brief. Nothing is hidden.** |
| No types of Acme's own | **Acme uses the 11 built-in work item types.** Under **When to add one**: **Add a type when your work needs other fields or other checks before done. Built-in types can be renamed or hidden.** [Add a type…] for admins |
| Not an admin | The same pages read-only, with **Only Acme admins add types and publish templates and kinds. Maintainers publish playbooks for their projects.** No publish or withdraw buttons |
| Editor: invalid | The check lists each problem with its line and place; **Review version 2…** is disabled with **Fix 2 problems to publish.** under it |
| Editor: nothing changed | **This document is the same as version 1. Change something to publish a new version.** |
| Someone published meanwhile (409 `stale-version`) | **Omar Haddad published version 2 at 10:31 while you were editing. Your edits are kept below; check them against version 2, then publish them as version 3.** with **Compare with version 2** |
| Prefix taken or reserved (422) | Under the prefix: **RS is already Research's prefix.** or **P is reserved for plans; pick another.** |
| Unsafe or too large (422 `schema-too-expensive`, safety rules) | The check's sentence for the rule, with the line |
| A withdrawn version | Its row: chip Withdrawn, the fix and the reason; its page: a banner **Version 2 is withdrawn: new writes go to version 3. Records written under it stay valid.** |
| Payload schemas | Read-only rows, **Built by baton from its contracts** |
| Sign-in older than 15 minutes (D116) | Publish or Withdraw swaps the dialog's buttons for the fresh sign-in panel; after it, the dialog comes back with **Signed in again at 10:44. Your document and reason are kept; check them and publish when ready.** |
| A count loading or failed | The count's fallback sentence in its place (Who it affects, Withdraw, Hide); the dialog still opens, because the consequence holds whatever the number |
| Withdraw a playbook version | The playbook's version row **Withdraw…** opens the dialog with **2 runs follow version 2 and keep running on it. New runs start on version 3.** |
| Loading, error | As the board; the error adds **Types and playbooks in use keep working.** |
| Phone | Tables become lists with the name first; the editor puts the check (problems, then what changes) above the document, so the problems come first; publishing works, and the dialog takes the full screen |

Keyboard and screen reader: the tabs are links with `aria-current`; the document field is a labeled `textarea`
whose problems are listed in a region linked by `aria-describedby`, each problem a button that moves the caret;
the **What changes** list is a live region announced once after each check (**2 changes, 1 problem**).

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
| Signing in | **Signing you in…** on the button, which is busy (`aria-disabled` and `aria-busy`) and keeps focus (DESIGN.md, Busy buttons) |
| Signed out after the session ended | **You were signed out after 12 hours. Sign in again to go back to Live.** |
| Identity provider error | **Acme ID did not sign you in (access denied). Try again, or ask your admin if it keeps happening.** |
| Membership not active (`membership-inactive`) | **Your membership of Acme is not active. Ask an Acme admin to reactivate it.** |
| No membership | **You are not a member of Acme** **Ask an Acme admin for an invitation.**, the organization named from the sign-in's address (`?org=`); with no organization in the address, **You are not a member of an organization here** **Ask an admin of your organization for an invitation.** |
| baton unreachable | **baton is not answering. Your agents keep working; try again in a moment.** |

### Choose an organization

**The question:** in which of my organizations do I work now?
**When:** after one sign-in at the identity provider, when the person has an active membership in more than one
organization of this deployment and the sign-in named none (D160, ADR 0046 decision 13). **Route:**
`/choose-organization`. **Reads:** `listSignInOrganizations` (by name, then slug). **Acts:**
`chooseSignInOrganization`, then the console opens `return_to`. Prototype:
[`choose-organization.html`](prototypes/choose-organization.html).

A gate like sign-in: the lockup, the display-size title **Choose an organization**, the line **You signed in as
`lea@acme.example`, who belongs to 3 organizations here.**, one row list of the organizations (a square mark with the
initials, the name, the slug in caption mono, a chevron; the whole row is one target), and **You work in one
organization at a time. To switch later, sign out and choose again. Use another account**.

| State | Copy |
| --- | --- |
| Opening one | The chosen row reads **Opening Acme…** with `aria-busy` |
| Membership not active | Danger banner: **Your membership of Northwind is not active** **Ask a Northwind admin to reactivate it, or choose another organization.** |
| The pending sign-in ran out (5 minutes) | **Your sign-in waited more than 5 minutes for a choice.** [Sign in again] |
| baton unreachable | Danger banner: **baton did not answer** **Nothing was chosen. Try again in a moment.** [Try again] |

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
| No code in the link | A field: **Enter the code your terminal shows** (8 letters, the hyphen optional, case-insensitive) and **Continue** |
| Same device as before | **You signed in ana-mbp before (Nov 2). Approving gives it a new token and the old one stops working.** |
| Approved | **ana-mbp is signed in.** Go back to your terminal; you can close this tab. |
| Denied | **Sign-in denied.** Nothing was signed in. If you did not run baton login, tell your admin. |
| Expired | **This code expired at 10:51. Run baton login again for a new one.** |
| Wrong code | **No sign-in waits for WDJB-MJHX. Check the code in your terminal.** with the field kept |
| Locked after 5 failures | **This code is locked after 5 tries. Run baton login again for a new one.** |
| Already used | **This code was already used at 10:43. If that was not you, revoke the device in My agents.** [Open My agents] |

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
| Sign-in older than 15 minutes | The fresh sign-in panel in place of the buttons: **Sign in again to confirm it is you. baton asks for this before giving admin rights. Your last sign-in was at 08:10; this needs one from the last 15 minutes. You come back to this page with the same code.** [Sign in with Acme ID] |
| Not an admin | **Only Acme admins can approve this.** **This terminal asks for admin rights, and you sign in as Ana Ruiz, who is not an Acme admin. Nothing was approved. If you did not run baton login --admin, tell Omar Haddad or Lea Park, Acme's admins.** No approve action |
| Device not signed in | **Sign this device in first.** **Admin rights go only to a device that is already signed in. Run baton login on it, approve it, then run baton login --admin.** |
| Denied, expired, wrong code, locked, already used | As for a device sign-in |

The code is read letter by letter by screen readers: the visible code is `aria-hidden`, and a visually hidden span
next to it reads **Code W D J B, M J H T** (an `aria-label` on a paragraph is not reliably announced).

## Terms and value tips

A **term** is a word whose meaning needs a sentence: a column head (**Agents** and **Open** on a team page), a Details
label (**Spent** on an item), a status word. It is `bt-term`:

- A native button in the line's own type and color, with a dotted underline (offset 3 px) and the help cursor. The
  dotted underline means "a hint is here" and nothing else; a link keeps its solid underline.
- Its hint shows in the page's one tip on hover, on keyboard focus and on press (a tap gives no focus), stays while
  focus or the pointer is on it or the tip, and Escape hides it (WCAG 2.1.1, 1.4.13). A screen reader hears the hint
  as the term's description: the words the page already has when it names them (`describedBy`), otherwise its own.
- Its target is 24 px, 44 px on a phone or a touch screen, and it never moves the line. The focus ring hugs the word:
  the larger touch target is a hit area around it, so the ring never crosses the value next to or under the term.
- The tip opens above the term when the viewport has room, below it otherwise, so the value the term explains stays
  in view.
- Where a layout hides a term (a row head below 760 px), the label that replaces it is the term.
- A hint says what the term counts or means in one plain sentence: **Agents that worked in, or have open work in, the
  team's projects**.

A **value** is never a term and never gets the dotted underline (D1113). What a value needs depends on the task:

- A value the task needs whole goes on the face: **Away until Jan 6**, not **Away** with its date in a tip; a person's
  email as a caption line under their name, selectable, because an admin copies it into `baton invite` commands.
- A value cut in a row or a card shows whole in the tip on hover and in the sheet or page the row opens, which is the
  keyboard's and the phone's path to it. The facts of a record's own page (an item's Who does what and Details) wrap
  and are never cut.
- A tip never holds the only copy of something a person must read or copy, and a status that the page says in words
  elsewhere (**Paused** under the as-of banner) needs no tip.

## Errors: one sentence per problem type

Every API error is a problem detail with a `type` slug (`ProblemType`). The console shows the sentence below in
place, where the action was, with `role="alert"` for actions the reader just took. `detail` from the server is
added when it names something specific (a path, a holder).

| `type` | Sentence |
| --- | --- |
| `unauthorized`, `token-expired` | **Your session ended. Sign in again to continue.** (opens sign-in, back to this page after) |
| `forbidden` | **You cannot do this in Payments. Ask a maintainer of Payments.** |
| `not-found` | **This no longer exists, or you cannot see it.** |
| `validation`, `bad-request` | The field's own message next to the field |
| `invalid-pattern`, `invalid-path` | **Use literal names, `*` inside a name or `**` across folders. `?`, `[ ]`, `{ }` and `\` are not allowed.** |
| `claim-conflict` | **src/api/users.py is held by Ana Ruiz (Claude Code on ana-mbp) until 10:52.** |
| `queue-full` | **50 requests already wait for this. Try again later or ask the holder directly.** |
| `claim-no-longer-held` | **This claim ended before your action: Ana released it at 10:44.** |
| `confirmation-required` | **Ana's session is active. Confirm to go ahead.** |
| `transition-not-allowed` | **This is Accepted now, so it cannot be declined.** (the state names come from `allowed`) |
| `stale-version` | **Someone changed this while you were reading. Here is the current version.** |
| `reason-required` | **Write a reason of at least 10 characters.** (an older session: **Write at least 10 characters, so the journal says why.**) |
| `item-locked` | **Ana Ruiz holds the lock on this item; you can still comment.** |
| `self-approval` | **You cannot approve work done on your own behalf. Ask another maintainer.** |
| `run-in-another-project` | A carry: **Fee table refresh belongs to EU fee launch, and Claude Code on lea-mbp works in Payments. Carry it into a session of EU fee launch.**; any other move, the server's `detail` ([run-view.md](run-view.md#run-controls-d1122)) |
| `entry-criteria-unmet` | The server's `detail`: **Step 6 cannot start yet: it needs 5. Extract findings with citations closed.** |
| `exit-criteria-unmet` | The server's `detail`, then **Still missing:** and the `missing` list: **Step 6 cannot close yet: it needs a passed fact check of every finding, by someone other than its author.** |
| `archived-project` | **Payments is archived: it takes no new claims or changes.** |
| `root-claim-needs-maintainer` | By the claim's source kind (D663): a git source, **Claiming the whole repository needs a maintainer in an enforce project.**; a watched folder, **Claiming the whole folder needs a maintainer in an enforce project.** |
| `carried-elsewhere` | **This claim is already in another handoff, to Ben Okafor.** (Hand it over: **This claim is already in your handoff to Ben Okafor. Withdraw that one first.**) |
| `already-accepted` | **Ben Okafor accepted it at 09:12.** |
| `surface-disabled` | **Claude connectors are off for Acme.**, then by whom to ask (R38.25, D568): **Ask Lea Park or Omar Haddad, Acme's admins, to turn them on.** for The console and Acme's admins, by name, or **Acme says whom to ask: the IT service desk, #baton-help in Slack.** for a contact (an admin: the commands of Devices and **Change whom to ask**) |
| `recent-sign-in-required` | The [fresh sign-in](#fresh-sign-in-before-actions-that-affect-other-people) panel in the dialog, with what was typed kept |
| `rate-limited` | **Too many requests. Try again in 20 seconds.** (from `Retry-After`) |
| `unavailable` | **baton is read-only right now. Your change was not saved; try again in a moment.** |
| `legal-hold` | **Acme is under a legal hold, so this cannot be removed now.** |
| `device-revoked` | **This device was revoked.** |
| `membership-inactive` | **Your membership of Acme is not active.** |
| `expired-token` (device flow) | **This code expired. Run baton login again.** |
| `access-denied` (device flow) | **This sign-in was denied.** |
| `as-of-in-future` | **Pick a moment before now. baton cannot show what has not happened yet.** |
| `as-of-before-retention` | **baton keeps 13 months, so the oldest moment it can show is Nov 21, 2025, 10:42. Pick a later moment.** (from `oldest_as_of`) |
| `did_not_exist_as_of` (404) | **RS-ii8vx2k4m9pq did not exist as of Dec 15, 17:00. It was created on Dec 16 at 09:12.** (without `existed_from`: **This record does not exist as of Dec 15, 17:00, or you cannot see it.**) |
| `as-of-on-write` | **This screen shows a past moment, so nothing was changed. Go back to now to act.** (the console never sends one; the sentence covers a stale tab) |
| `session-not-eligible` | **That session cannot take these claims now: it ended or works in another project. Nothing changed; choose where the claims go again.** |
| `capability-missing` | **Ben Okafor's Claude Cowork agent cannot do writing, which this step needs. Pick a person or an agent that can.** (the console shows it only in copied-command help and the chat board) |
| Any other | **baton could not do this (`<type>`). Try again; if it keeps failing, copy the details for your admin.** with **Copy details** (the type, the status, the time and the request id, never a token) |

**Copy details** (`bt-copy-details`) is for the reader's admin, so it shows only beside the generic sentence: never
beside a sentence of the table above, and never when baton did not answer (offline or the network failed), where the
banner's own sentence says what to do.

- **Where:** on the failure's action line, right after **Try again** (or **Retry**), with the same weight: a quiet
  button inside one part of a page, a secondary button in a page's danger banner and in a dialog; never the primary,
  never amber, and it never moves **Try again** from its place. A failure the generic sentence covers shows in place
  with its sentence, never only in a toast, whose 6 seconds are too short to copy.
- **What it copies:** four lines, `type: <slug>`, `status: <code>`, `time: <ISO time in UTC>` and
  `request: <id>` when baton sent one; never a body, a token or a field's value.
- **After a press:** the button reads **Copied** for 2 seconds, then **Copy details** again, and the page's polite
  region says **Copied the details for your admin.**
- **When the browser refuses the clipboard:** the four lines show under the sentence in code type, selectable as one
  block, and the region says **Copying did not work here. Select the details and copy them.**
- A new failure starts again with **Copy details**, whatever the one before it showed.

## Responsive rules

| Width | Layout |
| --- | --- |
| 1440 and up | Sidebar open (240 px), 12 columns, content up to 1600 px; the side sheet (440 px) opens beside the content, which gives up its width |
| 1100 to 1439 | The same; split pages (Who does what, a work item, the overview) keep their span-8 and span-4 columns |
| 760 to 1099 | The 64 px rail with names in tooltips; 8 columns; span-8 and span-4 regions stack; the side sheet opens over the content as a modal |
| Below 760 | 4 columns and 16 px margins; the sidebar is a menu sheet; the header shows the 24 px baton symbol and caps the project switcher at 9.5 rem; page controls show their icons with their names for screen readers, and the primary action keeps its label; row lists use each list's phone template (by default the title and one value on the first line, every other value on its own line with its column name as a caption, `data-label`); sheets, dialogs and popovers take the full screen or the bottom of it; the work board scrolls one column at a time; targets 44 px (`--layout-target-touch`) |
| 320 px at 400% zoom | Everything reflows in one column with no horizontal scroll (WCAG 1.4.10); long keys wrap (`overflow-wrap: anywhere` in monospace) |

Live on a phone: one card per person, each session row stacks four lines: its agent with its last seen on the right,
what it does (**Fact check, step 6 of 8**; the step only as R16.24 says), its place, and its pills. Doing is never
dropped at any width: it is the answer to who works on which step. In use on a
phone: each source's tree full width, a part's holders and its last change on their own lines; a part opens its sheet.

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
| Past moments (1.3.1, 4.1.3) | The time control's banner is a named region announced once; actions are absent rather than disabled; **Back to now** returns focus to the `h1` |
| Timeouts (2.2.1) | Session expiry warning two minutes ahead with **Stay signed in** |
| Character shortcuts (2.1.4) | Off switch in the person menu; inactive in fields |
| Language and direction (3.1.1, EC-34) | `lang="en"` on the document; `dir="auto"` and `<bdi>` around authored text and names |
| Names and roles (4.1.2) | Every icon-only button has a name (**Close**, **Copy URL**); chips are text; dialogs have `aria-labelledby` their question |
| Screen reader check | VoiceOver and NVDA on the board, claims map, trace explorer, handoff and break flows (release gate) |

## For the Frontend engineer

`baton-ui` components, each with its states as inputs, shared with the MCP App:

| Component | Inputs | Notes |
| --- | --- | --- |
| `bt-state-chip` | `group`, `state` | Label, icon and border from tokens; the label text from i18n |
| `bt-claim-bar` | a `Claim`, `showHolder` | The pill (mode icon and pattern) and the text after it (mode, holder, lease or the handoff it is in, queue); the parked state; one button with the accessible name above |
| `bt-term` | the term's words, `hint`, `describedBy` | A native button with a dotted underline; the hint in the shared tip on hover, focus and press, Escape hides it, the hint as the term's description; 24 px target, 44 px on a phone, ring on the word ([Terms and value tips](#terms-and-value-tips)) |
| `bt-copy-details` | a failure: its problem, request id and time | **Copy details** beside the generic problem sentence only, **Copied** for 2 s, the lines to select when the clipboard refuses ([Errors](#errors-one-sentence-per-problem-type)) |
| `bt-day-control` | the view's `day`, the project's time zone, `GET /v1/meta`'s retention | Previous day, the day button and its popover, Next day; the Standup view's place for the time control |
| `bt-attribution` | an `Attribution` or `HolderSummary` | Every variant of the attribution table |
| `bt-authored-text` | an `AuthoredText`, `size` | Text nodes only, `dir="auto"`, fold after 6 lines |
| `bt-time` | a time, `relative` | Absolute plus relative, `<time>`, title with zone |
| `bt-command` | the command | Monospace block with Copy and its announcement |
| `bt-empty`, `bt-problem` | title, text, action; a problem detail | The copy of this document |
| `bt-live-announcer` | change counts | One polite region, at most every 10 s |
| `bt-reason-dialog` | question, consequences, min, and max, `stepUp` | The dialog shape of break, end, revoke, remove, merge, decline; with `stepUp`, the fresh sign-in panel and the restore after it |
| `bt-session-pick` | the reader's live sessions in the project, the carried claims and their waiters | **Give the claims to**, the outcome line and the parked text; shared by the inbox and the chat board |
| `bt-step-up` | the sign-in time, what to keep | The panel, `step_up=true` and the return to the same dialog with its fields |
| `bt-search-results` | the query, the results by kind | The header search panel and its states |
| `bt-time-control` | the screen's `as_of`, `GET /v1/meta`'s retention | The button, the popover with its fields, quick picks and refusals |
| `bt-as-of-banner` | the resolved position and time, the screen's noun | The shell row, `--layout-as-of`, the announcement, Back to now; with `asOf` set, every action slot renders the one-line replacement |
| `bt-claim-bar` (kinds) | a `Claim` of any `ResourceRef` kind | The pill text, the kind and **advisory** after the mode, the connector lease text, the possible overlap chip and the accessible names of [Claims of every kind](#claims-of-every-kind) |
| `bt-agent-line` | an `Agent` | **Can do … · runs on …**, and the compact board form |
| `bt-finding` | a finding result with its citations and latest fact check | The finding block and its fold |
| `bt-mark` | a computed mark and what it is on | The chip and the two sentences of the marks table |
| `bt-source-row` | a `Source` | Kind icon, name, kind and provider, address, one fact |
| `bt-run-view` | a `Run` with its steps, the reader, the reader's open approval request, `as_of` | The item's Run tab ([run-view.md](run-view.md)): the status line, the fold of closed steps, each open step with its `needs`, marks and checkpoint, the waits-for line per reader, the commands to copy, and the run controls (Start step n, Move step n, Carry into a session…); a step waiting for the reader's approval links to it in the inbox |
| `bt-definition-editor` | the kind, the version it starts from, its meta-schema | The JSON document field, the debounced check with problems by line, What changes and Who it affects, the review dialog |
| `bt-version-list` | a `SchemaVersionPage`, the counts by version | Versions newest first, digests with Copy, withdrawn versions with their fix, the Withdraw dialog (items or runs counted, with the fallback sentence while a count loads or fails) and its fresh sign-in |
| `bt-step-approval` | an approval request whose subject is a step, its marks, the approver's inputs, the evidence checks | The inbox detail of **Approval of a step**: marks first, the inputs line, the evidence checkboxes under **Approve against this evidence** and then Approve and Reject… with its consequence |
| `bt-page-tabs` | the pages of one record, the current one | The tabs under a page header (a project's pages, a plan's, the inbox's, Types and playbooks), `aria-current="page"`, counts as the count badge |
| `bt-row-list` | a column template (`cols`, `colsPhone`), rows | One template for the head and every row; the row's main link stretches over the row; arrows move between rows; values cut with the tooltip |
| `bt-tree` | parts with their depth, claims and last change | The claims map's and the trace's tree (ARIA tree): twisty, depth indent in `--space-6` steps, three columns |
| `bt-work-board` | a `Board` (columns, lanes, cells), the reader's rights | Column heads with WIP (**4 of 3** with the warning icon), lanes as disclosures, drag, Space and arrows, Move to; read-only for an archived project or a past moment |
| `bt-work-card` | a `BoardCard` and its `moves` | Title button, kind and source, notes for what is in the way, two chips, the responsible's mark and the due date; the id, priority and labels in its description |
| `bt-move-dialog` | the card, item or step; the people with their open work and away dates; the person chosen, if any; or the target column | **Give … to…** with **Who does it next** as option rows, the consequences after a choice (a polite live region), the reason, **Keep it with …** and **Give it to …**; or **Block …?** |
| `bt-connection-status` | the stream state, `as_of` | **Up to date**, **Reconnecting…**, **Offline** or **Paused** with its dot, never **Live** (D264); a caption line under the page answer below 760 px |
| `bt-connect-choices` | the reader's agents, the MCP URL | **Connect in your chats** and **Connect on a computer**, equal, in that order (D262), and the Connect an agent sheet with both option cards and each path's steps |
| `bt-assignee-picker` | people with their load and away dates, teams, agents with their person | The picker popover with search and three groups; `aria-pressed` on the chosen one |
| `bt-raci` | a role and who holds it | The RACI chip: R solid, A double, C dashed, I dotted |
| `bt-who-does-what` | a `PlanWork` | The plan's row list with steps under their item, the reader's action in the Responsible cell, the More menu, the unit sheet |
| `bt-distribute-dialog` | a `DistributionPreview` | The ways to choose, the preview list with Why, overrides, what stays as it is, the reason, Apply to N units, the stale banner |
| `bt-take-request` | a take request, the requester's load, the decider | The action card and the inbox sheet, Accept and Decline… with its reason |
| `bt-meter` | done and total | The thin bar with its words (**2 of 10 done**), `role="img"` with the words as its name |
| `bt-person-sheet` | a `TeamView` row, the reader's rights | Their agents with their load and live sessions, room, away dates; your own sheet with the fields you change |

The prototypes in [`prototypes/`](prototypes/) are static HTML on `brand/tokens.css` and `prototypes/proto.css`,
with `prototypes/proto.js` for the shell and the state switcher (`?as_of=<time or position>` for a past moment with
its banner, `?tc=open|future|old` for the time control's popover and its refusals, `?as=ben` for another reader,
`?state=`, `?theme=`, `?open=<dialog id>`, `?auth=old&stepup=1` for the fresh sign-in, and `?capture=1`, which lasts
for the tab so a walked journey keeps the prototype bar hidden). The module prototypes in `prototypes/modules/` add
`?place=all` (All projects, on Live, History and the reader's own pages), `?project=payments` (another project's
modules say they are not drawn), `?live=reconnecting|offline` for the connection status, and `?path=computer` on My
agents. They need no sign-in: open them from the file system or the static server. Serve the repository root (`python3 -m http.server --bind 127.0.0.1`) and open
`/docs/design/prototypes/index.html`. `prototypes/icons.js` inlines `brand/icons/sprite.svg` so the icons also show
from the file system; after a brand build, regenerate it with the one-line Node script in its header's place:
read the sprite, drop its comment, and write it as the argument of `document.currentScript.insertAdjacentHTML`.
The multipurpose screens are in `prototypes/item-research.html` (the research item, the deliverable, the Run sheet and
the past-moment states, and on Jan 7 the deliverable waiting for Lea's approval) and `prototypes/definitions.html` (types,
playbooks, the registry, the publish editor, withdrawing a playbook version and the fresh sign-in). Every screen opens
on EU fee launch; states named `pay…` show Payments. The work board, the work list and Who does what read one fixture,
`prototypes/fixture-work.js`, so the same items, people and agents appear on each. `prototypes/proto.css` has four
parts, in order: the base, the system (DESIGN.md), the parts every screen shares, and what each screen adds; there are
no screen styles from before the system.
The prototypes are a reference for layout, states and copy, not code to copy: build the real components in
`baton-ui`.

Icons come from `brand/icons/sprite.svg` (`<svg><use href="#i-lock"/></svg>`) or the single files; state icons are
named in `tokens.json` under each state, interface icons under `icons.ui`. Every string in this document is copy,
not placeholder: put them in the i18n catalog as written.

### The modules, in one step

The module restructure ([Information architecture](#information-architecture)) moves screens; it does not rebuild
them. Every page component keeps its reads, states and copy unless this section names a change. Build it in one
branch, in this order, so the console works after each step.

**1. Routes, and no redirects** (`console/projects/console/src/app/app.routes.ts`; D267). Rename the parameters to
`:org/:project` (the API key stays `org/project`, so `acme/eu-fee-launch`). The old routes go away with no redirect:
nothing was released, so no link outside the console uses them. Every internal link, the CLI's printed console URLs
and every test move to the new routes in the same branch.

| New route | Page component |
| --- | --- |
| `''` | redirect to `inbox` (the console's home, D248) |
| `inbox`, `inbox/:id` | `InboxPage` |
| `my-work` | `MyWorkPage` (a row list grouped by project, items and steps, from `listAssignments`; see [My work](#my-work)) |
| `my-agents` | `DevicesPage` with `scope: 'mine'` |
| `my-data` | `DataRequestsPage` with `scope: 'mine'` |
| `projects/:org/:project` | `ProjectOverviewPage` (tabs removed) |
| `projects/:org/:project/work`, `…/work/list` | `WorkPage`, `ItemsPage` |
| `projects/:org/:project/work/plans` | `PlansPage` |
| `projects/:org/:project/work/milestones` | `ProjectMilestonesPage` |
| `projects/:org/:project/live` | `BoardPage`, renamed `LivePage` |
| `projects/:org/:project/live/in-use` | `ClaimsMapPage`, renamed `InUsePage` |
| `projects/:org/:project/history` | `TraceExplorerPage`, renamed `HistoryPage`, with the results list as its home (`?from=` opens that trace) |
| `projects/:org/:project/settings` | `ProjectSettingsPage` (General) |
| `projects/:org/:project/settings/members` | `ProjectMembersPage` |
| `projects/:org/:project/settings/sources` | `ProjectSourcesPage` |
| `projects/:org/:project/settings/claim-rules` | `PolicyPage` (keeps its `canDeactivate`) |
| `projects/:org/:project/settings/lessons` | `LessonsPage`, opening on the waiting lessons, then the confirmed ones |
| `live`, `live/in-use`, `history` with the place All projects (D261) | the same pages with no project; Live lists one row per project |
| `org/people` | `MembersPage` |
| `org/teams`, `org/teams/:team` | `TeamsPage`, `TeamPage` |
| `org/devices` | `DevicesPage` with `scope: 'everyone'` |
| `org/data-requests` | `DataRequestsPage` with `scope: 'everyone'` |
| `org/work-types`, `org/work-types/playbooks`, `org/work-types/:key`, `org/work-types/playbooks/:namespace/:name` | `DefinitionsPage`, `DefinitionPage` |
| `items/:id`, `plans/:id…`, `confirm/:id`, `device`, `sign-in`, `choose-organization`, `step-up-done` | unchanged |

Page titles follow the names: **Live · EU fee launch · baton**, **History · EU fee launch · baton**, **Project
settings · EU fee launch · baton**, **People · Acme · baton**, **My agents · baton**.

**2. The place: one scope for the whole console** (`core/projects.ts`). Add a `Place` signal, `{kind: 'project', key}
| {kind: 'all'} | {kind: 'org'}`, set from the route at first navigation (and from the last place in storage before
it), and make every project page read it instead of the route parameters or the switcher. Filters stop carrying a
project (`?project=` on the board goes away). All projects offers Live and History only (D261): a route to Work with
the place All projects opens the reader's last project's Work.

**3. The sidebar** (`baton-ui/src/lib/sidebar/sidebar.ts`, `console/src/app/shell/nav.ts`). Replace `NavGroup[]`
with three inputs: `mine: NavItem[]` (Inbox with its count, My work, My agents), `place: {tile, name, sub, kind,
items: NavItem[]}` and `foot: NavItem`. The place block is a `<section>` with its accessible name, the place switcher
as its first child (the popover moves from `shell/project-switcher.ts` into it, with All projects, Acme organization
and New project), then the items. Remove the collapsible groups and their stored state. The rail shows your icons, a
divider, the tile button and the place icons. Render the block from the `Place` signal at first paint; the team line
fills in when it loads.

**4. The header** (`shell/shell.html`). Remove the project switcher; the lockup links to `/inbox`; the person menu
gains **Your data**. The connection status reads **Up to date**, **Reconnecting…**, **Offline** or **Paused** with a
dot, never **Live** and never the `radio` icon (D264); under 760 px it renders as one caption line after the page's
context line.

**5. The page header** (`baton-ui/src/lib/page-header`). Add the `trail` input (the place, and the module on an object
page), rendered above the `h1` as a `nav` named **Breadcrumbs** with an `ol` of ancestor links (or a plain scope
label where there is no ancestor page), and an `identity` slot for an object's identity line.
Every page passes its trail; a page in another place than the block's links to it with **Open in {place}**.

**6. Move and rename inside pages.** Live: drop the Needs you cards from `BoardPage` and add the row's wait note
(the session row's wait note after its pills: the text and the inbox item it links to); People and Parts held become the
two tabs of one header (`bt-page-tabs`), **People** and **In use** (D263); pills write a named resource's kind in words
(**Question: eu-fees-de**, D266). Work: one tab bar (Board, List, Plans, Milestones) over the four pages; the
work card's ⇄ button (with its **Give to…** tooltip), its sheet's **Give to…**, the **Move to…** menu's Give to group and
the plan row's **Reassign…** all open `bt-move-dialog` as **Give to…**, with the people to choose from inside it; a plan's
take request cards go (the row shows **Ana asks to take** with **Answer in your inbox**). Overview: remove its tabs,
**Who works on what** and **Where the work lives**; add the three answer cards. Project settings: one tab bar
(General, Members, Sources, Claim rules, Agent lessons) over the five pages. History: add the results list
from `listResults` (`GET /v1/results?project=…`, newest first) above the trace; a row
opens its trace with `GET /v1/trace?from=…`; its button is **Look up**. Inbox: a **Lessons to confirm** item under
Waiting for you for the project's contributors and maintainers only (D69), and the open count includes it. My
agents: **Connect in your chats** and **Connect on a computer**, two equal secondary buttons, each opening the
Connect an agent sheet on its own steps (D262). Overview: its buttons read **Open Work** and **Open Live**, and its
identity line **Owned by the Payments team · Maintained by Lea Park**; every count of sessions on screen says
**agents**.

**7. Shortcuts and copy** (`shell/shortcuts.ts`, the i18n catalog). `g i`, `g m`, `g o`, `g w`, `g l`, `g h`, `g s`,
`p`; remove `g b`, `g c`, `g t`. Rename the strings in the [Names](#names) table; keep every other string.

**8. Tests.** The end-to-end specs in `console/e2e/` go to the new routes; there are no redirect specs (D267). A spec
walks each of the three journeys in its budget: Inbox, Work, Give to… with Cara chosen; Inbox, the request, Hand it
over…; Inbox, My agents, Connect on a computer. `shell.spec.ts` checks the three zones, the place block's accessible
name, and that no group is inserted after first paint.

## Decisions taken in this design

Recorded with `dev crew ask --decision` in auto mode; the Product owner reviews them with the design.

| Decision | Taken | Why |
| --- | --- | --- |
| Comments and watching in the console's item view (D42) | Comment (with mentions), edit and delete one's own comment, and watch and unwatch | D26 puts comments, mentions and watchers in v1; R24.4 allows them on locked items; they are not item edits (R16.6 keeps those for the next release); without them a person would need the CLI to reply to a mention |
| A **Connect Claude** panel in My agents, under Connect in your chats (D41) | Steps, the MCP URL to copy, plan notes | R40: each member adds the connector to their own account; the console is where they find the URL |
| Trace explorer as an outline, not a node-link graph (D43) | Nested list with plain-word relations | Readable by screen readers and on phones; a graph view can come next release |
| Board sorted with the reader's own person first, then who is in someone's way, then by name (D526) | No activity sort | Principle 6 and R36.2: no ranking of people |
| Six console-only flows (D62) | The connector token, Lessons to confirm, the fresh sign-in, admin rights for a terminal, the history access reason, and Merge into a member | Each is the only way through for an action that accepted ADRs require (ADR 0023 to 0026) |
| Where accepted claims go (D63, D65, D66, D71) | **Give the claims to** with the latest coding session preselected; a chat can be picked, never preselected; with no coding session live the claims park for the next one | A chat cannot edit files and its claims end 10 minutes after its last call, so a breakfast accept in Claude would lose them before work starts |
| Imported lessons (D67, D70) | The importer's own arrive confirmed and are not listed; a merge confirms none | Lessons to confirm lists only what still reaches its author alone |
| A parked claim is its own claim state | `tokens.states.claims.parked`: `handshake`, violet dashed outline, no fill | It waits on a person, like requests and waiting claims, and has no token, so it is not filled like a granted claim |
| The time control's banner is a shell row, info-colored, with actions not rendered (C25, D101) | A full-width row under the header, `--layout-as-of`, `--info` colors; actions absent, one line in their place | The reader must never act on a past they mistake for now; absent actions keep the tab order honest, and info (not warning or amber) says it is a choice, not a problem |
| Part claims keep the one bar (C26, D102) | The pill names the document and the part; the kind and **advisory** follow the mode in words; no new icons per kind | One memorable element for every claim; kind icons in a 20 px pill would compete with the mode icon, which carries the state |
| Non-git sources are grouped by source, not a file tree (C31, D103) | A section per source with its own tree or list | Documents, datasets and questions have no common hierarchy; the source is what people recognize |
| The Run view's run controls (C28, D94, then D1122) | Steps as an ordered list with commands to copy; since D1122, **Start step n**, **Move step n** and **Carry into a session…** for the people the API lets act, and **Start a run…** on Work's header | D94 kept runs read-only; D1122 gives the person in the console the start, move and carry that AC-453 and AC-456 describe ([run-view.md](run-view.md#run-controls-d1122)) |
| The Run view is its item's Run tab (D421) | `/items/:id/run` and `/runs/:run`, replacing the 440 px sheet | A page has an address every entry point links to at a step, and the steps, needs, marks and checkpoints no longer fit 440 px ([run-view.md](run-view.md)) |
| The open step near the top (D422) | The closed steps before the first open one fold into one row; steps needing attention never fold | On an 8-step run the current step sat below the fold on a phone |
| A failed run in words, and Ended (D423) | A failed check and a change request read on their step; a run ended before its steps closed gets the state **Ended** with who and why | Neither a failed check nor a change request stops the run; a run ended early must not read Done |
| Result marks are their own token group (C27) | `tokens.states.marks`: source changed and input changed ochre, source missing red, all dashed | They need attention until a recheck clears them (dashed); a missing source failed the check (red) |
| Publishing types, templates, playbooks and kinds (D105, D106) | A JSON editor started from the current version, checked as typed against the meta-schema, with What changes and Who it affects in words before the review dialog | A form builder for every definition kind is a large build; the editor plus a computed change summary keeps the admin's task safe (they see the consequence before publishing) and follows the API one to one |
| Step approvals in the inbox (D115) | The inbox kind **Approval of a step** shows the marks first, the approver's inputs, then the evidence; the Run view and the deliverable link the approver there | The approver reads every mark before the button, in one place, whether the request came from a run, the item or a chat |
| A step approval on the chat board (D117) | One line in Needs you from `baton_inbox`, read every 60 seconds, with **Open it in your inbox** and the sentence to ask Claude; no Approve button on the board | `baton_board` carries no approvals in this revision; the inbox shows the marks and the evidence an approval needs |
| Fresh sign-in for definitions (D116, D128) | Publishing or withdrawing a type, template, kind or Acme playbook asks for a sign-in under 15 minutes old at the moment of the action; a maintainer's project playbook does not | They change what every new item and run in Acme follows; a project playbook stays inside one project, like its policy |
| Runs on a withdrawn playbook version (D114) | They keep running on it; the Withdraw dialog counts them | A maintainer fixing a wrong playbook must not stop work in flight |
| A work card shows what a glance needs (D166) | Title, kind and source, notes for what is in the way, at most two chips, the responsible's mark and the due date; the id, priority and labels in its description, tooltip and sheet | R57.5's fields all reach the reader; the card face stays one glance wide at 200 px |
| The work board opens on Ready to Done (D165) | Backlog and Canceled hidden, said in a line with Show columns; the columns a person shows are remembered per person and project and are in the URL (`columns=backlog,ready,…`), like the other filters | Five columns fit at 1440 px beside the sidebar; R57.2 lets a board hide columns; a shared link shows what its sender saw |
| Details in the side sheet, not a second pane (D167) | The inbox and the claims map are full-width lists; an item opens its sheet beside them; after an answer in the inbox's sheet, the sheet opens the next waiting item, and after the last one it closes with **Nothing else waits for you.** | DESIGN.md's three steps of disclosure; one layout for every list; a morning's inbox is answered in one pass |
| The claims map leads with the source | One card per source, its parts as a tree; never a branch first | baton serves any kind of work; the source is what people recognize (D103) |
| Load is counted in open work, never in days | **4 of 5** means open items and steps of what a person takes on at once (R59.5, R59.6) | The gallery's **3 of 5 days** read as time, which D21 and R36.1 keep to the person |
| Project pages are tabs of the project | Overview, Milestones, Members, Sources, Settings under the project's header; Policy stays in the sidebar | One place for what a lead manages, without five more sidebar items |
| Run and step states are their own token groups (C28) | `tokens.states.runs` and `tokens.states.steps`, with Unverified ochre dashed (`shield-question`) | A step that lost its session needs attention and has not been acted on yet |
| Seven modules, one job each (D244) | You (Inbox, My work, My agents), Overview, Work, Live, History, Project settings, Organization | The audit found four screens answering who works on what and two called Board; fewer modules with one home each answer that with structure, not text |
| Names by the reader's job (D245) | Live (with In use, D263), History, Claim rules, Agent lessons, My agents, Your data, Work types | A newcomer can say what each is for; claim, handoff and baton stay only where the module shows them |
| The organization is its own place (D246) | The place block swaps to Acme and the foot leads back to the project | Personal, project and organization scopes read apart by structure: your area on top, one framed place, the other place at the foot |
| Project addresses (D247) | `/projects/:org/:project/<module>`; the old `/p/:owner/:repo` routes go without redirects (D267) | The address says what it is and no longer reads as a repository; nothing was released, so no outside link uses the old ones |
| The console opens on the Inbox (D248) | `/` and the lockup lead to the Inbox | Everyone starts with what waits for them; a lead reaches Live in one click |
| Plans and milestones are views of Work, with one Give to (D249) | Board, List, Plans, Milestones under one header; Give to… on cards, items and steps | Giving a step to someone else takes two steps instead of four, with one dialog everywhere |
| The Inbox is the only list of what waits (D250) | No Needs you cards on Live or plans; a wait shows on its row | One complete list instead of three partial ones |
| All projects lists Live and History (D261) | The place block of All projects links Live and History only; Work across every project waits for the next release (F-iiafmb4wz6fk) | Live and History across Acme replace what the board and the trace did; no journey needs a board of every Acme item yet |
| Connect an agent, chats first (D262) | Two equal choices on My agents, **Connect in your chats** first and **Connect on a computer** second, each with its own steps | Most members connect Claude in their chats; a terminal command first makes the console read as a developer tool |
| In use (D263) | Live's second view is **In use** (**6 things in use in 4 sources**) | A lead in research or finance says a file is in use; Parts held needs the baton metaphor first |
| Up to date (D264) | The header's status reads **Up to date**, **Reconnecting…** or **Offline**; Live names only the module | One word, one meaning, as the module map did for Board |
| Journeys proven on the prototype (D265) | The three journeys walked in `VA-iiag7v3et67x` at 3 screens each against a budget of 3; the 14 findings verified on prototype captures | Evidence before the build; the walk changed Give to… (the choice in its dialog) and My agents (two buttons) |
| Plain words in pills (D266) | Kind first (**Question: eu-fees-de**), documents by name, code type only for git paths and commits | Keys in code type read as developer identifiers on the people's home screen |
| No redirects from old routes (D267) | Old routes go; every internal link and test moves to the new routes | Nothing was released, so no outside link uses them |
| One owner rule, one word for agents | **Owned by the Payments team · Maintained by Lea Park**; every count says **agents** | The Overview said Owned by Lea Park and Live said agent sessions; one rule everywhere |
| The Inbox's lessons request (D69) | **Confirm 3 agent lessons for EU fee launch** under Waiting for you, only for those who may confirm | It asks for an action, so it is not for your information; a viewer cannot answer it |
| Items and steps in My work (D480) | One row list per project, items and steps mixed in R57.15's order; a step row has its number in the kind tile and the caption **Step of EU fee benchmarks** | R57.15 orders rows by due date with items before steps at one date, so two groups would break that order; one column template lets a step and an item be compared at a glance |
| My work's context line (D481) | The total first, then the split: **4 open for you and Claude Cowork: 3 items and 1 step in 2 projects** | The total is the number a lead reads on the reader's row in People on this plan (R57.16), so the reader can match the two without adding |
| A pending step that may start (D482) | **Ready to start** under its chip, from the same field that names what it waits for | A step that waits says so (R57.15); one that does not wait is the most urgent thing the reader can do, and the structure should say it |
| A run step on a Live row (R16.24, D529, D531) | Only on the session that runs the step and whose agent, lane or person is its responsible, in the run's project: **Fact check, step 6 of 8**; a step no live session runs has no line | The run owner's row showed a step another agent ran, so Live and the Run view named different agents on step 6 |
| One agent, one name, one count (R46.9, D528, D530) | Every screen counts agents, each once, by its own label; a team page counts only agents in its projects: **Led by Lea Park; 4 people and 7 agents in its 3 projects** | My agents counted devices, Live counted rows, and Lea's chat agent had two names |
| Agents ordered by where they run (D538) | Live card rows and My agents groups put the chat agent first, then each computer; a computer with no agent keeps its group, counted as none | Most members work in their chats; the reader still needs the computer's row to rename or revoke it |
| People counts agents, not sessions (D539) | **Devices and agents** (**2 devices, 2 agents**) and **Working now** (agents with a live session) in place of a live sessions column | R46.9 counts agents everywhere; sessions stay in Live and the session sheet |
| Whom to ask beside the surfaces (D567, D568, R38.25) | A **Surfaces** section on Agents and devices: the three switches read-only with their terminal commands, and **Whom to ask** as three option cards with the sentence the agent gives, a reason dialog and the fresh sign-in; members read **Surfaces in Acme** on My agents | Admins decide what reaches a vendor where they cut agents off; members find in the console the admins the default sentence points to, and the console's own banner follows the same setting |
| Surfaces in Acme only while a surface is off (D571) | My agents shows the read-only section while at least one surface is off; with every surface on it does not render | With every surface on, nothing refuses the member's agent, so the section would answer a question no one has |
| One final period (D572) | The server adds the final period only when the trimmed contact ends in none of `.`, `!`, `?` or `…`; the stored text stays as written; the hint reads **baton ends the sentence for you.**, and the preview and the banner follow the same rule | An admin who writes **the IT service desk.** gets one period, not two, and does not need to know the rule to write the text |
| A day's standup lives in History (D930) | History's second view, **Results \| Standup**, with a day control that opens on the previous weekday; one card per person in name order; no primary action; **Copy as Markdown** | A standup is a day that has happened, read per person: Live shows only now, Work who is responsible, Overview lists no people; History already holds the project's past and its time control |
| Sub-agents on Live (D932) | One line per live sub-agent under its session row, three at most, then **and N more sub-agents**; the row's step rule and the agent count stay | AC-469 and R1.4: a lead sees what a session does besides its own turn without opening each sheet, and one session still counts as one agent |
| Which notice link leads (D933) | Primary for notices about a handoff and for those baton keeps until their work is done; quiet everywhere else | Amber marks the reader's next step; a fact after the event needs none, and a sheet whose only action is a quiet link reads as finished |
| In use's context line names the holder and the time (D931) | **Cara’s claim lapses at 10:43; Ben waits for 3 Fees by country**; the count only when nothing needs the reader | The path and the count cost the room the lapse time needs beside an open sheet; the tree's row pairs the time with its part, and the tab's badge gives the count |

See also: [the MCP App board](mcp-app.md), [the prototypes](prototypes/index.html), [the brand guide](../../brand/README.md), [the MCP App contract](../../contracts/mcp-app.md).
