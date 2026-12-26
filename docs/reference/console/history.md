# History

This page describes the console's History module: what a project produced, and who and what made each result. It
reads the project's ledger and changes nothing.

Auditors, team leads, and anyone after a result use it: to see what a report rests on, which dataset version an
analysis read, or which person, agent, device, and session made a commit.

## Views

| View | Route | What it answers | What you do there |
| --- | --- | --- | --- |
| Results | `/projects/:org/:project/history` | What the project produced, newest first, with who recorded each result and when | Open a result; **Look up** a result by name, version, or commit |
| A result's trace | the same page, from a result | What the result came from, and what came of it | Walk **up** (what it used), **down** (what used it), or **both**; open a node's **Details** |
| All projects | `/history` | Every project's results, with a project column | Auditors and admins start here |
| Standup | `/projects/:org/:project/history/standup`; `/history/standup` for all projects | What each person closed, started, and blocked on one day, the results they recorded, and their handoffs and session notes | Pick a day with the arrows or the day button (it opens on the weekday before today); **Filter** by person or team; **Copy as Markdown** for a handoff note |

## Results, findings, citations, and checks

A **result** is what work produced, recorded by reference and digest, never by its contents:

| Kind of work | Results |
| --- | --- |
| Documents | A document version, a file, a report, a deck |
| Data | A dataset version, an analysis |
| Decisions | A decision with its options and the choice |
| Code | A commit, a pull request, a CI run, a release tag, a deployment, a test report |

A **finding** is a statement the work rests on, with at least one **citation**: an address, a DOI, or another
result, the time it was retrieved, and the quoted passage. A **check** is evidence about a result, such as a test
run, a review, or a **fact check** that re-reads a finding's sources and reports each one unchanged, changed, gone,
or unreachable. A finding whose source changed is marked, so nobody relies on it without looking again.

Anyone but a result's author may approve it, a colleague who wrote some of its findings included. In this release,
an approval does not list the approver's own findings, and a result does not link back to the run that produced it.

## The trace

The trace links each result to the activity that produced it, the work item and the plan it belongs to, and the
person, the agent, the device, and the session behind it, in W3C PROV terms. Opening an older session's details
asks you for a reason, which the journal keeps. See [Traceability](../../concepts/traceability.md).

## A past moment

The time control shows History, and every other page, as it was at a past moment; see
[Read a past moment](../../how-to/read-a-past-moment.md). Results older than the organization's retention are not
shown.

## Accounting: who did what, and for how long

The console shows what happened, not how long each person took: **Standup** lists each person's day, and a work
item's **Spent** counts your own time, and others' time only on days when you and at least 2 others worked on the
item, from a week after each day; it reads **Not shown yet** while none of the time may be counted for you. The
[`baton report`](../../cli.md#baton-report) and [`baton standup`](../../cli.md#baton-standup) commands give a
project's report over 1 to 90 days and what happened since a time, per member, project, or team. Time per person is
shown only to that person, and no page ranks people by output.

## See also

[Console map](../../console.md) · [The journal](../../concepts/journal.md) ·
[Time travel](../../concepts/time-travel.md) · [Run a team's week](../../how-to/run-a-teams-week.md)
