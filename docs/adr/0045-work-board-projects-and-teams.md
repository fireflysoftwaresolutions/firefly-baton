# ADR 0045: The work board, project management, and teams with capacity and availability

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** Software architect (The Architect), with the Security engineer (The Keymaker) on rights and
  personal data; approval: the tech lead (Morpheus). Asked by the developer through the tech lead ("a board view like
  Jira would help; and have project and team management"), the Business analyst's requirements v11 (OQ-92 to OQ-94,
  OQ-96, OQ-97, OQ-99 to OQ-101, OQ-103) and the Product owner's review 5 (H1, H5)
- **Applies:** D140 to D146, D148, D150, D152, D158, R2.8 to R2.11, R16.15, R21.1, R31.6 to R31.8, R46.8, R57, R58,
  R59
- **Related:** [ADR 0044](0044-plans-decide-who-does-what.md) (the assignment rule, agents' rights, distribution)

## Context

The contract has a live board of sessions and claims (`baton_board`, the MCP App), but no board of work: `listItems`
filters by an `assignee` member only, has no plan, milestone, team, agent or accountable filter, no rank and no
counts per column (OQ-93). D141 moves the work board with its moves into v1 (OQ-94), and review 5 keeps its moves to
state and assignment (H5). A project's milestone is one string (OQ-99); due dates have no time zone, so overdue
depends on who computes it (OQ-100); members and agents have no capacity or away periods (OQ-101); archiving refuses
nothing (OQ-103); a team's rename and membership rights are not the ones D143 decides (OQ-92); and a person's load
is personal data that D152 limits (OQ-96).

Checked against the contract on 2026-12-21: `createProject` already names an admin or a lead of the owning team,
`updateProject` and `archiveProject` a maintainer, and `addTeamMember` and `removeTeamMember` already take an admin
with the admin scope or a lead in the console (ADR 0042). What remains of OQ-92 is `updateTeam` (admin only), the
missing agent rule, and the reason and the handoff of a removal.

**Forces.**

- Requirements: R57 (columns are states, never more; lanes; filters in the address; WIP limits that warn; moves are
  the item's transitions and assignment changes; a shared rank; live within 1 second; 1,000 open cards, the first 50
  per column in 1 second at p95), R58 (leads create projects; maintainers own settings; archive refused with work in
  flight; milestones; the project's time zone), R59 (leads manage membership in the console; a team keeps a lead;
  capacity, load, away periods with their visibility), H5 (lanes by plan, milestone or priority only group).
- Constraints: ADR 0044's assignment rule and `person-required`; v1 additive; reads with `as_of` and their position;
  the tenant policy, under which only btree equality and order serve an index (data-model.md); free text in `texts`.
- Quality attributes: the board is a view of baton's own items and their state machine, never a workflow engine or
  an issue tracker (OQ-97); one read gives a whole board; privacy by default for load and away periods.
- Must not change: the work item state machine and its rules, R36's per-person figures (no measured time for
  anyone else), the console-only rule for privileged writes (ADR 0042, ADR 0043).

## Decision

1. **The board is one read (OQ-93).** `getBoard` (`GET /v1/board`) takes exactly one scope (`project`, `initiative`,
   `plan_board`, `team` or `mine`; `plan` is a filter), a grouping (`by`: none, person, agent, team, plan, milestone, priority) and the R57.4
   filters (`plan`, `milestone`, `type`, `label`, `priority`, `bucket`, `responsible` as a member, an agent, a team,
   `me` or `unassigned`, `accountable`, `overdue`, `due_within_days`, `blocked`, `q`), plus `columns` to hide,
   `done_days` (1 to 90, default 14) and `per_cell` (default 50, at most 100). It answers `Board`: the columns in
   state order with their counts and WIP limits, the lanes in R57.3's order with their cells, and each cell's first
   cards with a cursor; `listBoardCards` (`GET /v1/board/cards`) pages one cell with the same filters. A card
   (`BoardCard`) is a projection of an item: id, title, type, the responsible as `AssigneeRef` (the person first),
   the lock holder when another, priority, due date with `overdue`, blocked with its blocker, milestone, up to three
   labels and the count of the rest, the run's steps done of counted, R44's marks, the moves the reader may make
   (`moves`: the events with their target state, the lanes), and `take_requested`. Counts and cards include only
   items the reader may see. A board of an archived project, or as of a past moment, answers `read_only` with its
   reason and offers no move. Filters and grouping are query parameters, so a board's address is shareable. The
   MCP tool `baton_work_board` reads it; `baton_board` stays the live board (R57.11).
2. **A move is one operation (R57.7, H5).** `moveItem` (`POST /v1/items/{itemId}:move`) carries an item event
   (`event`, with its reason when the event needs one), a new responsible (`responsible`, an `AssigneeWrite` or
   `null`), a position (`after` or `before` another item of the column), the board it is made on (for its WIP
   limits) and `base_version`. The event runs the item's transition with the same rules as `transitionItem`; the
   responsible runs ADR 0044's assignment rule (a reason when it replaces someone); both or neither apply. A move
   into the mover's own lane that the rule does not allow opens a take request instead and answers `take_requested`
   (R57.7). Lanes by plan, milestone or priority only group cards: a move names no plan, milestone or priority in v1
   (H5). A position-only move changes the shared rank (D150): `work_items.board_rank`, a fractional key the server
   computes between the neighbors, journaled `item.reranked` with no reason and no version change. The answer
   `MoveResult` has the item, its card, a take request when one opened, and `warnings`.
3. **WIP limits warn (D140).** `putBoardLimits` (`PUT /v1/board/limits`) sets a limit of 1 to 999 per column, and
   optionally per lane, for one board: a project's (its maintainers), a plan's (its owner) or a team's (its leads);
   never an agent. A move into a column at or over its limit moves the card, answers the warning "In progress is
   over its limit of 3.", and `item.transitioned` records `wip: {limit: 3, count: 4}`.
4. **Milestones are records of a project (D142, OQ-99).** `milestones` (`mst_`): a name of 1 to 100 characters
   unique in the project after NFC normalization, an optional due date, a description in `texts`, states open, done,
   canceled. `listMilestones` and `createMilestone` under the project, `updateMilestone` and `transitionMilestone`
   (close, cancel, reopen; a reason that names the open items when closing with open items, and for cancel and
   reopen). Items and plans name at most one (`milestone`). `Milestone` answers its items done of total, open items by
   state and overdue items. `Project.next_milestone` is the next open one by due date, then name; `Project.milestone`
   keeps its meaning for v1 clients as that milestone's name, and `ProjectUpdate.milestone`, now deprecated, finds the
   open milestone of that name or creates it (as the devkit import does).
5. **Project settings and the project's time zone (D144, D148, OQ-100).** `Project` gains `time_zone` (an IANA name,
   null for the organization's, which `Organization.time_zone` gives, else UTC), `default_item_type`,
   `open_to_take_default`, `archived` (when, by whom, why) and `team_leads`. A due date is a calendar date that falls
   due at 00:00 of the next day in the project's time zone; the server computes `overdue`, and `listItems?overdue`
   means exactly that. Settings change only by maintainers and admins, each journaled with the previous value; a
   visibility change from organization to team needs a reason. Agents never change settings (`person-required`).
6. **Archiving and moving a project (D145, R58.3, OQ-103).** `archiveProject` and `unarchiveProject` take a reason
   of 10 to 500 characters (422 `reason-required`); archiving answers 409 `work-in-flight` with `blocking` (its held
   claims, item locks and running or blocked runs) and changes nothing. Once archived, its open take requests and
   pending handoffs are withdrawn with the reason; unarchive returns it to the status it had. `previewProjectMove`
   (`GET /v1/projects/{projectId}:move-preview?team=`) lists the open work of each person who will hold no role
   (`WorkToHandOver`), and `updateProject` with `team` needs an admin or a lead of both teams, a reason and `work_to`,
   the member who takes that work as one handoff.
7. **Teams and their leads (D143, D146, R59, OQ-92).** `TeamCreate.leads` (default: the creating admin); a team
   keeps at least one lead (409 `last-lead`, "Research needs at least one lead."). `updateTeam` takes scopes
   `[read]`: an admin with the admin scope renames or archives; a lead renames from the console session. Archiving
   a team that owns a project that is not archived answers 409 `work-in-flight` naming the projects.
   `removeTeamMember` takes a reason of 10 to 500 characters and `work_to`; `previewTeamMemberRemoval` lists the
   member's open work in the team's projects where they will hold no role, and the removal moves it as one handoff.
   The removal also reassigns the steps the member holds in other people's runs to the receiver and withdraws the
   member's open take requests (D190, amended 2026-12-21); a deactivation does the same in every project.
8. **Capacity, capabilities and load (D152, D158, H1, OQ-96, OQ-101).** `Member.capacity` (1 to 50, default 5) and
   `Agent.capacity` (1 to 20, default 3). `setMemberWork` (`PUT /v1/members/{memberId}/work-profile`) sets a
   person's capacity and capabilities: the person from the console or the device CLI, or for capacity a lead of a
   team they share, who is told; never an agent token. `AgentUpdate.capacity` is the agent's person's only: a
   session or connector token answers 403 `person-required` for it (F11). People's capabilities use the agents'
   vocabulary and live in `member_capabilities`. Load is computed when read, never stored: open items and steps
   for which the person or one of their agents is responsible, with their remaining estimates, counting only
   projects the reader may see (`Load`). It appears in the team view, Who does what, take requests and distribution
   previews; no list is ordered by it, and it never includes measured time (R36.1, R36.2).
9. **Availability (D152, R59.7).** `listAwayPeriods`, `addAwayPeriod`, `removeAwayPeriod` under
   `/v1/members/{memberId}/away-periods`: dates in the person's time zone, up to one year ahead, at most 20 future
   periods, a note of up to 200 characters in `texts`. Only the person (console or device CLI) and an admin write
   them. `Member.availability` answers away now and until when, and the next period, only to readers who share a team
   or a project with the person; the note only to the person and the leads of their teams. Journal entries carry the
   period's id and dates, never the note.
10. **The team view and the project overview (R31.6, R31.7).** `reportTeam` (`GET /v1/reports/team?team=`) and
    `reportProjectOverview` (`GET /v1/reports/project-overview?project=`) answer `TeamView` and `ProjectOverview`, as
    JSON or Markdown, with `as_of`. Team view rows are in name order, with each person's agents (host kind, label,
    surfaces, capabilities, capacity, live sessions with device and surface), availability, capacity and load (shown as
    3 of 5), and what they and their agents work on now. MCP reads them with `baton_team_view` and
    `baton_project_overview`.

## Options considered

| Decision | Option | Trade-off | Verdict |
| --- | --- | --- | --- |
| The board read | A. `getBoard` with columns, lanes, cells and counts | One call per board; counts and WIP from the server; meets R57.12 with an index per scope | **Chosen** |
| | B. `listItems` with `group_by` | One list cannot carry counts per column and lane or the WIP state; the console would page seven times | Rejected |
| | C. The console builds it from `listItems` | Counts would need the whole board; 1,000 cards over the wire | Rejected |
| A move | A. `moveItem`: event, responsible and position as one change | The whole move applies or nothing (EC-100); one journal entry per part | **Chosen** |
| | B. The console calls `transitionItem` and `assignItem` | Two calls; the first can apply while the second is refused | Rejected |
| Card order | A. A fractional text key per item, `COLLATE "C"` | A reorder writes one row; a btree index orders it | **Chosen** |
| | B. Integer positions | A reorder renumbers the column | Rejected |
| | C. A per-reader order | Two people disagree on what is next (D150) | Rejected |
| WIP limits | A. Rows per board scope and column | One table for project, plan and team boards, with real foreign keys | **Chosen** |
| | B. JSON in each settings record | Three shapes and no history per column | Rejected |
| Milestones | A. Records with states; the old field shows the next one | Plans and items count against them; v1 clients keep reading a name | **Chosen** (D142) |
| | B. Keep the string | Nothing to count or plan against | Rejected |
| Due dates | A. The project's time zone, else the organization's, else UTC | One answer for every reader (D148) | **Chosen** |
| | B. UTC | Wrong for most teams | Rejected |
| | C. The reader's time zone | Two answers for one item | Rejected |
| Load | A. Computed at read time over visible projects | Nothing personal stored; nothing hidden revealed | **Chosen** (D152) |
| | B. A stored counter per person | Fast, but a figure about a person in a table and the history, visible to whoever reads the table | Rejected |
| Removing a team member | A. A reason and `work_to` on `removeTeamMember`, with a preview read | One operation; nothing left with someone who cannot see it | **Chosen** (D146) |
| | B. Remove, then flag orphaned work | Work sits unseen until someone notices | Rejected by D146 |

## Threats

Modeled with the Security engineer's rules (2026-12-21) and confirmed by the tech lead (M846) while the Security
engineer had no live lane; the security review step re-reads this record before the release.

| Entry point | Threat (STRIDE) | Mitigation |
| --- | --- | --- |
| `getBoard`, `listBoardCards`, `reportTeam`, `reportProjectOverview` | Information disclosure: counts, cards or load from projects the reader may not see | Every count and card filtered by the reader's visibility; a team board counts only visible items; load over visible projects only (EC-110) |
| `getBoard` | Denial of service: very large boards | 50 cards per cell (at most 100), counts from index-only scans, the read rate limits; NFR-17 load test |
| `moveItem` | Elevation: an agent moves another person's card | ADR 0044's rule; 403 `person-required`; no chat path for moves |
| `moveItem` | Tampering: a stale card moved over a newer change | `base_version` (412 with the current card); a position-only move recomputes the key between the current neighbors |
| `putBoardLimits` | Tampering: an agent hides overload by raising a limit | Maintainers, plan owners and leads only, never an agent token; limits only warn |
| `createProject`, `updateProject`, `archiveProject`, milestones | Elevation through an agent-held token | Leads and maintainers only, never an agent token (`person-required`); team moves need both teams' lead or an admin |
| `archiveProject` | Denial of service to people mid-work | 409 `work-in-flight` while claims, locks or running runs remain |
| `addTeamMember`, `removeTeamMember`, `updateTeam` | Elevation: an agent adds people to a team and so to its projects | Admin scope, or a lead in the console with a sign-in under 15 minutes for membership (D143); never an agent token |
| `removeTeamMember` | Repudiation and lost work | A reason; the open work moves as one journaled handoff to the named member |
| `setMemberWork`, `updateAgent.capacity` | Elevation: an agent raises capacity or lists capabilities to attract work | The person only (F11); a lead sets capacity, never capabilities; journaled |
| Away periods | Information disclosure: absences and their reasons | Dates only to people who share a team or project; the note only to the person and their leads, in `texts`, erased on erasure; entries carry dates and ids |
| Load | Information disclosure and profiling (D21) | Computed, never stored; no ranking; no measured time; the processing notice names load, capacity and away dates (NFR-11) |

## Consequences

- The console's board, a plan's board, a team's board and "My work" are one read with different scopes; the CLI's
  `baton board` and `baton_work_board` give the same cards.
- A move is atomic, so the board never shows half a move; a WIP limit never refuses one.
- v1 clients keep `Project.milestone` as a name; new clients use `next_milestone` and the milestone operations.
- Archiving needs work to be finished or handed over first; removing a member hands over their work.
- Load is computed per read: the hot query counts open items and steps per responsible with their indexes.
- The server's contract test sees `updateTeam` with `[read]` instead of `[admin]`: the controller follows.
- To revisit: lane moves by plan, milestone or priority with field editing (next release, `F-ii8j6zpnwibn`); steps
  as cards (W11); sub-columns (W12); a team setting that lets members create projects (O1).

## Plan of work

| Owner | Work | Contract |
| --- | --- | --- |
| Senior engineer (Neo) | `getBoard`, `listBoardCards`, `moveItem` with the rank, `putBoardLimits`; `listItems`' new filters; milestones; project settings, time zone and overdue, archive and unarchive with their 409, the project move and its preview; `reportProjectOverview` | openapi.yaml, events.md |
| Security engineer (The Keymaker) | Teams: leads, `updateTeam`, `removeTeamMember` with its preview and handoff, `last-lead`; `setMemberWork`, `AgentUpdate.capacity`; away periods with their visibility; `reportTeam`; load visibility; the processing notice (NFR-11) | openapi.yaml, events.md |
| Database engineer (Dozer) | `milestones`, `board_wip_limits`, `member_away_periods`, `member_capabilities`; the new columns of `projects`, `organizations`, `members`, `agents`, `work_items`, `plans`; the board, load and milestone indexes; history tracking of the new tables | data-model.md |
| AI engineer (Rama-Kandra) | `baton_work_board`, `baton_board_move`, `baton_team_view`, `baton_project_overview` | mcp-tools.json |
| DevEx engineer (Kid) | `baton board`, `baton board move`, `baton board limits`, `baton project`, `baton milestone`, `baton team`, `baton me away`, `baton me capacity` | hooks.md |
| Frontend engineer (Trinity) | The board (drag with the Move to menu and keyboard moves, live updates, read-only states), project settings, milestones, members, Teams, the team view, my capacity and away periods | openapi.yaml |
| UX designer (Sati) | Board, team view and project overview screens; the words for WIP warnings, away and load | ADR 0045 |

> **Amended by [ADR 0047](0047-places-person-confirmations-and-chain-breaks.md)** (2026-12-21): decision 8's `setMemberWork` requires the member's version (428 without it) and, from the device CLI, a person confirmation (D169), as do decision 9's away period writes; `listAwayPeriods` gives admins the dates without the note.
>
> **Amended by [ADR 0048](0048-viewers-and-revoking-a-grant.md)** (2026-12-22): decision 1's `read_only_reason` `viewer` now also covers explicit viewers (a viewer grant, a team viewer); decision 7's teams gain the viewer role, which never takes team work, receives the team's handoffs or counts as a distribution candidate, and a change to viewer moves open work as a removal does (D200); a project grant's revoke hands its work over the same way (D201).
