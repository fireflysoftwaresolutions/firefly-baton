# Changelog

This file lists what changes for the people who use and run firefly baton, release by release, newest first. It
follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow CalVer `YY.MM.PATCH`.

## Unreleased

The first release of firefly baton. To move a deployment of an earlier build to it, follow
[Upgrade a deployment](docs/operations/upgrade.md), with two differences:

- **Stop every replica of the earlier build before you run the migrations.** Revision `0089` removes the copy of
  each member's sign-in issuer and subject that earlier builds still read, so an earlier build cannot read members
  once it has run. If `0089` stops naming members with a sign-in subject and no identity of the deployment
  provider, link or correct those members, then run `alembic upgrade head` again: it drops nothing until every
  member is linked.
- **Run the migrations at a time of low traffic.** Revisions such as `0046`, `0089`, and `0090` wait for a moment
  when no request uses their tables. A revision that finds them busy for 30 seconds stops with
  `found … busy for 30 seconds; run alembic upgrade again`; nothing is lost, so run `alembic upgrade head` again.

### Added

- **Plans that decide who does what.** Each work item and each step of a run has a responsible, an accountable, and
  the people, teams, or agents consulted and informed. People ask to take work, the accountable or the plan's owner
  answers, and a plan's owner can open its unassigned work to anyone who takes it.
- **Distributing work.** A plan's owner previews who takes each unassigned unit, by hand, by capability, or by
  availability and load, and applies the preview as one change; people set their capacity, capabilities, and away
  days.
- **The work board.** A project's, a plan's, a team's, or your own items as cards in columns by state, with lanes by
  person, agent, team, plan, milestone, or priority, and work-in-progress limits that warn when a column is full.
  `baton board` names a card's holder as the console does: **Payments team** for a team, **Nobody yet** for work
  nobody holds.
- **Claims on any part of the work.** Claim a section, a slide, a sheet range, or a page of a document, a whole
  document, a dataset or a partition, or paths in a git repository before changing them. Whoever meets a claim
  learns who holds it, since when, why, and until when, and can wait in line, ask for a handoff, or pick other work.
  Every surface names a claim the same way, as a person names it: **EU fee report.docx › 3 Fees by country**,
  **Question: eu-fees-de**, a dataset's partition, or the files of a watched folder. Documents, sections, datasets,
  and questions read as words; paths and ids people type or copy show in the code typeface.
- **What needs you first in Live.** In use's line names the stuck claim that lapses first (its holder's session
  stopped sending heartbeats), then the first wait, then what is in use. Its **Needs attention** view lists the
  parts someone waits for and the parts of stuck claims, and a stuck claim's sheet opens with **Its session stopped
  sending heartbeats**, when the holder's agent was last seen, and when the claim lapses by itself.
- **Handoffs.** Pass claims, items, and runs to a teammate or to your own next session with five context notes; the
  receiver accepts with new claims, keeps them parked for their next session, or declines with a reason.
- **Decisions.** Ask a person to choose between 2 to 4 options, with the one you recommend, in a run, a project,
  or a cross-project initiative, and say when you need the answer. In auto mode baton takes the recommendation at
  once; in guided mode the decision waits in the person's inbox. A decision asked in an initiative names it in the
  inbox and on its sheet, and whoever reads one of the initiative's projects reads it; people who only view those
  projects cannot answer or withdraw it.
- **Projects, sources, milestones, and teams.** Projects with their sources (document libraries, folders, datasets,
  research corpora, and repositories), milestones with due dates, teams with leads, and project members and viewers.
- **Playbooks and runs.** Versioned procedures for market research, a document, a data analysis, or a code change,
  started as runs whose steps close only with their evidence and approvals. A step's approver sees which of its
  inputs they wrote and is never asked to approve what they produced, and a run on a withdrawn version stays on it
  and says which version fixes it.
- **Results, findings, and citations.** Record what work produced with its evidence, findings with the sources they
  cite, and re-checks of those sources.
- **A hash-chained journal.** Every change is a journal entry in the same transaction, attributed to the person, their
  agent, the device, and the session. Walk the trace from a result, an item, a plan, or a commit; read any state as
  of a past moment, and `baton` names the journal position and time it answered; from the SDK, read at least a state
  a program already saw, by the journal position of its answer; export a chain and verify it offline.
- **The console.** Seven modules: **You** (the inbox, your work, and your agents), **Overview**, **Work** (the
  board, items, plans, and runs), **Live** (who works now, and what is **In use**), **History** (results and the
  trace behind each), **Project settings** (members, sources, claim rules, and agent lessons), and **Organization**
  (people, teams, agents and devices, sign-in, data requests, and work types and playbooks). Every page has a light
  and a dark theme.
- **Runs from the console.** Start a run from Work's header. On a run's page, start a ready step; close an open
  step with how it went and what shows it; block, unblock, or reopen it, or skip an optional one, with a reason;
  and carry an orphaned run into one of your live sessions in its project. A refused control says why in one
  sentence, and a failure the console has no words for offers **Copy details** for your admin.
- **Buttons say what they are doing.** While baton works on a request, the button you pressed reads as its work,
  such as **Archiving…**, **Approving…**, or **Handing over…**, for screen readers too; it keeps its width and the
  keyboard focus, and another press sends nothing. The other way out of the same choice, such as **Cancel** or
  **Reject…**, waits until baton answers, and Escape keeps a busy dialog open.
- **The console says what an answer means.** When baton answers with a status and no details, the console says
  what that status means, such as "Someone changed this while you were reading. Reload the page to see the
  current version.", instead of saying that baton did not answer.
- **Claude and ChatGPT.** A remote MCP server at `/mcp` for claude.ai, Claude Desktop, Cowork, and ChatGPT. People
  sign in with their organization account, which a Keycloak realm passes on to baton, or use a 30-day connector
  token; chat hosts list the 22 tools people use in chat, and `/mcp/all` lists every tool.
- **Claude Code and Codex.** Hooks that start a baton session, brief the agent, and check each edit against live claims
  before it happens, plus git hooks for commits and pushes. If baton is unreachable, work continues and the events
  replay later.
- **Agents hear of others' new claims at their next turn.** When a teammate claims a section of the report your
  agent is working on, or paths on its branch of a repository, the agent's next answer says so: "since your last
  turn: Ben claimed EU fee report.docx › 3 Fees by country". In a chat app the next tool answer carries it; baton
  sends nothing in between.
- **Agents act in their own sessions over MCP.** What Claude Code and Codex do through baton's MCP server is
  recorded as the agent's, never as the person's. `baton mcp-headers` gives the host the session its hooks started,
  or starts the host's own session when they started none; when it cannot tell which host runs it, it prints `{}`
  and says why. A request or a handoff sent to an agent that is in fact a person's own terminal or console sign-in
  answers 422: "That is the person, not an agent: name the member." **If you set up Codex before this, run `baton
  hooks install --codex` once:** it adds `--host codex` and `--url` to Codex's header helper, without which Codex's
  MCP calls answer 401. `baton doctor` reports the old helper, and `baton doctor --repair` rewrites it.
- **An agent's MCP session renews itself.** When the host's own session token expires after 12 hours or is revoked,
  `baton mcp-headers` starts a new session, so the agent's MCP calls keep working. It never falls back to the
  person's own session.
- **The `baton` command.** Sign a device in with a code you approve in the console, and plan, take, assign, claim,
  hand over, and read the board, the inbox, standups, and reports from a terminal. Changes only a person may make
  answer `person-required` inside an agent session.
- **Import from devkit.** `baton import devkit` brings a devkit handoff repository into baton with its ids, versions,
  and history, with a dry run first and only the changes on a second run. A stopped import resumes with the same
  command, `baton import abandon` ends one that cannot complete, and the report counts the audit records baton
  could not verify, or `--refuse-unverified` refuses them; a new how-to walks an admin through importing a whole
  team's repository. Each member imports a shared handoff repository with their own audit trail: the machine they
  run it on maps to them without `--map`, and every other machine's trail is left out and named. baton takes an
  audit record only on the chain of its own file and machine, and only for the member mapped to that machine. The
  report says whom imported lessons reach, and an approved plan whose devkit changelog names no approver arrives as
  a draft.
- **Organization sign-in.** An organization's admins can sign its people in through its own Microsoft Entra ID
  tenant, Google Workspace domain, or another OpenID Connect provider such as Okta, from the console's **Sign-in**
  page: test the provider before turning it on, verify email domains so people go straight to it, let people of a
  verified domain join, map provider groups to teams, move existing members with one-time links that keep their
  work, and require the provider with 1 or 2 break-glass admins who sign in with a second factor. Members who stop
  signing in through the provider have their agents stopped after a window of 7 days by default, with a notice 2
  days before. Every refused sign-in is in the organization's journal with its reason, and a member is never
  matched by email. Keycloak realms stand in for Entra ID and Google Workspace in the development stack.
- **Invitations from a terminal.** Admins invite people by email with `baton invite add`, list open invitations with
  `baton invite ls`, and revoke one with `baton invite revoke`; a person joins when they sign in to the console with
  the invited address.
- **Tokens, delegations, and service accounts from a terminal.** `baton token ls` lists your tokens with their
  kind, scopes, last use, and end, never a secret, and `baton token revoke` ends one with a reason. `baton
  delegation grant` lets a service account's program act for you in the projects you name for 1 to 30 days, and
  the program gets its token with `baton delegation token`. Admins create, disable, and enable service accounts
  and issue their tokens with `baton service-account`. A secret prints once, alone on standard output.
- **Your data.** Each person asks for a JSON copy of the personal data baton holds about them, ready within an hour
  with a notice in their inbox and a `processing` section that says where each category comes from, how long it is
  kept, and who receives it, and downloads it once. The copy holds every category of the processing notice: their
  data protection requests, the work that names them, their sign-in records, the person confirmations they
  answered, the text that mentions them except where they may no longer read it, and the journal entries others
  made about them, with the reasons those people wrote. They ask for its erasure, which an admin approves or refuses
  with a reason. An export that fails 5 times in a row ends as failed, with a notice in the person's inbox, and they
  can ask again.
- **Erasure that reaches every copy.** Erasing a member also deletes the provider tests they started, the subjects
  cloud runners carry for them, their connector revocation marks, their break-glass naming, every invitation to
  their email in any case, their away periods, and their capabilities. It erases the text of the reasons others
  wrote on records about them: their data requests and the notices of them, their project grants, the links that
  moved their sign-in, the journal entries about them, and a notice reason only they received. Each text keeps its
  commitment, so the journal still verifies.
- **Short-lived records go on time.** Console sessions go 30 days after they end, invitations nobody accepted 30
  days after they expired, provider tests a day after they ended with the claims of the admin who ran them, and a
  person confirmation's summary goes with its confirmation, a day after it expired. Links that move a person's
  sign-in follow the journal's retention, and their reasons are erased with them.
- **The live board in chat.** Claude and ChatGPT show baton's live board where the host supports MCP Apps: live
  sessions and claims, conflicts that concern you, and handoffs waiting for you.
- **Lessons.** Record lessons from mistakes, count repeats, and recall them in sessions; a lesson an agent wrote
  reaches the team only after a person confirms it.
- **Shared folders that are not git.** `baton watch` records the edits saved in a synced SharePoint, OneDrive, or
  Google Drive folder, with the `watch` extra, and warns within 10 seconds when a saved file is someone else's
  claim; it never blocks or changes a file.
- **Agents by device.** baton tells a person's agents apart by their host and the device or connector they run on,
  so the same app on two computers is two agents; **My agents** groups them by where they run and never hides one.
- **Sessions an agent acts in.** A credential acts only in its own sessions: an agent that acts for a person cannot
  reach that person's sessions on another device, and an admin's forced stop of someone's session is the admin's own
  act, from the console or with an admin token, never their agent's. A service account's delegated token names only
  the sessions that service account opened, so it never reaches the claims of the person's other sessions or moves
  their lease, and a handoff that would carry a claim its sender does not reach answers 404.
- **My work.** Work items and the steps of runs in one list per project, in the columns Work, State, Who does it,
  and Due, with what each pending step waits for, or **Ready to start**.
- **One format for every time a client sends.** Request bodies, `as_of` and other query times, hook events, and a
  watched folder's observations read a time as RFC 3339 with its offset, with any fraction and `t` and `z` in lower
  case. A request with a time without an offset, or with a leap second, answers 422; a hook event's unreadable time
  is left out, and a session that started offline counts its outage from a readable one.
- **Operations.** Configuration through the environment, a Compose stack for local use, a server image, a PostgreSQL
  installation with separate owner and runtime roles, row-level security per organization, retention from 3 to 120
  months with legal hold, and health, readiness, and metrics endpoints.
- **Documentation.** A first-project tutorial in which a person, a Claude agent, and a ChatGPT agent write a research
  brief; a page for each console module; how-to guides for a team's week, taking over work, watching a shared
  folder, recovering after an outage, reading a past moment, and personal data; explanations of claims, handoffs, plans, agents, the journal,
  time travel, identity and sign-in, and resilience; how-to guides for each step of organization sign-in, from
  setting up Entra ID, Google Workspace, or another provider to break-glass and refused sign-ins; references for
  every configuration key and MCP tool, generated from the code and the
  contract, and for problem types, exit codes, and limits; a page for each surface, Claude, ChatGPT, the Claude Code
  and Codex plugins, their cloud sessions, and the programs built on the Claude Agent SDK, the OpenAI Agents SDK,
  the Claude API's MCP connector, Claude Managed Agents, or the Responses API (with the `baton` commands that make
  the program's token), each with a **Release check** table of the release, plan, and date of the
  surface's last check on a real account; and operator's guides to deploy, with how Claude, ChatGPT, and cloud
  sessions reach a self-hosted baton over HTTPS on port 443 and each vendor's and cloud's allowlist entry, verify the
  image, upgrade, back up and restore, monitor, rotate keys, and release.
- **Signed releases.** Install the `baton` command with one paste command on macOS, Windows 11, and Linux: the
  release's `install.sh` or `install.ps1` installs it from the files of the GitHub release, never from a package
  index, and checks every file by its hash; run it again to upgrade. `baton doctor` opens with **installed by**,
  which says how the command was installed and how to upgrade it, and fails a `baton`, or a package it installs with
  it, that came by name from a package index or from a file other than its own wheel of the release, with the
  commands that replace it. Programs name the SDK's wheel on the release by
  its address and hash. The server comes as the image `ghcr.io/fireflysoftwaresolutions/firefly-baton-server`,
  signed with cosign and with its SBOM. Every release file, the Claude Code and Codex plugins, the skill, the
  ChatGPT app, and the cloud setups included, has a build provenance attestation and is listed in the signed
  checksums.

### Security

- **Forwarded headers count only from listed proxies.** `PYFLY_BATON_TRUSTED_PROXIES` is the one setting that
  decides whose `X-Forwarded-For` counts; Uvicorn's own forwarded header handling is off, and `X-Forwarded-Proto` is
  never read.
- **The management port stays closed.** The prod profile refuses to start when a setting would put the actuator on
  the API's port, expose another endpoint, show health details, or turn on pyfly's administration page.
- **A switched-off surface names only whom the organization chose.** A refused agent learns the organization's name
  and, as its admins set it, nobody, a contact text, or up to 3 admins by display name.
- **A plan you may not see stays hidden.** It answers "No such plan" as one that does not exist, also as the
  successor of a plan you supersede, whatever your rights on the plan it replaces. On a board grouped by plan, the
  work of every plan you may not see shares one **Unknown plan** lane, and those cards name no plan.
- **A compromised token's period is bounded.** Revoking a token as compromised journals the period it could be
  used: from the moment you name, never before the token was issued, to the revocation; a moment after now answers
  422. Once revoked, its member after a fresh console sign-in, or an admin, can report it compromised again for the
  period up to its revocation, and nothing more is revoked.
- **An agent never acts as the person at the MCP server.** `/mcp` and `/mcp/all` refuse the token of a person's own
  session, the one behind their `baton` commands in a terminal or their console sign-in, with 403 `forbidden`, which
  says to update the `baton` command and restart the agent. An agent with an older `baton` command stops instead of
  acting as the person.
- **Codex's session token goes only to Codex's server.** Codex's header helper names the server it serves with
  `--url`, the `url` of Codex's `[mcp_servers.baton]` table, so after `baton logout` or a `baton login` to another
  server it never sends one server's session token to another. A helper without `--url` prints `{}` until you run
  `baton hooks install --codex` or `baton doctor --repair`.
- **Signing out removes the agents' MCP tokens too.** `baton logout` also removes the tokens of the MCP hosts' own
  sessions from this device. It ends no session on the server, so a token a host already holds works until it
  expires; to stop them at once, end them first with `baton session ls` and `baton session end`, as the logout help
  says.
- **Only the person grants delegations and revokes tokens and devices.** An agent's credential, a session,
  connector, or delegated token, cannot let a service account act for its member, revoke the member's delegations
  or other tokens, or revoke any of the member's devices, the one it runs on included: it answers 403
  `person-required`, which names the console page and the command to use. From the `baton` command these changes
  go through a person confirmation. Signing out still revokes the calling token, and the device token its own
  device, at once.
- **A person confirmation names what it changes.** The summary a person approves names each target, such as a
  device, a token, a delegation's service account, a project, a run, or a step, instead of its id. A name a person
  or an agent chose shows in « », such as `Revoke token (device, «ana-mbp»)`, and can never close its quotes, so
  it cannot pass for baton's own words. When names would make the summary longer than 500 characters, every target
  shows as its id.
- **Every request is traced, and its log lines name the caller.** The server traces every request whatever sampled
  flag its caller sends, in the image or run any other way, and does not apply a sampler that
  `OTEL_TRACES_SAMPLER` names: the start logs a warning, and sampling belongs in an OpenTelemetry Collector. Each
  request is one server span, and its log lines carry the caller's member or service account id and the
  correlation id the caller gets back in `X-Correlation-Id`.
