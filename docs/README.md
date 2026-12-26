# firefly baton documentation

This is the index of baton's documentation. New to baton? Start with a tutorial; then find the task, the fact, or
the idea you need below.

## Tutorials

- [Getting started](getting-started.md): run baton on your machine with a demo team, sign in to the console and the
  terminal, and open your first work item.
- [Your first project: a research brief with two agents](tutorials/first-research-brief.md): plan a brief, give its
  parts to a Claude agent and a ChatGPT agent, claim, hand over, record results, and read the history.

## How-to guides

### Connect and install

- [Connect Claude](connect-claude.md): claude.ai, Claude Desktop, Cowork, the mobile apps, and Claude Code.
- [Connect ChatGPT and Codex](connect-chatgpt.md): ChatGPT, and Codex with its hooks and MCP server.
- [Connect programs built on an agent SDK or API](connect-sdk-and-api.md): the Claude Agent SDK, the OpenAI Agents
  SDK, the Claude API's MCP connector, Claude Managed Agents, and the Responses API, with the token baton commands
  make for the program.
- [Install the clients](how-to/install-the-clients.md): the `baton` command and the hooks on macOS, Windows, and
  Linux, from the GitHub release with one command; the upgrade and the removal.

### Work together

- [Work together](work-together.md): plan who does what, take and distribute work, claim parts, and hand work over.
- [Run a team's week](how-to/run-a-teams-week.md): the routine of a team lead, from Monday's plan to Friday's report.
- [Take over work from someone](how-to/take-over-work.md): continue work that was handed to you, held by someone
  away, or left by someone who left.
- [Watch a shared folder](how-to/watch-a-shared-folder.md): record the edits saved in a synced SharePoint, OneDrive,
  or Google Drive folder, and be warned when a file is someone else's claim.
- [Recover after an outage](how-to/recover-after-an-outage.md): get the work done while baton was away back into
  baton.
- [See what the state was last Tuesday](how-to/read-a-past-moment.md): read any page or command at a past moment.
- [Export and erase personal data](how-to/export-and-erase-personal-data.md): a copy of your data, its erasure, and
  an admin's answer.

### Sign in through your organization's provider

- [Set up Microsoft Entra ID](how-to/set-up-microsoft-entra-id-sign-in.md): register baton in Entra ID, add,
  test, and turn on the provider, and change its secret.
- [Set up Google Workspace](how-to/set-up-google-workspace-sign-in.md): an OAuth client for your Workspace domain.
- [Set up another OpenID Connect provider](how-to/set-up-another-openid-connect-provider.md): Okta, Auth0, or any
  provider that speaks OpenID Connect.
- [Try organization sign-in locally](how-to/try-organization-sign-in-locally.md): Keycloak realms that stand in for
  Entra ID and Google Workspace.
- [Verify an email domain](how-to/verify-an-email-domain.md): route people by their work email, and let them join.
- [Map provider groups to teams](how-to/map-provider-groups-to-teams.md): keep teams in step with groups.
- [Move members to your provider](how-to/move-members-to-your-provider.md): links that keep each person's work, and
  unlinking a wrong identity.
- [Require your organization's provider](how-to/require-your-organizations-provider.md): the only way in, and the
  suspension window for people who left.
- [Sign in as a break-glass admin](how-to/sign-in-as-a-break-glass-admin.md): get in when the provider fails.
- [Find out why a sign-in was refused](how-to/find-out-why-a-sign-in-was-refused.md): what the person saw and what
  the journal records.

### Bring work in

- [Import from devkit](import-from-devkit.md): bring a devkit handoff repository into baton, resume an import that
  stopped, and read its report.
- [Import your team's handoff repository](how-to/import-a-teams-handoff-repository.md): as an admin, import a whole
  team's repository with every identity mapped.
- [The pull request check](../integrations/github-action/README.md): check a pull request's paths against live
  claims in GitHub Actions.

### Run a deployment

- [Operations](operations.md): configure the server, create the organization, and set retention and legal hold.
- [Deploy baton](operations/deploy.md): PostgreSQL, Keycloak, the replicas, and the first admin, and the local stack
  with Docker Compose.
- [Install and verify the server image](operations/install-the-server-image.md): the image, its signature, its SBOM,
  and the release files.
- [Upgrade a deployment](operations/upgrade.md): migrations, then the replicas one at a time.
- [Back up and restore](operations/back-up-and-restore.md): backups, the restore, and the restore drill.
- [Monitor a deployment](operations/monitor.md): health, readiness, metrics, alerts, and scheduled jobs.
- [Rotate keys and tokens](operations/rotate-keys-and-tokens.md): tokens, the key ring, client secrets, and database
  passwords.
- [Runbooks](operations/runbooks/README.md): one per failure, with detection, impact, steps, and verification.
- [Release a version](operations/release.md): for maintainers, from the release branch to the GitHub release and
  the container registry.

### Work on baton's code

- [Development](development.md): for contributors, prove that a test can fail in a copy of the repository, with no
  git.

## Reference

### The console's modules

- [Console](console.md): the map of the seven modules and every page's address.
- [You](reference/console/you.md): Inbox, My work, My agents, and Your data.
- [Overview](reference/console/overview.md): what a project is and where it stands.
- [Work](reference/console/work.md): the board, work items, plans and who does what, and milestones.
- [Live](reference/console/live.md): who works now, what each holds, and who waits.
- [History](reference/console/history.md): results, findings, citations, checks, the trace, and accounting.
- [Project settings](reference/console/project-settings.md): members and roles, sources, claim rules, and agent
  lessons.
- [Organization](reference/console/organization.md): people, teams, agents and devices, work types, data requests,
  and sign-in.

### Interfaces

- [Command reference](cli.md): every `baton` command with its options, generated from the CLI.
- [Exit codes](reference/exit-codes.md): what each exit code of the `baton` command means.
- [MCP tools](reference/mcp-tools.md): every tool with its arguments and answer, generated from the contract.
- [REST API](reference/rest-api.md): authentication, pages, retries, concurrency, versions, and past moments.
- [Events and hooks](reference/events-and-hooks.md): journal entries, the live stream, and what each hook does.
- [Contracts](../contracts/README.md): the REST, MCP, hooks, and events contracts, and the registry documents.

### Facts and figures

- [Configuration](reference/configuration.md): every server setting, generated from the code.
- [Problem types](reference/problem-types.md): every error, what it means, and what to do.
- [Limits and budgets](reference/limits.md): the limits baton enforces and the response times it keeps.
- [Glossary](architecture/glossary.md): one meaning for each word baton uses.

## Explanation

### Concepts

- [Claims](concepts/claims.md): who changes which part right now, leases, waits, and fencing.
- [Handoffs](concepts/handoffs.md): passing claims, items, and runs on with their context.
- [Plans and who decides](concepts/plans-and-who-decides.md): plans, the four roles, take requests, and
  distribution.
- [People and their agents](concepts/people-and-agents.md): what an agent may do for its person, and what only the
  person may do.
- [Sessions, devices, and hosts](concepts/sessions-devices-and-hosts.md): where the work happens, and how each host
  connects.
- [Organizations and row-level security](concepts/organizations-and-row-level-security.md): how organizations stay
  apart, and project roles.
- [Identity and sign-in](concepts/identity-and-sign-in.md): who signs a person in, why a member is never an email,
  the suspension window, device codes, and one kind of token per job.
- [The journal](concepts/journal.md): the hash-chained record of every change, and how to verify it.
- [Traceability](concepts/traceability.md): the trace graph in W3C PROV terms.
- [Time travel](concepts/time-travel.md): every state at any past moment.
- [Determinism and state verification](concepts/determinism-and-state-verification.md): the same answer every time,
  and the proof.
- [Resilience](concepts/resilience.md): fail open, the outage buffer, and recovery targets.
- [Privacy and retention](concepts/privacy-and-retention.md): what baton keeps, for how long, and erasure.

### Design

- [Architecture overview](architecture/overview.md): the design, its forces, and its bounded contexts.
- [Decisions](adr/README.md): the architecture decision records.
- [Security](security/threat-model.md) and [compliance](compliance/processing-notice.md): the threat model, the
  controls, and what baton processes.
- [Testing strategy](testing/strategy.md): how baton is tested.

## See also

[README](../README.md) · [CHANGELOG](../CHANGELOG.md)
