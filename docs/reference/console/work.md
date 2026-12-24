# Work

This page describes the console's Work module: what a project has to do, who is responsible for each part, and
what is in the way. It holds the project's work items, their runs, its plans, and its milestones.

Team leads use it to decide who does what and to move work on; every contributor uses it to find their part and to
ask for work. Its home is the board, grouped by person.

## Views and pages

| View or page | Route | What it answers | What you do there |
| --- | --- | --- | --- |
| Board | `/projects/:org/:project/work` | Where each item stands, and who has it | **Add work item**, **Give to…** on a card, **Move to…** another column, **Show columns** |
| List | `…/work/list` | The same items as a list, to filter and sort | Filter by type, state, person, or milestone |
| Plans | `…/work/plans` | Which plans the project follows, and whether each is covered | Open a plan |
| Milestones | `…/work/milestones` | What the project aims at, and by when | **Add a milestone**, **Close milestone…** (maintainers) |
| A work item | `/items/:id` | What the item is, where it stands, who holds each role, and what the work produced | Comment, **See its changes**, open its run |
| A run | `/runs/:run`; a run of an item opens as the item's **Run** tab, `/items/:id/run` | The Run view: the steps of a playbook run, their evidence, and their approvals | Read it; steps close from agents and the CLI |
| A plan | `/plans/:id`, `…/text`, `…/changes` | **Who does what**, the plan's text, and its revisions | **Take it**, **Ask to take it**, **Hand back…**, **Distribute…** (the plan's owner) |

## Work items

A work item is one piece of the work, of a type the organization defines. Its id starts with the type's prefix:

| Type | Prefix | Type | Prefix |
| --- | --- | --- | --- |
| Research | `RS-` | Decision | `DEC-` |
| Document | `DOC-` | Review | `RV-` |
| Data | `DAT-` | Task | `T-` |
| Analysis | `AN-` | Feature | `F-` |
| Deliverable | `DLV-` | Bug | `B-` |
| Spike | `S-` | | |

Each type has a template with its fields and done-when criteria; see [Organization: Work types](organization.md#work-types).

A run keeps the playbook version it started with, even after that version is withdrawn: its steps start, close, and
reopen as that version defines them. A new start that names a withdrawn version is refused with
`schema-withdrawn`, which names the version that replaces it; a start that names no version takes the latest one
that is not withdrawn. The Run view of a run on a withdrawn version says so, such as **Follows Vendor due diligence,
version 1, which is withdrawn and fixed by version 2**, with **version 2** a link to the playbook's page. A line
under it says when and why, such as **Withdrawn on Dec 20; this run stays on version 1, as its steps say.**, followed
by the reason given when the version was withdrawn.

An item's page has five sections: **What it is**, **Work and results** (its activities, runs, and the results they
recorded), **Comments**, **Who does what**, and **Details**. **See its changes** in its menu lists every change
with who made it and why.

Someone who works on an item holds its lock, so two people never work on the same item by accident; the lock
lapses when its holder stops renewing it. Others can still comment.

## Who does what

Each item and each step of a run has four roles: one **responsible** (a person, an agent with its person, or a team
until someone takes it), one **accountable** person, and people, teams, or agents **consulted** and **informed**.

- **Give to…** on a card, an item, or a step is the one action that changes who does it. Its dialog lists who can
  take the work, with their capabilities and load.
- **Ask to take it** sends a request to the unit's accountable, else the plan's owner, else a maintainer; the card
  reads **Ana asks to take** until they answer. When nobody holds the work and the plan is open to take, **Take it**
  gives it to you at once.
- **Distribute…** on a plan proposes who takes each unassigned unit, by capability, by availability and load, or
  both, and applies the preview as one change. People set their own capacity, capabilities, and away days.

A change to another person's work needs that person, never their agent; the console asks for a fresh sign-in
before it. See [Plans and who decides](../../concepts/plans-and-who-decides.md).

## The board

Cards sit in columns by state, with lanes by person, agent, team, plan, milestone, or priority; each person's
agents sit under them. With lanes by plan, the cards of plans you may not see share one **Unknown plan** lane and
name no plan. A lead sets a column's work-in-progress limit; going over it warns and never refuses.

## Main tasks

- [Decide who does what in a plan](../../work-together.md#decide-who-does-what-in-a-plan)
- [Take work](../../work-together.md#take-work)
- [Distribute a plan's open work](../../work-together.md#distribute-a-plans-open-work)
- [Run a team's week](../../how-to/run-a-teams-week.md)
- [Take over work from someone](../../how-to/take-over-work.md)

Writing a plan and editing an item's fields happen through your agent or the `baton` command:
[`baton plan`](../../cli.md#baton-plan) and [`baton task`](../../cli.md#baton-task).

## See also

[Console map](../../console.md) · [Live](live.md) · [History](history.md) ·
[ADR 0045: the work board, projects, and teams](../../adr/0045-work-board-projects-and-teams.md)
