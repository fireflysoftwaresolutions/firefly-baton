# Changelog

This file lists what changes for the people who use and run firefly baton, release by release, newest first. It
follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow CalVer `YY.MM.PATCH`.

## Unreleased

The first release of firefly baton.

### Added

- **Plans that decide who does what.** Each work item and each step of a run has a responsible, an accountable, and
  the people, teams, or agents consulted and informed. People ask to take work, the accountable or the plan's owner
  answers, and a plan's owner can open its unassigned work to anyone who takes it.
- **Distributing work.** A plan's owner previews who takes each unassigned unit, by hand, by capability, or by
  availability and load, and applies the preview as one change; people set their capacity, capabilities, and away
  days.
- **The work board.** A project's, a plan's, a team's, or your own items as cards in columns by state, with lanes by
  person, agent, team, plan, milestone, or priority, and work-in-progress limits that warn when a column is full.
- **Claims on any part of the work.** Claim a section, a slide, a sheet range, or a page of a document, a whole
  document, a dataset or a partition, or paths in a git repository before changing them. Whoever meets a claim
  learns who holds it, since when, why, and until when, and can wait in line, ask for a handoff, or pick other work.
- **Handoffs.** Pass claims, items, and runs to a teammate or to your own next session with five context notes; the
  receiver accepts with new claims, keeps them parked for their next session, or declines with a reason.
- **Projects, sources, milestones, and teams.** Projects with their sources (document libraries, folders, datasets,
  research corpora, and repositories), milestones with due dates, teams with leads, and project members and viewers.
- **Playbooks and runs.** Versioned procedures for market research, a document, a data analysis, or a code change,
  started as runs whose steps close only with their evidence and approvals.
- **Results, findings, and citations.** Record what work produced with its evidence, findings with the sources they
  cite, and re-checks of those sources.
- **A hash-chained journal.** Every change is a journal entry in the same transaction, attributed to the person, their
  agent, the device, and the session. Walk the trace from a result, an item, a plan, or a commit; read any state as
  of a past moment; export a chain and verify it offline.
- **The console.** The board, your work, the inbox, projects and their work, plans and who does what, the claims map,
  the trace, lessons to confirm, project policy, teams, members, devices and connectors, data requests, and types and
  playbooks. Every page has a light and a dark theme.
- **Claude and ChatGPT.** A remote MCP server at `/mcp` for claude.ai, Claude Desktop, Cowork, and ChatGPT, with sign-in
  through your organization's Keycloak or a 30-day connector token; chat hosts list the 20 tools people use in chat,
  and `/mcp/all` lists every tool.
- **Claude Code and Codex.** Hooks that start a baton session, brief the agent, and check each edit against live claims
  before it happens, plus git hooks for commits and pushes. If baton is unreachable, work continues and the events
  replay later.
- **The `baton` command.** Sign a device in with a code you approve in the console, and plan, take, assign, claim,
  hand over, and read the board, the inbox, standups, and reports from a terminal. Changes only a person may make
  answer `person-required` inside an agent session.
- **Import from devkit.** `baton import devkit` brings a devkit handoff repository into baton with its ids, versions,
  and history, with a dry run first and only the changes on a second run.
- **Lessons.** Record lessons from mistakes, count repeats, and recall them in sessions; a lesson an agent wrote
  reaches the team only after a person confirms it.
- **Operations.** Configuration through the environment, a Compose stack for local use, a server image, a PostgreSQL
  installation with separate owner and runtime roles, row-level security per organization, retention from 3 to 120
  months with legal hold, and health, readiness, and metrics endpoints.
