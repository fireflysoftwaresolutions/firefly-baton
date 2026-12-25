# ADR 0058: Accounting reads take one calendar month, and a month's estimates are final before they carry numbers

- **Status:** Accepted
- **Date:** 2026-12-25
- **Deciders:** Software architect (The Architect); approval: the tech lead (Morpheus). The Security engineer (The
  Keymaker) wrote the rule (C-SN-07, C-SN-08); the Backend engineer (Tank) builds it, and the Frontend engineer
  (Trinity) moves the console's reads to it
- **Applies:** D986; C-SN-07, C-SN-08; AB-100, AB-101, AB-102, AB-103; TM-39; OQ-171, OQ-172; R36.2, R36.8; D1019 (a
  day's time waits for the replay bound); D1048 (a time report's numbers are decided over its cells); D1060 (a read
  narrower than a cell numbers only whole cells); D1063 (the reader counts among the 3); D1066 (an estimates row
  numbers only whole cells); D1078 (reads over all time start at the first retained month); D1081 (an item's spent
  time numbers only whole cells); D1083 (an estimates row reaches no month retention began removing); D1084 (the
  cell decisions run off the event loop); D1087 (a row without steps counts from its first run's start); D1121
  (groups of agent kind); D1135 (a project export holds its estimates rows)
- **Amends:** the parameters of `accountingTime`, `accountingEstimates` and `accountingExport`, a breaking change made
  before v1 is released; what a work item's `spent_minutes` counts
- **Amended:** 2026-12-25, point 9 (D1121, D1135): `accountingTime` groups by agent kind, and `accountingExport`'s
  rows hold the month's total, its agent kinds and, for a project, its estimates rows (R36.2, R36.6, R36.7, AC-129,
  AC-130)

## Context

The threat model's "Accounting figures by difference" shows that the accounting reads let a reader learn one
person's time without reading it: two estimates reports over periods that differ by one finished step, one report
read before and after a step finishes, a time report's total minus its shown groups, and two time reports whose
periods overlap. The 3-person minimum of R36.2 held inside each answer, never between answers. Each read took any
`from` and `to`, to the second, and a kind of work's estimate row was its last 20 samples, a window that moves with
every finished step.

## Decision

1. **One partition: the calendar month.** The three reads take `month=YYYY-MM`, required, in the organization's time
   zone. `from`, `to` and `tz` answer 422 validation, and `group_by=week` too, since weeks do not nest in months.
   A month past retention answers 422 validation at `/month`: one that starts before the organization's retention
   cutoff, or less than an active interval's 5-minute tail after it, since retention removes its activity one ended
   session at a time and two reads a day apart would differ by one person's time. The cutoff is the furthest of now
   less `retention_months` (none while a legal hold stops removal) and the furthest cutoff retention has applied,
   which the server keeps per organization and never lowers, so lengthening the retention or setting a hold after
   retention began removing a month never brings that month back without the sessions already removed. A read over
   all time starts at the first month these reads answer (D1078): an item's spent time (point 7) never counts a month
   retention began removing.
2. **Estimates: final months, canonical rows, fixed blocks.** A month's rows are the steps and runs whose first close
   falls in it, their items, and one row per kind of work, built once per project and month; filters select rows of
   that set and never rebuild one. A kind of work's row is its last complete block of 20 samples, blocks fixed from
   the kind's first sample in the project. A run is a sample at its end, and a step of a done run at its first close,
   or at its run's end when that is later: a step whose run ends after its month is final joins the month the run
   ends, and never changes or renumbers a final month's block. A kind's row appears only in a month where work of
   that kind closed: a step sampled in the month its run ends counts toward its kind's blocks there, but adds no
   row when that month has no other work of its kind (D1041). Rows carry numbers only once the month is final: ended,
   and 7 days past, the longest replay the server accepts for activity (the outage buffer's limit, R8.12, D643;
   OQ-172). A row whose work spans months carries numbers only when each month's part is empty, the reader's own, or
   covers at least 3 people.
3. **Time: ended days, in cells no shown number can be subtracted from.** The time report and the export cover the
   month through its last ended day. The month's time falls in cells, one per day, item, project and kind of work in
   the organization's time zone: the finest parts the groupings share. A cell may be shown when it is empty, the
   reader's own, or covers at least 3 people. The total, and a group of any grouping (day, item, project, kind of
   work), carries a number only when every cell it covers may be shown, and is otherwise withheld with suppressed
   "fewer than 3 people" and the reader's own share (D1048). No shown number then holds a withheld cell's time, and
   no difference of shown numbers gives it: not the total minus its shown groups, not a shown day minus a shown item of
   one export (AB-102), not two reports that group the month differently, and, since cells are days, not one day's
   read of the current month minus the day before. An ended day counts others' time only once 7 days have passed
   after its end, in the organization's time zone, the same replay bound as the estimates (D1019): a younger day is
   a group of the reader's own time with suppressed "the day is not final", and the total and the other groups count
   only the reader's own time of it.
4. **A run's calibration uses fixed blocks too (OQ-171).** `Run.calibration` takes the last complete block of 20, never
   a sliding last 20, so two run starts cannot be subtracted. Its samples are not the estimates report's: a run start
   counts the done runs of the project and kind of work that have an estimate and actual minutes, numbered by their
   close, while the estimates report counts the kind's steps and runs (point 2). Both use fixed blocks of 20, of
   different sample sets.
5. **A read narrower than a cell numbers only whole cells (D1060).** A project and an item are unions of whole cells,
   and the reader's own time is always theirs. A team, a step, a run, an activity, an agent, a session, or another
   member covers only part of a cell: some of its people or some of its steps. Such a read numbers a cell's part only
   when the part holds no one's time but the reader's, or when the part may be shown and the rest of its cell
   (everyone's time in the same day, item, project and kind of work, outside the scope) holds no one's time but the
   reader's. Any other part is decided as a cell that may not be shown: every group and the total that cover it are
   withheld, with suppressed "fewer than 3 people" and the reader's own share, and so is any group or total over fewer
   than 3 people that the reader is not alone in. Every number of every time report and export is then made of whole
   cells that may be shown and the reader's own time, so no shown number of one read, less a shown number of another
   read of the month, gives less than a whole cell: not a team or a step less its project, not two teams that share
   people, not a run less one of its steps, and not two reads of one team before and after its membership changes
   (AB-103). The reader counts among the 3 people of R36.2 (D21, D1063): a reader in a cell of 3 people learns the
   other two people's sum, never one person's time.
6. **An estimates row numbers only whole cells too (D1066).** A step, run, item or kind of work row is a part of the
   time report's cells of the months its time falls in: its steps, or its item, up to its close. Besides point 2's
   rules, a row carries a number only when, in each of those cells, its part holds no one's time but the reader's,
   or may be shown with the rest of the cell holding no one's time but the reader's, the rule of point 5. The rest
   includes the time of the row's own steps after its close. Otherwise the row is withheld with suppressed "fewer
   than 3 people" and the reader's own share, and `numbered_rows` reads it as a row without a number. A numbered
   row is then made of whole cells that may be shown and the reader's own time, as every number of the time report,
   so no row less a time report group of its months, or less another row, gives less than a whole cell (AB-104).

7. **An item's spent time numbers only whole cells too (D1081).** A work item's `spent_minutes` is the time of its
   cells, from the first month the accounting reads answer (point 1) up to now, that may be shown, counting others'
   time only on days the 7-day replay bound has passed (point 3), plus the reader's own time in every cell, a younger
   day and a cell that may not be shown included. A cell is the time report's: one day of the organization's time
   zone, the item, its project and one kind of work; it may be shown when it holds no one's time but the reader's or
   covers at least 3 people, the reader among them (D1063). It is null when the item has time and none of it is the
   reader's or in a cell that may be shown. Every value is then made of whole cells that may be shown and the
   reader's own time, as every number of the time report: two reads days apart differ only by cells that became
   final and may be shown, by the reader's own time, or by whole months the retention cutoff passed, never by a
   withheld cell, and no value less a time report group, or less another item's value, gives less than a whole cell.
   A running total numbered once 3 people had ever worked the item did not hold: two reads days apart went from 60 to
   107 minutes, and the 47 between them were one person's time alone on the item on November 3, which the time
   report withholds.

8. **An estimates row reaches no month retention began removing (D1083, D1087).** A row's time counts from the first
   month the accounting reads answer (point 1), and no time of a run's steps precedes the run's start. A step, run or
   item row whose run started before that month (an item's earliest run), and a kind of work's row when the run of
   any sample of its block did, may hold time retention is removing one ended session at a time: it carries no
   number and no share of the reader's, which would shrink too, and its suppressed reason is "past retention" in a
   final month as in any other. A row without steps, an item whose runs recorded none, counts the item's time from its first
   run's start up to its close, so it holds no time before its runs either. Blocks stay numbered from the kind's
   first sample (point 2): retention passing a block's oldest sample withholds the row and never renumbers a block.
   Two reads of a month then differ by no session retention removed: a row keeps its figures until the first
   answered month passes its runs' start, and answers "past retention" from then on. Read from 2000, as before, the
   research row of a month 2 months back read 50 minutes, then 20 once retention ran with 3 months kept.

9. **A group of agent kind numbers only where every kind's part of each cell may be shown (amended 2026-12-25,
   D1121).** R36.2 and AC-129 ask for a project's and a team's totals per agent kind. A span's agent kind is the
   `host_kind` of its session's agent (`claude-code`, `codex`, `claude-agent-sdk`, `openai-agents-sdk`, `direct`,
   `unknown` or `mcp:<host>`; `none` for an agent the directory does not find). An agent kind keys no cell: the
   kinds split each cell into parts that never overlap, and never move, since an agent's host kind is fixed when it
   registers and no agent is removed while its intervals exist. A group of agent kind carries a number only when it
   covers at least 3 people or the reader alone and, in every cell it touches, the scope's part may be shown (points
   3 and 5) and so may every kind's part of that cell, not only its own: each is empty, the reader's own, or covers
   at least 3 people, the reader among them (D1063). Otherwise it has suppressed "fewer than 3 people" and the
   reader's own share. The total and the groups of day, item, project, and kind of work stay decided over whole cells
   by point 3, whatever the kinds decide. Every shown number is then a sum of whole cells that may be shown, of kind
   parts that may each be shown, and of the reader's own time: a cell with a kind part that may not be shown counts
   only in numbers that hold it whole. Neither the total less the shown kinds, nor a day less them, nor a team's
   kind less its project's, then gives one kind's part of fewer than 3 people. Ana, Ben, and Cara worked one cell with
   Claude Code, and Ana alone with Codex: Lea, a lead, reads the cell's total of 3 people and neither kind's group,
   since the total less Claude Code's would be Ana's 45 Codex minutes; Ana reads both, the Codex part being her own.

   The Security engineer set two conditions for this rule, and tests hold both. First, the total and every other
   grouping stay decided over the cells they cover, so a project's total carries a number only when every cell it
   covers may be shown: otherwise, with one kind withheld, the total less the shown kind would be the withheld kind's
   whole time. `test_others_time_in_a_cell_that_may_not_be_shown_never_moves_a_number` (with the example of Codex
   alone in a cell of 2 people beside Claude Code in a cell of 3) and
   `test_an_agent_kinds_total_is_withheld_where_another_kind_shares_a_cell_with_fewer_than_three_people` check it.
   Second, the rule checks every kind's part of each touched cell for a narrowed read too, a team, step, run or
   activity against its project's cell (AB-103):
   `test_a_teams_agent_kind_total_is_withheld_where_someone_outside_the_team_worked_in_its_cell` and
   `test_who_did_others_stretches_and_which_lie_inside_a_scope_never_moves_a_scoped_number` check it, and
   `test_others_time_in_a_cell_whose_agent_kinds_may_not_each_be_shown_never_moves_an_agent_kinds_number` shows that
   others' time in a cell with such a part never moves a kind's number.

   The export (R36.6, AC-130) holds what the accounting view shows the reader for the month, each row with the
   figures and suppressed reason of the same decision: a row of the total, keyed by the month, then each day, item
   and agent kind. A project's export then holds `accountingEstimates`' rows of the project and month, keyed by
   their `ref`, in that report's order and decided by the same function at the same database time (D1135), so the
   CSV of R36.7 stays one table of the same rows; a member's or a team's export holds no estimates rows, since the
   estimates report selects by project.

## Options considered

| Option | Gains | Costs | Verdict |
| --- | --- | --- | --- |
| **A. One calendar month, final figures, fixed blocks (chosen)** | Closes every difference the threat model found; one rule for three reads | A month's estimates wait 7 days after it ends; a week view is gone | Chosen (D986) |
| B. Any period, with a minimum length | Flexible | Two overlapping periods still differ by a slice of one person's time | Rejected |
| C. Add noise to the figures | Keeps any period | Figures no longer add up, and accounting exports must be exact | Rejected |

For a read narrower than a cell (point 5):

| Option | Gains | Costs | Verdict |
| --- | --- | --- | --- |
| **D. Number a part only when it is the whole cell, up to the reader's own time (chosen)** | Sound for any pair of reads, whatever scopes overlap or nest and however team membership changes; one test per scope | A team's day, item or total is withheld where people outside the team worked on the same item, day and kind of work; a step's or a run's where other steps of its kind did | Chosen (D1060) |
| E. Number a part when it and the rest of its cell may each be shown | A team keeps its numbers beside 3 or more outsiders | Unsound once scopes overlap: team A of Ana, Ben, Cara and Xavi less team B of Ana, Ben and Cara, with three more people in the cell, is Xavi's time, and a run less one of its steps is one person's time too | Rejected |
| F. A narrowed read shows only the reader's own share | Simplest sound rule | A lead loses the team totals AC-129 asks for, even where the team worked alone | Rejected |
| G. Cells gain a team and a step | Every scope becomes a union of cells | A step is often one person's work, so most project numbers would be withheld; team memberships overlap and change, so a person's team at the time is no fixed partition | Rejected |
| H. Refuse narrowed reads of others' time | Nothing to subtract | Breaks the contract's scopes and AC-129, and tells the reader less than F | Rejected |

For an estimates row against the time report (point 6):

| Option | Gains | Costs | Verdict |
| --- | --- | --- | --- |
| **I. Number a row only when each cell it touches is wholly its own, up to the reader's own time (chosen)** | The rule of point 5, one decision function for both reports; sound against every time read and every other row | A step or run row is withheld where other steps of its kind worked on the same item and day, or where its own steps went on after its close that day | Chosen (D1066) |
| J. Cells gain a step, so every row is a union of cells | Rows keep their numbers | A step is often one person's work, so the time report would withhold most of its numbers | Rejected |
| K. Rows show others only the reader's own share | Simplest sound rule | Ends estimates against actuals for a lead (R36.3, AC-507) | Rejected |
| L. Withhold a time report group that holds a numbered row | The estimates keep their numbers | The time report would have to know rows that are final only 7 days after the month, and a group less a row less another row still nests | Rejected |

For an estimates row whose time reaches before the first answered month (point 8):

| Option | Gains | Costs | Verdict |
| --- | --- | --- | --- |
| **P. Withhold a row whose runs started before the first answered month, a block when any sample's did (chosen)** | Figures never shrink as retention removes sessions; one comparison per row from the run's start | A row of a long run, or a kind whose block of 20 reaches back past retention, shows no number until a newer block forms | Chosen (D1083) |
| Q. Read every row's time from 2000 | Every row keeps a number | A row's figure falls as retention removes sessions: two reads differ by one person's removed time | Rejected |
| R. Clip each row's time to the first answered month and number it | Rows keep a number | The clipped figure changes each month the cutoff passes, by the time of that month | Rejected |
| S. Refuse the whole month when any row reaches back | Nothing to compare | One old sample of one kind withholds every row of every project of the month | Rejected |

For an item's spent time (point 7):

| Option | Gains | Costs | Verdict |
| --- | --- | --- | --- |
| **M. Sum the item's cells that may be shown and the reader's own time (chosen)** | The rule of points 3 and 5, one decision per cell for every read; sound against every later read and every time report | Others' time shows 7 days after its day; an item worked by one or two people besides the reader shows only the reader's own time | Chosen (D1081) |
| N. Drop `spent_minutes` from the item read | Nothing to subtract | The work item and the work board lose spent time against the estimate (R36.3) | Rejected |
| O. Keep the running total, numbered once 3 people have worked the item | Shows more, at once | Two reads days apart differ by one person's time, as do two reads either side of a retention month | Rejected |

For a group of agent kind (point 9, amended 2026-12-25):

| Option | Gains | Costs | Verdict |
| --- | --- | --- | --- |
| **T. Kinds split cells; a kind numbers only where every kind's part of each cell it touches may be shown (chosen)** | Every total, day, item, and project number shown before stays shown; one more check per cell; sound for project and narrowed reads | One person alone on another host in a cell withholds every kind's group that touches the cell, not only that host's | Chosen (D1121) |
| U. Check only the kind's own part of each cell | Shows more kinds | Unsound: the total less a shown Claude Code group is the Codex part of one person | Rejected |
| V. Point 5 per kind: a kind's part numbers only when the other kinds' parts of its cell hold no one's time but the reader's | Reuses point 5 as written | Withholds every kind wherever two kinds share a cell, which a team using Claude Code and Codex does daily: AC-129's totals would rarely show | Rejected |
| W. Agent kind joins the cell | Every kind's group is a union of whole cells | Smaller cells: project, day, and item totals shown today are withheld wherever one person used a second host | Rejected |

For the estimates in an export (point 9, D1135):

| Option | Gains | Costs | Verdict |
| --- | --- | --- | --- |
| **X. Estimates rows in the export's one set of rows, with the estimates columns null on time rows (chosen)** | One table, so the CSV of R36.7 has the same rows as the JSON; rows equal `accountingEstimates`' by construction | Sparse columns: every row carries both sets | Chosen (D1135) |
| Y. A second array of estimates rows | Each array has only its own columns | Two tables in one export; the CSV can no longer hold the same rows as the JSON | Rejected |
| Z. Drop the estimates from the export | Nothing to build | The export no longer holds what the accounting view shows (AC-130) | Rejected |

## Consequences

- Clients change: the console's item page reads `accountingTime` without a period today and must send the month; the
  server's web tests send `from` and `to`. Both move with the server build.
- A month's estimates appear 7 days after it ends, in the organization's time zone.
- A replay that arrives later than 7 days is refused for activity, as the outage buffer already drops it.
- A group, or the total, that covers one cell of fewer than 3 people other than the reader alone carries no number,
  however many people the rest of it covers: a small team sees fewer numbers, and each person still sees their own
  share.
- Others' time on a day appears 7 days after the day ends, so a replay inside the bound can no longer change a day
  someone already read with others' time in it, and two reads cannot be subtracted to show one person's late time.
  The reader's own time shows at once. A month's time report changes for 7 days after the month ends, as its
  estimates wait for the same bound.
- A narrowed time read or export loads its projects' whole cells of the month as well as its own time, to decide
  each part against the rest of its cell (point 5). A team that works its items alone keeps its numbers; a step, a
  run or an activity often shows the reader only their own share, since other work of its kind on the same item and
  day is common. The project and item reads are unchanged.
- An item's spent time reads its active time since the first retained month, cut into the organization's days, to
  decide each cell (point 7). Others' time on it shows 7 days after its day, as in the time report; the reader's own
  time shows at once. When the retention cutoff passes a month, spent time drops by that month's cells that may be
  shown and the reader's own time there, never by one person's time.
- An estimates row whose run started before the first answered month, or a kind's block with such a sample, answers
  "past retention" with no number and no share of the reader's (point 8); a newer complete block of the kind can carry
  numbers again. A row without steps no longer counts its item's time before its first run.
- The time report, the estimates report and an item's spent time make their queries on the event loop and decide
  their cells in a worker thread (D1084), since the decision is Python over all of the read's time and held a
  worker's event loop for about 0.2 s on an estimates read of 20 people, near the 200 ms at p99 the claim checks
  sharing that worker must answer in. The answers do not change; the read still takes about 0.2 s, and the event
  loop's longest stall during it fell to 8 ms. The threads share the interpreter lock with the loop, and the loop's
  default thread pool bounds how many reads decide at once.
- The estimates report reads its projects' whole cells over the months its rows' time falls in, to decide each row
  (point 6). A run or an item that is all the work of its kind on its items and days keeps its numbers; a step row
  beside other steps of its kind on the same item and day shows the reader only their own share.
- `group_by=agent_kind` is an additive value of `accountingTime` (point 9). A team that mixes hosts sees a kind's
  number only where each host's part of each cell covers 3 people or is empty: one person alone on Codex in a cell
  withholds every kind's group that touches the cell, and the total, days, items, and projects keep their numbers.
- A withheld kind's group keeps its key, as a withheld day or item does, so a rare host such as `mcp:zed` tells the
  reader that some session in the scope used it in the month, never whose.
- Point 9 holds only while a span's agent kind never moves: an agent's `host_kind` is never updated, and no agent is
  removed while its intervals exist. A change to either reopens point 9, since a span that moves from one kind to
  another makes two reads of the month differ by that one person's time.
- `accountingExport` answers `AccountingExportRow`s: the total, days, items, and agent kinds for every scope, and
  for a project the estimates rows too, with their columns null on time rows (point 9). The group values and the
  columns change the answer's shape before v1 is released.
