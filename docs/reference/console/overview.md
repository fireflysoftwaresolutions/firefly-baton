# Overview

This page describes a project's Overview in the console: the front page that says what the project is and where it
stands, and leads to the module that answers the next question.

Everyone who can see the project uses it: a team lead at the start of the day, a newcomer to the project, an
auditor before they read its history. Its route is `/projects/:org/:project`, such as
`/projects/acme/eu-fee-launch`.

## What it shows

| Card | What it answers | Where it leads |
| --- | --- | --- |
| **Where it stands** | The project's state, the next open milestone and its due date | **Open Work** |
| **Right now** | How many people and agents work in the project now | **Open Live** |
| **In the way** | What is blocked, overdue, or over a column's limit | **Open Work**, filtered to what is in the way |
| **Handoff note** | The project's purpose, current state, decisions, and gotchas, kept for whoever comes next | Read it here; change it with `baton note` |

The Overview lists no people and no work items: it links to **Work** and **Live**, which do.

## Main tasks

- **Start a new project's work.** A project without work offers **Add work item** and **Connect a source**.
- **Read the handoff note** before you join a project; [`baton note`](../../cli.md#baton-note) changes it.
- **Unarchive a project.** An archived project takes no new claims or changes; a maintainer unarchives it from
  [Project settings](project-settings.md).

## Who can see a project

A project is visible to its whole organization or to its owning team only. A member outside the team of a
team-only project reads that the project is visible to its team only, and nothing else about it. A viewer sees
the project and never claims, writes, or comments in it; see
[Organizations and row-level security](../../concepts/organizations-and-row-level-security.md).

## See also

[Console map](../../console.md) · [Work](work.md) · [Live](live.md) · [Project settings](project-settings.md)
