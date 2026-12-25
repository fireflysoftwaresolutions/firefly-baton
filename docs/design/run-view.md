# The Run view: where a run stands, and who it waits for

This page designs the console's Run view and the inbox's step approval, for the Frontend engineer (Trinity) to build
in `console/projects/console` and `console/projects/baton-ui`. It replaces the 440 px Run sheet of
[console.md](console.md#run) (D421) and answers AC-276: the console had no Run view, and its inbox showed neither
**Uses 1 finding whose source changed** nor **You wrote none of its inputs**. Layout, type, color, and components
follow [DESIGN.md](../../DESIGN.md); the shared parts (state chips, marks, the finding block, commands to copy, the
time control) are those of [console.md](console.md#shared-parts).

Sources: R16.13, R17.8, R28, R37.9 to R37.11, R44.4, R44.5, R45, R49, R52.8, R54.12; D78, D94, D114, D115, D121,
D127, D249, D399, D654, D655, D1122 to D1125; [ADR 0032](../adr/0032-results-findings-citations-and-checks-of-every-kind.md)
(marks, independence),
[ADR 0034](../adr/0034-playbooks-and-procedures.md) (playbooks, pinned versions, the evidence gate, transitions),
[ADR 0050](../adr/0050-codex-setup-sdk-sessions-confirmed-approvals-and-run-versions.md) decision 4 (a run's own
version), and `getRun`, `Run`, `Step`, `ResultMark`, `approveStep`, `answerRequest`, `transitionStep`, `carryRun`
and `listSessions` in [`contracts/openapi.yaml`](../../contracts/openapi.yaml). D1122 puts the console's run controls
in v1: [Run controls](#run-controls-d1122) designs them for AC-453 and AC-456.

## Contents

- [The question, and who asks it](#the-question-and-who-asks-it)
- [Where it lives (D421)](#where-it-lives-d421)
- [How people reach it](#how-people-reach-it)
- [Hierarchy: what the eye lands on](#hierarchy-what-the-eye-lands-on)
- [Desktop layout](#desktop-layout)
- [Phone layout](#phone-layout)
- [Parts](#parts)
- [States](#states)
- [Run controls (D1122)](#run-controls-d1122)
- [The inbox's step approval (AC-276)](#the-inboxs-step-approval-ac-276)
- [Live updates](#live-updates)
- [Keyboard and screen reader](#keyboard-and-screen-reader)
- [What the Frontend engineer builds](#what-the-frontend-engineer-builds)
- [What the contract still needs](#what-the-contract-still-needs)
- [Evidence: how people reach a run today](#evidence-how-people-reach-a-run-today)
- [Decisions](#decisions)

## The question, and who asks it

**The question:** where does this run stand, and who or what does it wait for now?

A run is a piece of work following its playbook, step by step (ADR 0034). Everyone who opens it wants the same
answer first, the step that is open now and who has it; what differs is what they do next:

| Reader | Opens it to | Then |
| --- | --- | --- |
| Lea Park, who asked for the EU fee study | See why the report has not started, or that it waits for her approval | Opens the approval in her inbox |
| Ana Ruiz, the run's owner | Pick the run up after her session ended: which step is hers, from which checkpoint | Copies the resume command, or asks her agent |
| Ben Okafor, who has a step | See what his step still needs to close | Asks his agent to record the missing check |
| Omar Haddad, a maintainer | Find a step that lost its session or that nobody could take | Gives it to someone in Who does what |
| Ida Novak, the auditor | Read how a deliverable was made: each step, its evidence, its approvals | Opens a result's trace |

The example is non-code first: the market research run of **EU fee benchmarks** (`RS-ii8vx2k4m9pq`) in EU fee launch,
playbook **Market and desk research**, version 1, at 10:42 on Monday, December 21, 2026, and again on January 7, when
its last step waits for Lea's approval. A code change run (Refunds API in Payments, 3 of 5 steps) uses the same view
and appears only beside it.

The run's steps, as the playbook ships them (`contracts/playbooks/market-research.v1.json`):

| # | Step | Who does it | On Dec 21 at 10:42 |
| --- | --- | --- | --- |
| 1 | Frame the question | Lea Park, who asked for it; 1 approval by a maintainer | Done Dec 18, approved by Omar Haddad |
| 2 | Plan the sources (optional) | an agent that can do research | Skipped: "The corpus EU fee benchmarks was planned before the run." |
| 3 | Collect sources | Ana Ruiz · Claude Code on ana-mbp | Done Dec 19 |
| 4 | Screen sources (optional) | an agent that can do research | Skipped: "Every corpus entry was screened when it was added." |
| 5 | Extract findings with citations | Ana Ruiz · Claude Code on ana-mbp | Done today 09:40, 3 findings |
| 6 | Fact check | Ben Okafor · Claude Cowork (review) | Running since 10:05: 1 of 3 findings passed |
| 7 | Write the report | Ana Ruiz · Claude Code (writing) | Pending: starts when 6 closes |
| 8 | Review and approve | Lea Park, who asked for it; 1 approval by her | Pending |

## Where it lives (D421)

The Run view is a page of the **Work** module: the **Run** tab of its item.

- **The item's page gets three tabs** under its header (`bt-page-tabs`): **Details** (today's item page), **Run**
  and **Changes** (the changelog, which moves out of its side sheet). Each tab is a route: `/items/:id`,
  `/items/:id/run`, `/items/:id/changes`. The item is read once and shared by the three, so switching tabs changes
  only the content under the tabs. The Run tab always shows, so the tabs never jump; an item with no run yet shows
  the empty state below.
- **A step has an address:** `/items/:id/run?step=8` opens step 8 and scrolls it under the header, with focus on its
  heading. Every link to a step uses it.
- **`/runs/:run`** opens any run. For a run with an item it renders the item's page with the Run tab current, and
  keeps the address. A run with no item (a coding session's progress run, such as Refunds API in Payments) gets the
  same component under the run's own header and no tabs: the trail **Payments › Work**, the title is the run's goal,
  and the identity line starts **Run**.
- **An item with older runs** (a run ended, then a new one started) shows the latest; the line **Earlier runs:
  Dec 2, ended** under the step list links each older run at `/runs/:run`.
- **Three run controls, for the people who may use them (D1122).** The step's assignee and the run's owner start a
  ready step with **Start step 7** and move an open step with the **Move step 6** menu; the run's owner carries an
  orphaned run with **Carry into a session…** ([Run controls](#run-controls-d1122)). Approving stays in the inbox and
  giving a step to someone in Work's **Who does what** (Give to…, D249), so the view links to them; the command to
  copy stays beside each control for people who work in a terminal. Everyone else, and every past moment, reads the
  run without a control.

The header is the item's, on the anatomy of every object page ([console.md](console.md#screen-anatomy)). D399 holds
for its identity line: one line at 760 px and up, two balanced lines below, under about 90 characters.

```text
EU fee launch › Work                                                              [⟲ Now ▾]  [👁 Watch]  [⋯]
EU fee benchmarks
◎ Research · RS-ii8vx2k4m9pq · (▶ In progress) · Ana Ruiz with Claude · due Dec 23
[ Details | Run | Changes ]
```

## How people reach it

Every place that names a run or one of its steps links to it, with the same words, so a newcomer learns one link:
**Open the run**, or **Open the run at step 8** when the link knows the step.

| From | What it shows of the run | Link | Goes to |
| --- | --- | --- | --- |
| The item, Details tab | The **Done needs** line and the run line: **Market and desk research, version 1 · now 6. Fact check, Ben Okafor** | **Open the run** | `/items/RS-ii8vx2k4m9pq/run` |
| The item's tabs | **Run**, on every item | the tab | the same |
| Inbox, a step approval | **Step 8 of EU fee benchmarks · Review and approve** in its detail | **Open the run at step 8** | `…/run?step=8` |
| Inbox, any item about a step (a take request, a step given to you, a step that lost its session) | The step's name and number | **Open the run at step 6** | `…/run?step=6` |
| Work, Plans: a step's sheet in Who does what | **Step 6 of EU fee benchmarks** under its title | **Open the run at step 6**, beside **Open the item** | `…/run?step=6` |
| Work, Board: a card whose item has a run | **Step 6 of 8, Fact check** as the card's note | the card's sheet: **Open the run** | `/items/:id/run` |
| My work: a step row | The step, its run's item and state | the row | `…/run?step=n` |
| Live: a session that runs a step | **Step 6, Fact check** on the session's row | the step's words | `…/run?step=6` |
| History: a result's trace | **Recorded in step 5, Extract findings with citations, of EU fee benchmarks' run** | **Open the run at step 5** | `…/run?step=5` |

## Hierarchy: what the eye lands on

The structure answers the question; no sentence explains the page.

1. **Where:** the item's title, its state chip and the current **Run** tab, in the header every object page has.
2. **How far:** the status line under the tabs: the run's state chip, the meter **3 of 6 steps done · 2 skipped**,
   and **Now 6. Fact check**. It is the run's whole answer in one line.
3. **Who it waits for:** the open step, already expanded, whose first line says who has it or who it waits for, in
   16 px semibold. When the run waits for the reader, that line reads **Waits for your approval.** with the view's
   one amber button, **Open it in your inbox**.
4. **What is missing:** inside that step, **To close** with each need met or missing, then the marks of what it uses.
5. **The rest of the sequence:** the steps before it folded into one row (D422), the pending steps after it one line
   each, then what the run produced and the facts about the run.

## Desktop layout

1440 by 900, the sidebar open, content on the page's 12 columns. Under the header, one status line, then one card
with the step list as an ordered list on one column template (number, step, state, who, one fact), then the run's
results, then its facts. Each expanded step lays its parts out in a two-column definition grid: labels in 9 rem,
values at the reading measure (at most 72 characters).

The running state, on December 21 at 10:42, as Lea:

```text
EU fee launch › Work                                                              [⟲ Now ▾]  [👁 Watch]  [⋯]
EU fee benchmarks
◎ Research · RS-ii8vx2k4m9pq · (▶ In progress) · Ana Ruiz with Claude · due Dec 23
[ Details | Run | Changes ]
───────────────────────────────────────────────────────────────────────────────────────────────────────────
(▶ Running)  ▰▰▰▰▰▱▱▱▱▱  3 of 6 steps done · 2 skipped        Now 6. Fact check
Follows Market and desk research, version 1, the latest · started by Lea Park on Dec 18 · owned by Ana Ruiz

┌ Steps ──────────────────────────────────────────────────────────────────────────────────────────────────┐
│ ▸ Steps 1 to 5 · 3 done, 2 skipped                                                           Show      │
│ ─────────────────────────────────────────────────────────────────────────────────────────────────────── │
│ ▾ 6  Fact check              (▶ Running)   Ben Okafor · Claude Cowork        Since 10:05              │
│      Ben Okafor is on it with Claude Cowork, since 10:05.                                              │
│      To start      ✓ Extract findings with citations is closed                                         │
│      To close      ✗ A passed fact check of every finding, by someone other than its author: 1 of 3   │
│      Marks         (⧉ Source changed) DE fees   (⊘ Source missing) FR fees                            │
│      Closes as     Done, then 7. Write the report                                                      │
│                    Changes requested, back to 5. Extract findings with citations                       │
│      Last saved    10:20 · Ben Okafor wrote: “Checked 3 findings: NL unchanged, the DE passage changed, │
│                    the FR page is gone. Asked Ana to recheck DE and FR.”                               │
│ ─────────────────────────────────────────────────────────────────────────────────────────────────────── │
│ ▸ 7  Write the report        (◌ Pending)   Ana Ruiz · Claude Code (writing)  Starts when 6 closes     │
│ ▸ 8  Review and approve      (◌ Pending)   Lea Park, who asked for it        Starts when 7 closes     │
└─────────────────────────────────────────────────────────────────────────────────────────────────────────┘
┌ What it produced · 3 findings so far ──────────────────────────────────────────────────────────────────┐
│ DE fees        Finding  (⧉ Source changed)   step 5 · Ana Ruiz · Claude Code         [Trace]          │
│ FR fees        Finding  (⊘ Source missing)   step 5 · Ana Ruiz · Claude Code         [Trace]          │
│ NL fees        Finding  (✓ Passed)           step 5 · Ana Ruiz · Claude Code         [Trace]          │
└─────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

## Phone layout

390 by 844. The same order in one column; nothing moves sideways and nothing hides an action.

```text
☰  baton                                   ✉ 7  (LP)
EU fee launch › Work
EU fee benchmarks
◎ Research · RS-ii8vx2k4m9pq · (▶ In progress)
  Ana Ruiz with Claude · due Dec 23
[ Details | Run | Changes ]
(▶ Running)  ▰▰▰▰▰▱▱▱▱▱
3 of 6 steps done · 2 skipped
Now 6. Fact check
───────────────────────────────────────────
▸ Steps 1 to 5 · 3 done, 2 skipped    Show
───────────────────────────────────────────
▾ 6  Fact check                (▶ Running)
     Ben Okafor · Claude Cowork
     Since 10:05
  Ben Okafor is on it with Claude Cowork,
  since 10:05.
  To start
  ✓ Extract findings with citations is closed
  To close
  ✗ A passed fact check of every finding, by
    someone other than its author: 1 of 3
  Marks
  (⧉ Source changed) DE fees
  (⊘ Source missing) FR fees
  Closes as
  Done, then 7. Write the report
  Changes requested, back to 5. Extract…
  Last saved
  10:20 · Ben Okafor wrote: “Checked 3 …
  [Show the whole note]
───────────────────────────────────────────
▸ 7  Write the report          (◌ Pending)
     Ana Ruiz · Claude Code (writing)
     Starts when 6 closes
▸ 8  Review and approve        (◌ Pending)
     Lea Park, who asked for it
     Starts when 7 closes
```

- **The status line** takes three lines: the chip and the meter, the counts, and **Now 6. Fact check**.
- **A step row** takes three lines: the number, name and state chip; who; the one fact. A row is a 44 px target over
  its whole width (`--layout-target-touch`).
- **An open step** puts each label over its value in the 12 px caption style; the values take the full width.
  Authored text folds after 3 lines with **Show the whole note**; a command block wraps (`overflow-wrap: anywhere`).
- **The amber button** (**Open it in your inbox**) takes the full width under the line it belongs to.
- **The tabs** stay on one line; at 320 px and 400% zoom they wrap, and every part reflows into one column with no
  horizontal scroll (WCAG 1.4.10).

## Parts

### The status line

One line under the tabs: the run's state chip (`tokens.states.runs`), the meter (`bt-meter`, its name **3 of 6 steps
done, 2 skipped**), and **Now** with the open steps by number and name (at most two, then **+1**). Under it, in muted
12 px, the facts a reader needs to trust the procedure: **Follows Market and desk research, version 1, the latest ·
started by Lea Park on Dec 18 · owned by Ana Ruiz**; the playbook name links to its page in Work types. When a newer
version exists, **the latest** becomes **version 2 is published; this run stays on version 1**. The counts are the
contract's `progress`: done of counted, skipped apart, as `dev progress` writes them.

### The step list (D422)

An ordered list, because the steps are a sequence: numbers carry meaning here. One column template for every row:
number (2 rem), step (minmax(12 rem, 1.4fr)), state (auto), who (minmax(12 rem, 1.2fr)), one fact (minmax(0, 1fr)).

- **The fold.** The closed steps before the first open step fold into one row: **Steps 1 to 5 · 3 done, 2 skipped**
  with **Show**. A closed step after an open one stays in the list. A step that needs attention never folds: one
  that is unverified, needs a recheck, or carries a mark. With every step closed, the fold covers all but the last.
- **Expanded by default:** every running, blocked and unverified step, every step that waits for a person, and the
  step `?step=` names. The others expand on demand (a `details` element per row).
- **Who** reads person first, then the agent: **Ben Okafor · Claude Cowork**; an agent's step adds the capability
  the step asked for, **Ana Ruiz · Claude Code (writing)**; the requester role reads **Lea Park, who asked for it**;
  a team **Payments team, anyone in it**; an unassigned step **Nobody yet (writing)**.
- **One fact** per row, by state:

  | State | The fact |
  | --- | --- |
  | Done | **Closed Dec 19**; an outcome other than done adds it: **Approved by Omar Haddad**, **Changes requested by Lea Park** |
  | Skipped | The reason, quoted, with its author: **“Every corpus entry was screened when it was added.” Ana Ruiz** |
  | Pending | What it waits for to start: **Starts when 6 closes**; with every To start need met, **Ready to start** |
  | Running | **Since 10:05** |
  | Blocked | What blocks it: **Waits for Lea Park's decision** |
  | Unverified | **Session ended at 10:31** |

- **Marks** (`bt-mark`) sit on the row after the state chip, at most one, then the count of the others (**+1**), so the row stays
  one 44 px line in the 15 rem state track; every mark and its sentence are inside the open step.
- **Instances.** A step with one instance per part (**Draft each section**, in document generation) lists its
  instances under it, each with its part, who and state: **3 Fees by country · Ben Okafor · Claude Cowork (Running)**.

### An open step

Its parts, in this order, each a label and its value; a part with nothing to say is left out:

| Part | What it says | Example |
| --- | --- | --- |
| The waits-for line | Who has the step or who it waits for, in 16 px semibold, per reader (the next table) | **Ben Okafor is on it with Claude Cowork, since 10:05.** |
| To start | The entry criteria and inputs, met or missing, in the playbook's order (`needs`) | **✓ Extract findings with citations is closed** |
| To close | The exit criteria, required results, checks and approvals, met or missing, with counts | **✗ A passed fact check of every finding, by someone other than its author: 1 of 3** |
| Marks | Each mark of what the step uses or produced, its chip, and the name of the record | **(Source changed) DE fees** |
| Closes as | Each outcome and where it leads | **Done, then 7. Write the report** |
| Approvals | Who approved, when, against which evidence | **Lea Park, Jan 7, 16:12, against Ben Okafor's peer review** |
| Last saved | The last checkpoint: time, author, the resume note as authored text | **10:20 · Ben Okafor wrote: “Checked 3 findings…”** |
| What it produced | The step's results, each with its kind, and **Trace** | **EU fee report.docx v6 · Report** |
| The command | Only for the person who may run it | `baton step resume stp_01jfc8k2m4n6p8q0r2s4t6v8w0` [Copy] |
| The controls | **Start step n** and **Move step n**, for the step's assignee and the run's owner ([Run controls](#run-controls-d1122)) | [Start step 7]  [Move step 6 ▾] |

- **Met and missing.** `circle-check` in `--item-done-ink` with the hidden word **Met:**, `circle-x` in
  `--danger-ink` with **Missing:**; the sentence stays in body ink, because a missing need is work left, not an
  error. A skipped optional step meets a later step's criterion and says so: **✓ Proof was skipped: “one-page note,
  no print layout.” Cara Lind** (AC-412).
- **A criterion a person checks** reads as its text: **The research questions and the scope are written in the
  item.**
- **An approval no member can give** (D121): **✗ 1 approval by a maintainer of EU fee launch: no member can give it
  now.**

### The waits-for line, per reader

The same step reads differently to the person it waits for. Only that person gets an amber button or a command.

| The step | To the person it waits for | To everyone else |
| --- | --- | --- |
| Running | Ben: **Yours, with Claude Cowork, since 10:05.** | **Ben Okafor is on it with Claude Cowork, since 10:05.** |
| Pending, its entry criteria met | Ana: **Ready for you. Start it here, or ask your agent to start step 7.** and the amber **Start step 7**; the command part shows `baton step start stp_…` [Copy] | **Ready for Ana Ruiz's Claude Code agent to start.**; the run's owner also gets a secondary **Start step 7** |
| Waits for an approval | Lea: **Waits for your approval.** and the amber **Open it in your inbox** | **Waits for Lea Park's approval, asked Jan 7 at 15:31.** |
| Blocked on a decision | Lea: **Waits for your decision: Include Italy? Due 17:00.** and the amber **Open it in your inbox** | **Waits for Lea Park's decision 'Include Italy?', due 17:00.** |
| Nobody could take it | The owner and maintainers: **Nobody who can do writing could take it when the run started.** and **Give to… in Who does what** | **Nobody who can do writing could take it when the run started.** |
| Unverified | Ben: **Your session ended at 10:31 before the step closed. Your next session in EU fee launch names it in its briefing. Or resume it now:** `baton step resume stp_…` [Copy] | The owner and maintainers: **Ben Okafor's Claude chat ended at 10:31 before the step closed.** (a coding session: **Ben Okafor's Codex session on ben-xps ended…**) and **Give to… in Who does what** (the new person starts from the last checkpoint); others the sentence only |

**Give to… in Who does what** opens the run's plan with the step's sheet (`/plans/:id?unit=stp_…`), where Give to…
works (D249). A run with no plan shows the command instead: `baton step reassign stp_… --to <member or agent>
--reason "…"`.

### What it produced, and the run's facts

- **What it produced** lists every result of the run's steps, newest first, as a row list: name, kind, marks, the
  step, who, **Trace**. Its heading counts them: **What it produced · 3 findings so far**; a finished run reads
  **What it produced · 1 report and 3 findings**.
- **No closing line.** Each step's waits-for line says what its reader can do, with the control or the command, so
  the view never sends a reader elsewhere in general words.

## States

Every state names what the eye lands on first and its copy. Dates follow the fixture: December 21 for the running
states, January 7 for the approval.

| State | What the eye lands on | Copy |
| --- | --- | --- |
| **Running** | Step 6 expanded under the fold | As the desktop layout |
| **Waits for a person: a decision** | Step 6 **(Blocked)**, its waits-for line | Lea: **Waits for your decision: Include Italy? Due 17:00.** with the amber **Open it in your inbox**. Others: **Waits for Lea Park's decision 'Include Italy?', due 17:00.** The status line: **Now 6. Fact check, blocked** |
| **Waits for a person: nobody could take a step** | Step 7 expanded, **Nobody yet (writing)** | **Nobody who can do writing could take it when the run started.**; to the owner and maintainers **Give to… in Who does what** |
| **Waits for a person: ready to start** | Step 7 expanded, its To start all met | Ana: **Ready for you. Ask your agent to start step 7, or run:** and the command. Others: **Ready for Ana Ruiz's Claude Code agent to start.** |
| **A step needs approval** (Jan 7, AC-276) | Step 8 **(Running)**, the line **Waits for your approval.** and the one amber button | To close: **✓ A peer review of the report by someone other than its writer: Ben Okafor, Jan 7, 15:30** then **✗ 1 approval by Lea Park**; Marks: **(Source changed) DE fees**. Lea: **Waits for your approval.** and **Open it in your inbox** (`/inbox/inb_…`). Others: **Waits for Lea Park's approval, asked Jan 7 at 15:31.** The status line: **5 of 6 steps done · 2 skipped · Now 8. Review and approve** |
| **An input changed** | The ochre dashed mark on the step that uses it | Step 7, on Jan 6: Marks **(Input changed since the analysis) EU fee volumes** with **Built on an analysis whose input changed: EU fee volumes read v12; v13 was recorded at 10:40.** The step stays as it is: a mark asks for a look, it blocks nothing |
| **A step needs a recheck** | The step stays out of the fold, with the `refresh-cw` icon and **Needs a recheck** after its chip | **Runs again: step 5 reopened on Jan 6 at 11:02, so its results need a new check.** (R28.5, `needs_recheck`) |
| **A check failed** | Step 6 still **(Running)**, its To close missing | **✗ A passed fact check of every finding, by someone other than its author: 1 of 3**; Marks **(Source changed) DE fees**, **(Source missing) FR fees**; Last saved names the failed check: **10:20 · Ben Okafor's fact check failed: DE fees' passage changed, FR fees' page is gone.** No danger banner: the run goes on, and the step closes once a recheck passes |
| **Changes requested** (AC-277) | The step it went back to, expanded, with the reason first | Step 7 **(Running)**: **Lea Park requested changes on Jan 7 at 16:02: “The DE figure must be checked against the new fee table.”** Step 8's fact: **Changes requested by Lea Park, Jan 7** and it waits again: **Starts when 7 closes** |
| **Finished** | The **(Done)** chip and the status line | **Done on Jan 7 at 16:12. Every step closed with its evidence.** The fold covers steps 1 to 7; step 8 open: **Approved by Lea Park on Jan 7 at 16:12, against Ben Okafor's peer review.** What it produced: **1 report and 3 findings** |
| **Ended before its steps closed** (D423) | The **(Ended)** chip, dotted, `circle-stop` | **Ended on Jan 5 at 11:20 by Lea Park before its steps closed: “The client paused the study until February.”** Open steps keep their state and fold under **Steps 6 to 8, left open**. Needs `Run.ended_by`, `Run.end_reason` and the state `ended` ([contract](#what-the-contract-still-needs)) |
| **A step unverified** (R52.8) | The **(Unverified)** chip, ochre dashed `shield-question`, and the waits-for line | Per reader, as the waits-for table; then **Its claims ended with the session; only a handoff carries claims.** |
| **Orphaned** (D671, D1122) | The **(Orphaned)** chip and the info banner under the status line | The owner: the banner **Nothing runs Fee table refresh: its session, Claude Code on lea-mbp, ended on Dec 19 at 17:05. Carry it into a session of EU fee launch to go on.** with the amber **Carry into a session…** and, under it, **Or ask your agent to carry it, or run** `baton run carry run_01jfb0q4z6x8n2m4k6h8g0f2b1` [Copy]. Others: **Nothing runs Fee table refresh since its session ended on Dec 19. Lea Park, its owner, can carry it into a session of EU fee launch.** with no button. A run orphaned between steps has no unverified step, so no session-start briefing names it (R52.8): the copy never says her agent offers it. The carry: [Carry into a session…](#carry-into-a-session) |
| **Its playbook version withdrawn, fixed by a later one** (D114) | An info line under the status line, `info` icon, no warning color: the run is safe | **Version 2 of Vendor due diligence was withdrawn on Dec 21 and fixed by version 3. This run stays on version 2: its steps start, close and are approved as version 2 says.** Then the reason as authored text, **“Step 4 asked for no independent check.”**, and **Compare with version 3** (the playbook's versions in Work types) |
| **A newer version published** | The status line's facts | **Follows Market and desk research, version 1; version 2 is published, and this run stays on version 1** |
| **No playbook** | One step | **Follows the research type's single-step procedure: its template's criteria, checks and approvals.** |
| **No run yet** | The empty state under the tabs | Title **How a run starts**; **This item's run starts when someone starts it: ask your agent, or run the command. It follows Market and desk research, version 1.** and `baton playbook start market-research --item RS-ii8vx2k4m9pq` [Copy] |
| **A past moment** (AC-265) | The shell's banner | **As of Dec 21, 10:05 (journal position 1,204,912). This run as it was then; nothing here can be changed.** Step 6 running; no command, no amber button and no run control until **Back to now** |
| **Did not exist then** | The empty state | **This run did not exist as of Dec 17, 17:00. It was started on Dec 18 at 14:10.** with **Show Dec 18, 14:10** |
| **Loading** | The status line in the skeleton tone | The context's polite status **Loading the run…**; the fold row and three step rows at their real height, `aria-busy`, inert; after 10 s **Still loading. baton answers slowly right now.** |
| **Error** | A danger banner in place of the list | **baton could not load this run. Its steps keep running; try again in a moment.** [Try again] |
| **Not found** | The empty state | **No run run_01jfb0q4z6x8n2m4k6h8g0f2b1 in your projects. Check the link; a run's id never changes.** |
| **Permission denied** | The empty state | **This run belongs to EU fee launch, which is visible to its team only. Ask Lea Park, its lead, for access.** |

The code run beside it, Refunds API in Payments (no item): trail **Payments › Work**, title **Refunds API**, identity
line **Run · (Running) · Ana Ruiz with Claude Code · started Dec 20**, the status line **3 of 5 steps done · Now 4.
Tests and CI**, step 4's To close **✗ CI passed on the branch feat/refunds**. Same component, no tabs.

## Run controls (D1122)

D1122 puts four run actions in the console in v1, for AC-453 and AC-456: **Start step n**, the **Move step n** menu,
**Carry into a session…** and **Start a run…**. Each is one API call of the person's console sign-in session, which
works in no project, so it acts on the runs of any project she may see (D654); only a carry into one of her sessions
of another project is refused (D655). The controls live in the Run view, except Start a run… on Work's header (D1123):
Work's step sheet, My work and the inbox link to the step with **Open the run at step n**, so a step is acted on in
one place, with its needs in view. The command to copy stays beside each control for people who work in a terminal.

The examples follow the criteria: Lea Park on December 21 at 10:42; step 6, Fact check, of EU fee benchmarks is hers
with Claude Code and pending, step 5 closed (AC-453's variant of the fixture, where Ben has it); her run **Fee table
refresh** of EU fee launch is orphaned since Dec 19; her live sessions are **Claude Code on lea-mbp**, which works in
Payments, and **Claude Cowork**, which works in EU fee launch.

### Who sees which control

A control shows only to the people the API lets use it, and only when it can work now: nothing shows disabled, and
the waits-for line tells everyone else who can act.

| Control | Shown to | When | Call |
| --- | --- | --- | --- |
| **Start step n** | The step's assignee and the run's owner | The step is pending and every **To start** need is met | `transitionStep` `{event: "start"}` |
| **Move step n** | The same | The step's state allows a move (the next table) | `transitionStep` with the move's event |
| **Carry into a session…** | The run's owner | The run is orphaned, an accepted handoff carried it to no session, or it runs in her console sign-in session | `listSessions?member=me&live=true`, then `carryRun` `{session}` |
| **Start a run…** | A contributor or maintainer of the project | Always, on Work's header | `startRun` `{goal, project}` |

Viewers and auditors see none (`viewer: refused` on all four), and a past moment shows none until **Back to now**.
One amber button per view: an orphaned run's **Carry into a session…** takes it, since nothing runs until then, and a
ready step's **Start step n** is secondary beside it; otherwise the waits-for line's own action (**Start step n** or
**Open it in your inbox**) is the amber one, the lowest step number first.

### Start step n

**Where:** at the end of the open step's waits-for line, right under its row. A step that waits for a person is
expanded already, so the button is in view where the eye lands. For the step's assignee it is the view's one amber
button; when two steps are ready for her, the lower number gets amber and the other a secondary button. The run's
owner who is not the assignee gets a secondary button, under the line **Ready for Ana Ruiz's Claude Code agent to
start.** It acts at once, with no dialog: starting is what the reader asked for, and nobody else's work changes.

```text
│ ▾ 6  Fact check              (◌ Pending)   Lea Park · Claude Code (review)   Ready to start           │
│      Ready for you. Start it here, or ask your agent to start step 6.               [▶ Start step 6]  │
│      To start      ✓ 5. Extract findings with citations is closed                                      │
│      To close      ✗ A passed fact check of every finding, by someone other than its author: 0 of 3   │
│      Closes as     Done, then 7. Write the report                                                      │
│                    Changes requested, back to 5. Extract findings with citations                       │
│      Command       baton step start stp_01jfc8k2m4n6p8q0r2s4t6v8w0  [Copy]                            │
```

| Moment | What changes | Copy |
| --- | --- | --- |
| Sending | The button keeps its place and width, `aria-disabled="true"`, with its busy name | **Starting step 6…**; after 10 s, under it: **Still starting. baton answers slowly right now.** |
| Done | The view reads the run again at the answer's journal position: the chip **(Running)**, the fact **Since 10:43**, the status line **Now 6. Fact check**, and **Move step 6** in the button's place; focus moves to step 6's row | Toast **Started step 6, Fact check.** The waits-for line: **Yours, since 10:43. Ask your agent to work on it, or close it here with Move step 6 when it is done.** |
| `entry-criteria-unmet` 409 | A need stopped holding since the page read the step (step 5 reopened); the step reads again, its **To start** marks the need missing, and the button goes away | In place, `role="alert"`: **Step 6 cannot start yet: it needs 5. Extract findings with citations closed.** (the server's `detail`) |
| `transition-not-allowed` 409 | Someone moved the step first; the step reads again | **Step 6 is running now: Ana Ruiz has it, since 10:43.**; when the step is the reader's (her agent started it first): **Step 6 is running now: it is yours, since 10:43.** The step names its assignee and start time, never who started it, so the sentence says who has it |
| `forbidden` 403 | The step went to someone else meanwhile | **Step 6 is Ben Okafor's now, so Ben or Ana Ruiz, the run's owner, starts it.** Names, never pronouns: baton knows no one's pronouns |
| `run-in-another-project` 409 | Never from the console's sign-in session (D654); shown as the server words it if it comes | **This run belongs to EU fee launch (acme/eu-fee-launch): start, close, resume or carry its steps from a session in that project.** |
| `archived-project` 409 | | **EU fee launch is archived: its runs take no changes.** |
| `not-found` 404 | The view shows its not-found state | **This run no longer exists, or you cannot see it.** |
| `rate-limited` 429, `unavailable` 503, `unauthorized` 401 | The button is back | The sentences of [console.md, Errors](console.md#errors-one-sentence-per-problem-type) |

### Move step n

**Where:** a secondary menu button with `chevron-down`, in the open step's control row after Start, for the same
people. Its items are the moves the step's state allows, each named by its result (D1124); a move that needs words
opens a dialog, and the others act at once. **Unverify** (the session's own end) and **review_pass** (the approver
of a kind of work) are never in it.

| The step's state | Items, in this order |
| --- | --- |
| Pending, optional or of a run with no playbook | **Skip step n…** |
| Running | **Close step n…**, **Block step n…**, then **Skip step n…** when optional |
| Blocked | **Unblock step n**, then **Skip step n…** when optional |
| Done or skipped | **Reopen step n…** |
| Unverified | No menu: its waits-for line has the resume command and **Give to… in Who does what** |

Each dialog follows DESIGN.md's dialog: the question as its h1, the consequences as a short list, the fields the API
needs, then **Cancel** and the action named by its result. What was typed stays when the server refuses.

**Close step 6?**

```text
Close step 6, Fact check?                                                         [×]
How it closes
 (•) Done, then 7. Write the report starts when it is ready
 ( ) Changes requested, back to 5. Extract findings with citations
How it went
 ( ) Checked, and it holds       ( ) Partly checked       ( ) It failed
What shows it
 [ Checked 3 findings against their sources: NL, DE and FR hold.                      ]
 [✓] Fact check of NL fees  [✓] Fact check of DE fees  [✓] Fact check of FR fees
• Step 6 closes as Done, and 7. Write the report is ready for Ana Ruiz's Claude Code agent.
                                                             [Cancel]  [Close step 6]
```

- **How it closes** lists the step's `outcomes` with the step each leads to, as **Closes as** reads; the forward
  outcome is chosen first. **How it went** is the glyph (✓, ⚠, ✗), chosen by the person, never preselected. **What
  shows it** is the evidence text (up to 2,000 characters) and the step's results as checkboxes; one of the two is
  needed: **Write what shows it, or choose a result.**
- **The consequence** follows the choice: **Step 6 closes as Changes requested, and 5. Extract findings with
  citations runs again for Ana Ruiz.**; a step whose approvals are all that is missing: **Step 8 then waits for 1
  approval by Lea Park; baton asks her in her inbox.**
- **Refused, `exit-criteria-unmet` 409:** a danger banner at the dialog's top, then the `missing` list: **Step 6
  cannot close yet: it needs a passed fact check of every finding, by someone other than its author.** **Still
  missing: a passed fact check of DE fees and of FR fees.** and the hint **Closing as Changes requested needs no
  check.**
- **Toasts:** **Closed step 6 as Done. 7. Write the report is ready for Ana Ruiz's Claude Code agent.** · **Closed
  step 6 as Changes requested. Step 5 runs again.** · **Step 8 waits for 1 approval by Lea Park. baton asked her in
  her inbox.**

**Block, skip and reopen** each ask for words of 10 to 2,000 characters (`reason`); the console asks a block for
what it waits for too, so the row's fact can say it (D1124).

| Dialog | Field | Consequences | Action and toast |
| --- | --- | --- | --- |
| **Block step 6, Fact check?** | **What does it wait for?** | **Step 6 stays yours and shows as blocked, with what it waits for. Unblock it when that comes.** | **Block step 6** · **Blocked step 6. Its row says what it waits for.** |
| **Skip step 4, Screen sources?** | **Why skip it?** | **Step 4 closes as skipped with your reason; later steps that need it quote it.** (AC-412) | **Skip step 4** · **Skipped step 4. 5. Extract findings with citations is next.** |
| **Reopen step 5, Extract findings with citations?** | **Why reopen it?** | **Step 5 runs again for Ana Ruiz. Step 6, which used its results, needs a recheck.** | **Reopen step 5** · **Reopened step 5. Step 6 needs a recheck.** |

**Unblock step 6** acts at once: the menu button reads **Unblocking step 6…**, then the toast **Step 6 runs again.**

A refusal of any move says in the dialog, or under the menu button for Unblock: `reason-required` **Write a reason
of at least 10 characters.**; `transition-not-allowed` **Step 6 is done now: it closed at 10:44.** (the step names
when it closed, never who closed it); the other problems as Start says. A move someone made first changes which moves
the step has, so on `transition-not-allowed` the dialog closes, the step reads again, and the sentence shows under the
step as an alert, where its new state and its new moves are; focus returns to **Move step n**, or to the step's row
when the step has no menu now.

### Carry into a session…

**Where:** the orphaned run's info banner under the status line (`info` icon, no warning color: nothing is lost),
for the run's owner, with the view's one amber button. A run that runs in her console sign-in session (one she
started with **Start a run…**) gets the same banner with a secondary button and the line **Fee check runs in your
console session. Carry it into a session of EU fee launch so your agent works on it.**

```text
(◌ Orphaned)  ▰▰▰▱▱▱  2 of 4 steps done                                         Now 3. Update the fee table
┌ ⓘ Nothing runs Fee table refresh: its session, Claude Code on lea-mbp, ended on Dec 19 at 17:05.        ┐
│   Carry it into a session of EU fee launch to go on.                         [Carry into a session…]    │
│   Or ask your agent to carry it, or run  baton run carry run_01jfb0q4z6x8n2m4k6h8g0f2b1  [Copy]        │
└─────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

**The dialog** lists the owner's live sessions (`listSessions?member=me&live=true`) in two groups of one radio group
(D1125): her sessions in the run's project, coding sessions first and the latest active one chosen, named as
**Give the claims to** names them; then her sessions in other projects, disabled, each saying where it works. The
console's own sign-in session is never listed. For a run that runs in her console session, the safe button reads
**Cancel** in place of **Keep it orphaned**.

```text
Carry Fee table refresh into a session?                                            [×]
It belongs to EU fee launch, so a session of EU fee launch runs it.
Your sessions in EU fee launch
 (•) Claude Cowork, active 2 min ago
     Your latest session in EU fee launch.
Your sessions in other projects
 ( ) Claude Code on lea-mbp, active now                                   (disabled)
     Works in Payments.
• Fee table refresh runs again, in Claude Cowork.
• Its journal names you as who carried it.
                                                [Keep it orphaned]  [Carry into Claude Cowork]
```

| Moment | What changes | Copy |
| --- | --- | --- |
| Loading the sessions | Two option rows in the skeleton tone, `aria-busy` | Polite status **Loading your sessions…** |
| None live in the project | No choice and no Carry button; the other projects' sessions stay listed, disabled | **You have no live session in EU fee launch. Start one there with your agent, then carry the run from here, or ask that agent to carry it:** `baton run carry run_01jfb0q4z6x8n2m4k6h8g0f2b1` [Copy]; the dialog's button **Close** |
| Sessions could not load | A danger banner in place of the choices | **baton could not list your sessions. Fee table refresh stays as it is; try again.** [Try again] |
| Sending | The action keeps its place, busy | **Carrying…** |
| Done | The dialog closes; the banner goes; the chip reads **(Running)** and the status line's facts **runs in Claude Cowork**; focus moves to the status line | Toast **Carried Fee table refresh into Claude Cowork.** |
| `run-in-another-project` 409 | A danger banner at the dialog's top; the sessions read again, and that session moves to the other projects | **Fee table refresh belongs to EU fee launch, and Claude Code on lea-mbp works in Payments. Carry it into a session of EU fee launch.** |
| `not-found` 404 | The session ended or is not hers; the sessions read again | **Claude Cowork ended before you carried the run. Nothing changed; choose a session again.** |
| `transition-not-allowed` 409 | Someone carried it first; the dialog offers **Close** only | **Fee table refresh runs again: your Claude Cowork carried it at 10:43.** |
| `forbidden` 403 | | **Only Lea Park, its owner, carries Fee table refresh.** |

The 409 comes when the list is older than a session's project, or from a carry another client sends: the console
never offers a session of another project, and says the same sentence when baton refuses one.

### Start a run…

**Where:** a secondary button on Work's header, before the primary **Add work item**; on a phone it stays in the
header, which has no More menu, and the header's buttons wrap with **Add work item** last. It starts a run with no item and no playbook, such as **DE fee check**; a playbook run of an item starts
from the item's agent or `baton playbook start`, as the empty Run tab says.

```text
Start a run in EU fee launch?                                                      [×]
What is it for?
 [ DE fee check                                                                      ]
• You own it, and it starts in your console session, with no steps yet.
• Carry it into a session of EU fee launch for your agent to add its steps and run them.
                                                              [Cancel]  [Start the run]
```

| Moment | Copy |
| --- | --- |
| Goal empty | Under the field: **Write what the run is for.** (1 to 2,000 characters) |
| Sending | **Starting the run…** |
| Done | The run's page opens (`/runs/:run`), with its banner and **Carry into a session…**; toast **Started DE fee check in EU fee launch.** |
| `transition-not-allowed` 409 (the console session holds a live run) | **Your console session already runs Fee check. Carry it into a session of EU fee launch first, then start this one.** with **Open Fee check**. The run comes from the console's own session, `principal.session` of `/v1/me`; until the server sends it ([What the contract still needs](#what-the-contract-still-needs)), the sentence says **already runs a run** and has no link |
| `forbidden` 403 (a viewer) | **You view EU fee launch, so you cannot start runs in it.** |
| `archived-project` 409 | **EU fee launch is archived: it takes no new runs.** |

### At 390 px

- **Start step n** and **Move step n** take the full width under the waits-for line, Start first; each is 44 px high
  (`--layout-target-touch`).
- **The Move menu** opens as the bottom sheet every popover becomes below 760 px, its items 44 px high.
- **The banner** stacks: the sentence, **Carry into a session…** at full width, then the command, which wraps.
- **The dialogs** fill the screen; their fields and option rows take the full width. **Cancel** and the action sit
  side by side at half the width each, 44 px high, as in every console dialog, the action on the right; when a label
  does not fit (**Carry into Claude Code on lea-mbp**) they wrap to two full-width rows, the action last, nearest the
  thumb.

```text
▾ 6  Fact check                (◌ Pending)
     Lea Park · Claude Code (review)
     Ready to start
  Ready for you. Start it here, or ask
  your agent to start step 6.
  [▶ Start step 6                       ]
  To start
  ✓ 5. Extract findings with citations is
    closed
```

### Keyboard and screen reader

- **Start step n** is a native button. While it sends it keeps focus with `aria-disabled="true"` and its busy name;
  on success focus moves to the step's row (its `summary`), and the toast is the one announcement.
- **Move step n** is a menu button: the menu is a `popover` with a `focusgroup="menu nomemory"` of native buttons
  (Modern Web Guidance's menu guide); Enter, Space or Arrow Down open it on the first item, arrows, Home and End move,
  Escape closes it and returns focus to the button. The markup sets no `role`: native focusgroup gives the container
  `menu` and each button `menuitem`, and an explicit role would block that. Only where `focusGroup` is missing does
  the script set `role="menu"` and `role="menuitem"` and handle the arrows. Chromium's accessibility tree reads
  **menu Move step 6, Fact check** with **menuitem Close step 6…**; Playwright's role engine, and so `getByRole` and
  `dev visual describe`, know nothing of focusgroup and list the items as buttons, so a test of the roles reads the
  browser's accessibility tree. An item that opens a dialog hands focus to the dialog; when the
  dialog closes, focus returns to **Move step n**, since the item it came from is hidden.
- **Dialogs** open with `showModal()`, named by their h1 (`aria-labelledby`). Focus starts on the first field: the
  reason, the goal, the outcome group, or the chosen session; Escape is Cancel. A refusal is a `role="alert"` banner
  at the top, and focus stays where it was.
- **The carry choices** are one radio group in two `fieldset`s whose legends name them; arrows move among the enabled
  sessions; a disabled session keeps its **Works in Payments.** as its description (`aria-describedby`), so a screen
  reader hears why.
- **Names** carry the step: **Start step 6, Fact check**, **Move step 6, Fact check**, so a list of buttons read out
  of context still says which.

## The inbox's step approval (AC-276)

The approver approves in the inbox, never on the run or the item, so the marks and the evidence are always read
first (D115). The inbox kind **Approval of a step** gets its own detail, `bt-step-approval`.

**The row**, under Waiting for you, sorted by its due time: the approval tile, baton's own words, the step's first
mark chip, who asks and the due time.

```text
[✓] Approve step 8 of EU fee benchmarks: Review and approve   (⧉ Source changed)   Ana Ruiz, EU fee launch   Due Jan 8
```

**The detail**, in the side sheet (full screen on a phone), in this order; AC-276 checks the order of the marks line,
the inputs line and the evidence:

```text
Approve step 8 of EU fee benchmarks?                                                           [×]
Review and approve · Market and desk research, version 1 · Open the run at step 8
Asked by Ana Ruiz, the run's owner, on Jan 7 at 15:31 · due Jan 8
┌ ⧉  Uses 1 finding whose source changed: DE fees. ────────────────────────────────────────────┐   warning banner
└──────────────────────────────────────────────────────────────────────────────────────────────┘
You wrote none of its inputs.
Approve against this evidence
 [✓] Peer review of EU fee report.docx v6 · Ben Okafor · Claude Cowork · passed · Jan 7, 15:30
                                                                          [Reject…]  [Approve]
```

1. **The heading** names the step and its run: **Approve step 8 of EU fee benchmarks?** Under it, the step's name and
   the pinned playbook, and **Open the run at step 8** (`/items/RS-ii8vx2k4m9pq/run?step=8`), then who asks and the due
   time. A request baton opens itself names the run's owner as the asker (`approveStep`).
2. **The marks**, every mark of what the step uses and produced, one line each, in a warning banner with each mark's
   icon; a record's name links to it in History:

   | Marks | Copy |
   | --- | --- |
   | One source changed | **Uses 1 finding whose source changed: DE fees.** |
   | Two | **Uses 2 findings whose source changed: DE fees and FR fees.** |
   | A source missing | **Uses 1 finding whose source is missing: FR fees.** |
   | An input changed | **Built on an analysis whose input changed: EU fee volumes read v12; v13 was recorded at 10:40.** |
   | None | No banner; one line with `circle-check`: **Every record it uses is unchanged since its check.** |

3. **The approver's own inputs** (D78, D127), one line in body text:

   | The approver wrote | Copy |
   | --- | --- |
   | None of the inputs | **You wrote none of its inputs.** |
   | Some | **You wrote 1 of its 4 inputs: NL fees.** / **You wrote 2 of its 4 inputs: NL fees and ES fees.** |
   | What the step approves | The line **You wrote the report this step approves, so you cannot approve it. Ask another maintainer of EU fee launch.**; Approve is absent, Reject… stays |

4. **The evidence**: under **Approve against this evidence**, a checkbox per check the step requires (else per result
   it produced, D124), each with its kind, the record, who ran it with the agent line, its outcome and time; all
   checked by default, at least one. With none checked, Approve is disabled and the hint says **Choose at least one
   check to approve against.**
5. **The actions**: **Reject…** (secondary) and **Approve** (amber).

| Moment | Copy |
| --- | --- |
| Approved, the run ends | Toast **Approved step 8 of EU fee benchmarks. The run is done.** The sheet opens the next waiting item (D167) |
| Approved, the run goes on | Toast **Approved step 3 of Vendor review. Step 4 starts.** |
| Reject… | Dialog **Reject step 8?** with a reason (10 to 2,000 characters) and the consequence: **Step 8 closes as Changes requested and the run goes back to 7. Write the report. Ana Ruiz's Claude Code agent sees your reason.** Toast **Rejected step 8. The run went back to 7. Write the report.** A reason of 9 characters: **Write at least 10 characters, so the writer knows what to change.** |
| Refused as self-approval (`self-approval`) | **You wrote the report this step approves, so you cannot approve it. Ask another maintainer of EU fee launch.** |
| Approved elsewhere (a Claude chat, AC-278) | **You approved step 8 from your Claude chat at 15:52.** The request moves to Done; the Run view shows step 8 Done |
| Withdrawn, the step left running | **Step 8 no longer waits for this approval: it closed with another approval at 15:58.** The request moves to Done |
| A mark appears while the sheet is open (EC-82) | The banner updates in place and the polite region says **A mark was added: DE fees' source changed.** The checkboxes keep their state |

The marks are computed when read (R44.4), so the detail reads the step again when it opens and when a mark event
arrives; it never shows a mark from the inbox row's time alone.

## Live updates

The view reads `getRun` and follows the project's stream. On a run or step event it reads the run again with
`min_position` set to the event's journal position, so it never shows an older answer than the event
(`Baton-Journal-Position`; the run's own `version` moves only with its own fields, ADR 0050 decision 4). Changes
happen in place: no row moves under the reader's focus or scroll; a step that closes keeps its place, and the fold
grows only on the next visit. The polite region summarizes at most every 10 seconds: **Step 6 closed. Step 7 starts.**

## Keyboard and screen reader

- The tabs are links with `aria-current="page"`; the Run tab's content is labeled by an `h2` **Run** for screen
  readers only, since the tab already shows it.
- The status line is a paragraph whose meter is `role="img"` with its words; **Now** is plain text.
- The steps are an `ol`. Each item starts with its number, name and state (**6, Fact check, running**); its marks
  follow as text. Each step is a `details` whose `summary` is the row; **To start** and **To close** are `ul` lists
  whose items start with **Met:** or **Missing:**.
- The fold row is the `summary` of a `details` named **Show steps 1 to 5: 3 done, 2 skipped**.
- `?step=8` moves focus to step 8's heading after the page loads, with `scroll-padding-top` so the sticky header
  never covers it.
- Commands are `bt-command` blocks with their **Copy** button; **Copied. Run it in your terminal.** is announced.
- Authored text (skip reasons, checkpoint notes, rejection reasons) is plain text with `dir="auto"` and its author.

## What the Frontend engineer builds

| What | Where | Notes |
| --- | --- | --- |
| The item's three tabs | `pages/item/`, routes `items/:id`, `items/:id/run`, `items/:id/changes` | `bt-page-tabs` with the item read once; Changes takes today's changelog sheet's content |
| `/runs/:run` | `app.routes.ts` | The Run tab's component; with an item, the item's header and tabs; without, the run's own header and no tabs |
| `bt-run-view` (replaces `bt-run-sheet`) | `baton-ui` | Inputs: the `Run`, the reader, the reader's open requests on its steps, `as_of`. The status line, the fold, the step rows, the open step's parts, the waits-for line per reader, What it produced; no closing line |
| The run controls (D1122) | `baton-ui` `run-view/`, beside `bt-run-view` | **Start step n**, the **Move step n** menu with its dialogs (close, block, skip, reopen), the orphaned banner with **Carry into a session…** and its dialog; each shown by the [who sees which control](#who-sees-which-control) table; the step reads again at the answer's journal position |
| The carry dialog's sessions | `baton-ui` `session-pick/` | The reader's live sessions grouped by the run's project, named as `bt-session-pick` names them, the others disabled with **Works in Payments.** |
| **Start a run…** | `pages/work/` header | The dialog with the goal; on success, the run's page |
| `bt-step-approval` | `baton-ui`, used by `pages/inbox/inbox-detail.ts` | A request whose `subject` is `step:<stp_>`; today it opens as a result approval (`VF-iib3lvr13kv3`). The marks banner, the inputs line, the evidence checkboxes, Approve and Reject… |
| Links to a step | Inbox details, a plan's step sheet, the board card's sheet, My work, Live's session row, History's trace | **Open the run** and **Open the run at step n**, to `…/run?step=n` |
| The item's run line | `pages/item/` Details | **Done needs** and the run line ([console.md](console.md#work-item)); today the item shows neither (`VF-iib3lvgjq2xa`) |
| The plan's step sheet | `pages/plan/` | **Open the run at step 6** beside **Open the item**; its **Needs** label reads **Can do** for the capability (`VF-iib3lwxv6tql`) |
| Tokens and icon | `brand/tokens.json`, `brand/icons/` | `states.runs.ended` (label **Ended**, dotted border, icon `circle-stop`) once the contract has the state (D423); `circle-stop` is not in `brand/icons/` yet, so the brand build adds Lucide's |

**Reads:** `GET /v1/items/{id}`, `GET /v1/runs/{runId}` (with `as_of` and `min_position`), `GET
/v1/runs/{runId}/steps/{stepId}/checkpoints` when a reader opens **Show the whole note**, `GET
/v1/schemas/playbook/{name}/{version}` for the version facts and a withdrawal, `GET /v1/requests/{id}` for the
reader's approval request, `GET /v1/sessions?member=me&live=true` for the carry. **Acts:** `transitionStep` (start,
block, unblock, close, skip, reopen), `carryRun` and, from Work's header, `startRun`, each with an
`Idempotency-Key` per click; the inbox's `answerRequest` for a step approval.

**The fixture.** The e2e fixture (`console/e2e/fixtures/worlds/plan-work.ts`) names step 7 **Draft the summary** and
step 8 **Approve the report**, and gives Fact check to Ana; the playbook ships **Write the report** and **Review and
approve**, and a fact check by the findings' author does not count (ADR 0032 decision 5). Use the playbook's names and
give step 6 to Ben Okafor's Claude Cowork. The inbox fixture's **Approve step 5, desk research** points at a result
(`res_desk_research`); a step approval is a request whose subject is `step:<stp_>`.

**AC-276's names.** The acceptance test uses run U-8 of market research in `acme/market-study-eu`, started by Lea,
step **review and approve**, finding **DE fees**. The copy patterns above hold with those names: **Uses 1 finding whose
source changed: DE fees.**, **You wrote none of its inputs.**, and in the Run view **Waits for your approval.** with
**Open it in your inbox**.

**Tests**, one per behavior: the inbox detail shows the marks line before the inputs line before the evidence; the
Run view shows **Waits for your approval.** and the link only to the approver; a past moment shows no command, no
amber button and no run control; `?step=8` focuses step 8; the fold never hides an unverified or marked step; at 390
px nothing scrolls sideways. For the controls: **Start step 6** shows to the assignee and the run's owner of a ready
step and to no one else, and starting it shows **(Running)** (AC-453); a refused start shows the server's
`entry-criteria-unmet` sentence in place; the Move menu offers only its state's moves; the carry dialog lists the
owner's sessions of another project disabled with **Works in Payments.**, and a 409 shows **Fee table refresh belongs
to EU fee launch, and Claude Code on lea-mbp works in Payments. Carry it into a session of EU fee launch.** with the
run still orphaned (AC-453); a carry into her session of EU fee launch shows the run running there (AC-456); **Start
a run…** stores **DE fee check** in EU fee launch (AC-453).

## What the contract still needs

The view can be built on today's contract except for these, which the Software architect owns. Until they land, the
console leaves out the line that needs the field, never guesses it:

| Need | Why | Without it |
| --- | --- | --- |
| A step approval request names its run (`run`, a `run_` id beside `subject: step:<stp_>`) | **Open the run at step 8** and reading the step need the run; there is no `GET /v1/steps/{id}` | The detail has no run link |
| Each mark on a step names the record it is on (`ResultMark.result`: id, kind and title, on `Step.marks`) | **Uses 1 finding whose source changed: DE fees.** names DE fees; a step mark has only `because` (the citation) | The line can count marks but not name them |
| The approver's own inputs on the request (`approver_inputs`: the count of the step's inputs and those the addressee wrote, with their titles) | **You wrote none of its inputs.** (D78); one request per approver, so the request can carry it | AC-276 cannot pass |
| How a run ended (`Run.ended_by`, `Run.end_reason`, state `ended`) | **Ended before its steps closed** (D423); R28.4 already asks for the reason | A run ended early reads Done |
| A result names its run (`Result.run` beside `Result.step`) | History's **Open the run at step 5** | The trace names the step without a link |
| Who withdrew a playbook version (a member beside `withdraw_reason`) | Principle 7: a reason is quoted with its author | The reason shows without its author |
| `/v1/me` names the console sign-in's own session (`principal.session`: the contract has the field, the server sends null) | A refused **Start a run…** names the run the console session runs and links to it, **Open Fee check** | **Your console session already runs a run.**, with no link |

## Evidence: how people reach a run today

Audit `VA-iib3hd45kf3w` captured the screens that lead to a run in today's console, on the fixture (Lea, December
21, 10:42), at 1440 and 390 px: the research item, the inbox and its approval detail, the plan and a step's sheet, and
History. Every pass is recorded and every signal triaged; the three findings, ranked by impact:

| # | Finding | Severity | Capture | Fix, in this design |
| --- | --- | --- | --- | --- |
| 1 | A step approval opens as a result approval, without the marks or the approver's inputs (`VF-iib3lvr13kv3`) | P1 | `VC-iib3k72uvcbn` | `bt-step-approval`, [the inbox's step approval](#the-inboxs-step-approval-ac-276) |
| 2 | The research item never says it has a run, or where it stands (`VF-iib3lvgjq2xa`) | P1 | `VC-iib3hjsezuus` | The item's Run tab, its run line and Done needs line |
| 3 | A plan's step sheet leads only to the item, never to its run (`VF-iib3lwxv6tql`) | P2 | `VC-iib3kl8uqf3f` | **Open the run at step 6** in the sheet |

History's results (`VC-iib3q62xdg78`) list what each result is and who made it; the run belongs in the trace a row
opens, which this design links. Each finding is verified on its recipe once the build lands (`dev visual verify
VA-iib3hd45kf3w`).

## Decisions

Recorded with `dev crew ask --decision` in auto mode; the Product owner reviews them with the Frontend engineer's
build.

| Decision | Taken | Why |
| --- | --- | --- |
| Where the Run view lives (D421) | The **Run** tab of its item's page in Work (`/items/:id/run`), and `/runs/:run` for any run; it replaces the 440 px sheet of D94; its run controls came with D1122 | A run is the item's work in progress, so it shares the item's header, as the screen anatomy's Details, Run and Changes tabs already drew; a page has an address the inbox, plans, Live and History link to at a step; the steps, their needs, marks and checkpoints no longer fit 440 px |
| Keep the open step near the top (D422) | The closed steps before the first open one fold into one row; steps that need attention never fold; open steps expand | On an 8-step run the current step was at the bottom of the list and below the fold on a phone; the fold keeps the sequence and puts the answer where the eye lands |
| The console's run controls (D1122, replacing D665's deferral) | **Start step n**, the **Move step n** menu and **Carry into a session…** in the Run view, and **Start a run…** on Work's header, each one call of the console sign-in session | AC-453 and AC-456 keep their console clauses; the API already does all four, so the person no longer needs her agent or a terminal for her own run |
| Where the run controls live (D1123) | In the Run view only, besides Start a run… on Work's header; Work's step sheet, My work and the inbox link to the step | A step is acted on where its needs, marks and evidence are in view, in one place to learn and test |
| What Move step n offers (D1124) | Only the moves the step's state allows, named by their result; never unverify or review_pass; skip only for an optional step or a run with no playbook; a block asks what it waits for | A menu of moves that would be refused teaches nothing; the reason a block gives fills the row's **What blocks it** fact |
| The carry's sessions of other projects (D1125) | Listed in a second group, disabled, each with **Works in Payments.** | Lea sees her Claude Code session and learns why it cannot take the run, instead of wondering where it went |
| How a run that failed reads (D423) | A failed check and a change request in words on the step; a run ended before its steps closed gets the state **Ended** with who and why | A failed check and a change request are part of a run that goes on, so they are not run states; a run ended early must not read Done |

See also: [the console's screens](console.md), [the design system](../../DESIGN.md), [the MCP App board](mcp-app.md).
