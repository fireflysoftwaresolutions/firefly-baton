# Plans and who decides

This page explains how baton decides who does what: plans that hold the work, the four roles on every unit of
work, how people ask for and give out work, and who may change each of those decisions.

## A plan holds the work for one goal

A plan is a Markdown document with an owner: a plan, a spec, a decision record, a document, a spike, or a bug fix.
Plans, specs, spikes, and bug fixes hold work: each work item and each playbook run belongs to at most one of them.
Decision records and documents hold none. A plan also has settings, versioned apart from its text, so changing them
never touches the text's approval:

- **Open to take:** whether anyone in the project may take its unassigned work without asking.
- **Default accountable:** who answers for a new step when nobody else is named.
- **Milestone:** what the plan aims at.

A plan is a draft until it is approved. Revisions keep every version, and a superseding plan takes over the open
work of the one it replaces, with a reason, and the old plan takes no new work. Only work of the successor's own
scope moves: an open item of the successor's project or linked to its initiative, and a running or blocked run in
its project or in a project of its initiative. If any of the old plan's open work lies outside that scope, baton
names each item or run and moves nothing. Superseding needs the right to write to both plans.

A plan you may not see answers exactly as one that does not exist: reading it, its work, or its revisions, adding
work to it, or superseding it answers "No such plan." Superseding a plan with a successor you may not see answers the same,
whatever your rights on the plan it replaces: baton checks that you may see both plans before it checks any right.
On a work board grouped by plan, the work of the plans you may not see shares one **Unknown plan** lane, and those
cards name no plan. A hidden plan's existence never leaks to someone outside its project or initiative.

## Four roles on every unit of work

Every work item and every step of a run has:

| Role | Who | What it means |
| --- | --- | --- |
| Responsible | One person, one agent with its person, or a team until someone takes it | Does the work |
| Accountable | One person, never a team or an agent | Answers for it, is told when it moves, decides requests to take it |
| Consulted | People, teams, or agents | Are asked for input; never block a change |
| Informed | People, teams, or agents | Are told of changes; an item's informed are its watchers |

One rule decides who may change which role, whatever the path: a **Give to…** in the console, `baton work assign`,
a take, a move between lanes on the board, or a distribution. Replacing a responsible or an accountable needs a
reason of 10 to 500 characters. Work someone is doing right now (an item under another person's lock, a step a live
session runs) answers `work-in-progress`, naming the holder and the handoff that would move it.

## Asking for work, and giving it out

- **Take.** When nobody does a unit and its plan is open to take, or it belongs to your team, you take it at once.
- **Ask to take.** Otherwise your request goes to whoever decides: the unit's accountable, else the plan's owner,
  else a maintainer. They accept or decline with a reason you read.
- **Hand back.** You can set your own work back to unassigned, with a reason; whoever assigned it and the accountable
  are told.
- **Distribute.** A plan's owner previews who would take each unassigned unit, by capability, by availability and
  load, or both. The preview changes nothing. Applying it changes exactly what was previewed, as one change: when
  anything it read has changed since (someone's capacity, a unit's state), baton refuses and shows a fresh preview
  with the differences in words.

People set their own capacity (how many units they take at once), capabilities (such as research, writing, data),
and away days, so a distribution never proposes work to someone who is away.

## What an agent may decide alone

An agent acts for its person and never has more rights than them. On its own, it may take or ask to take work for
itself or its person, move work between its person and that person's agents, change the state of work assigned to
them, run the steps of its own run, create plans its person owns, and preview a distribution.

A change to **another person's** work answers `person-required`, which names the console page and the command where
the person makes it. Three chat tools are the exception: applying a distribution, answering a take request, and an
assignment change count as the person's own when the person confirms them in their own Claude, Cowork, or ChatGPT
chat. Projects, milestones, teams, board limits, capacity, capabilities, and away days have no agent path at all.

## Why it works this way

- **One accountable person per unit** means somebody always answers for the work, even when an agent does it.
- **A preview, then the exact apply** means nobody's work changes behind their back because the data moved while a
  lead was deciding.
- **People decide about people.** An agent told by an injected instruction to reassign a colleague's work cannot do
  it; the person must.

## See also

[Work together](../work-together.md) · [Work](../reference/console/work.md) ·
[People and their agents](people-and-agents.md) ·
[ADR 0044: plans decide who does what](../adr/0044-plans-decide-who-does-what.md)
