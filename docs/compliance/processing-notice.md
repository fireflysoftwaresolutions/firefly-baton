# Processing notice: what firefly baton records about you

This notice tells members of an organization that runs firefly baton (baton) what baton records about them, why,
on which legal basis, for how long, who receives it, and how to use their data protection rights. It covers baton
v1 as designed in [the architecture overview](../architecture/overview.md) and
[the data model](../architecture/data-model.md). The organization that deploys baton is the controller and
publishes this notice. Firefly Software Solutions writes the software; it does not receive your data from a
self-hosted deployment.

> **Before publishing.** The organization fills in the fields below and removes this box. The notice must reach every
> member before their first sign-in (see [controls.md](controls.md), CO-30), and the organization keeps each
> published version. Items marked "legal review" are open questions for counsel ([dpia.md](dpia.md#questions-for-counsel)).

| Field | Value for this deployment |
| --- | --- |
| Controller (legal name, address) | _to fill in_ |
| Privacy contact, and the data protection officer if one is appointed | _to fill in_ |
| Where baton, its database and its backups run (provider, country) | _to fill in_ |
| Identity provider (Keycloak or other) and where it runs | _to fill in_ |
| Journal retention chosen (3 months to 10 years; default 13 months) | _to fill in_ |
| Surface families turned on: Claude connectors, ChatGPT app, API and SDK tokens (each off by default) | _to fill in_ |
| Version and date of this notice | _to fill in_ |

## In short

- baton records **who works on what**: your name and email, your devices and agents, your sessions, the files and
  tasks you or your agents claim, hand off and finish, and the text you write in baton (reasons, notes, comments,
  status blocks, handoff context, item descriptions, plans, lessons).
- baton **never records** file contents, diffs, prompts, transcripts, command lines, keystrokes or screens.
- Your **active time** and your agents' time are shown **only to you**. Any total shown to others covers at least 3
  people. baton never ranks or compares people.
- baton records are **not used to measure your performance or to control your working time**.
- When you use an AI agent with baton, baton gives that agent colleagues' names and some of their text, and the
  agent sends it to its vendor (Anthropic for Claude, OpenAI for ChatGPT and Codex) under **your own account's
  terms**. Read [member-guidance.md](member-guidance.md) before you connect one.

## What baton records

| Category | Data | Where it comes from |
| --- | --- | --- |
| Identity | Display name, email, identity provider issuer and subject, organization role, team memberships, time zone, account state and dates | The identity provider at sign-in; the admin who invites you; you (name and time zone) |
| Devices | Device name you choose, platform and OS version, a hash of a random installation id, connector host (such as claude.ai), cloud runner platform, state | `baton login` and the device approval page; the connector sign-in |
| Device sign-in requests | Requested device name, platform, country of the requesting IP address (two letters, not the address) | The device login flow; deleted 1 day after expiry |
| Agents | The agent host kind (`claude-code`, `codex`, `mcp:claude-ai`, `mcp:chatgpt`, SDKs) and an optional label | Created on your first session with that host |
| Tokens and console sessions | Only SHA-256 hashes of tokens and cookies, with creation, last-use and expiry times | Issued by baton |
| Sessions and presence | Session start and end, state (active, idle, stale, ended), last activity and last heartbeat time (no heartbeat history), project, branch, host version, whether hooks are active, sub-agent lanes | Your agent hosts' hooks, the CLI, the console, the connectors |
| Coordination and the journal | Which paths, documents, tasks and resources you or your agents claimed, released, handed off or broke, and when; commit SHAs; results, checks and approvals; work item and plan changes; every state change as a hash-chained journal entry that names you by an opaque id | Hooks, git hooks, the CLI, MCP tools, the API |
| Accounting | Active intervals per session (start and end of each active stretch), linked to the project, item, activity or step | Computed from your sessions' events |
| Text you write | Reasons, notes, comments, status blocks, handoff context, item descriptions, plan bodies, lesson text, session log outcomes; mentions of people | You and your agents; your agents' text counts as yours |
| Inbox | Requests, decisions, approvals, mentions and notices addressed to you, and whether you marked them done | baton |
| Imported history | If your organization imports a devkit handoff repository: its items, plans, notes, lessons, session logs and audit records, with the original `user@machine` identity and times | The import, which an admin approves |
| Technical logs | IP address and request line in the reverse proxy's access logs; your member id (never your name, email or token) in service logs and traces | The server and its proxy |
| On your own device | Your device and session tokens and a random installation id in the OS credential store; a session cache of ids and held claims; an outage buffer of event metadata (no tokens, no contents) | The `baton` CLI |

## Why baton records it, and the legal basis

The organization relies on its **legitimate interests** (GDPR article 6(1)(f)) for the purposes below, because
consent is rarely free in a working relationship. It has weighed those interests against your rights in its data
protection impact assessment ([dpia.md](dpia.md)); you may object (see [Your rights](#your-rights)). Legal review:
the basis for each purpose, and whether a contract or legal obligation applies instead, is for counsel to confirm.

| Purpose | Data used | Basis |
| --- | --- | --- |
| Coordinate work so people and agents do not collide: claims, presence, conflicts, queues, handoffs | Identity, devices, agents, sessions, coordination | Legitimate interest in safe collaboration |
| Keep a tamper-evident record of who changed what, with which agent, and what it produced | Journal, results, approvals, attribution | Legitimate interest in accountability and the integrity of work records |
| Secure the service: sign-in, tokens, revocation, abuse detection | Identity, devices, tokens, technical logs | Legitimate interest in security (GDPR article 32 requires it) |
| Manage work: items, plans, notes, lessons, the inbox, the briefing your agents receive | Text you write, inbox, work records | Legitimate interest in organizing the work |
| Show you your own time and estimates, and show teams totals over at least 3 people for planning | Accounting | Legitimate interest; per-person figures are shown only to you |
| Move the existing devkit history onto baton | Imported history | Legitimate interest in keeping the records complete |
| Answer your data protection requests | What the request covers | Legal obligation (article 6(1)(c)) |

**What baton records are not used for:** measuring or ranking a person's performance, controlling working time or
attendance, or disciplinary decisions based on activity patterns. The organization commits to this in its usage
policy. Legal review: how this commitment interacts with legal holds and evidence in disputes.

## Who receives it

| Recipient | What | Why |
| --- | --- | --- |
| Members of your organization | Your name, presence, sessions, claims, handoffs, journal entries and text in the projects they can see; never your per-person time | Coordination |
| Admins and auditors of your organization | The above for every project, plus devices, tokens, data requests and the journal export | Administration, audit, security |
| Your own AI agents and their vendors | See [What reaches Anthropic and OpenAI](#what-reaches-anthropic-and-openai) | You chose to use the agent |
| Other members' AI agents and their vendors | Your display name, your device name, paths you claimed, and your framed text in their briefing and conflict answers | Their agents coordinate with you |
| The organization's service providers (hosting, backup storage, identity provider host) | Everything stored, as processors under a data processing agreement | Running the service |
| No one else | baton sends no data to Firefly Software Solutions and has no analytics or advertising | — |

## What reaches Anthropic and OpenAI

Every agent surface passes what baton tells the agent to the model vendor. Under v1, every member uses an
**individual plan** (Claude Free, Pro, Max or Ultra; ChatGPT Plus or Pro). On those plans the **vendor's consumer
terms** govern what you send, not a contract with the organization: the vendor is a separate controller, and some
consumer plans use conversations to train models unless you turn that off. The organization cannot change these
terms. Legal review: whether the organization may let colleagues' data reach vendors on consumer terms, and on
which basis.

| Data | Claude Code and Codex with baton's hooks | claude.ai, Claude Desktop and ChatGPT connectors | API and SDK agents run by an operator |
| --- | --- | --- | --- |
| Display names, device names, agent labels | Yes, in conflicts and the briefing | Yes | Yes |
| Paths, branch names, project keys | Yes | Yes | Yes |
| Item titles, Now items, others' locks | Yes, in the briefing | Yes | Yes |
| Reasons, status blocks, handoff context, notes digest, lessons | Yes, marked as quoted data | Yes, marked as quoted data | Yes |
| Plan bodies, comments, search results | No, unless the agent calls baton's MCP tools | Yes, where the organization turned the surface on | Yes |
| File contents, diffs, prompts, transcripts | Never from baton | Never from baton | Never from baton |

- The connector surfaces (Claude connectors, the ChatGPT app) and API tokens are **off until an admin turns them on**;
  this deployment turned on: _see the field at the top_.
- The local hooks of Claude Code and Codex are not behind that switch: when you use them in a baton project, the
  briefing above reaches the vendor.
- API and SDK use runs under the operator's commercial API terms, not consumer terms.

## How long baton keeps it

| Data | Kept |
| --- | --- |
| Journal entries (with their attribution) | The organization's retention (default 13 months; 3 months to 10 years); a legal hold stops removal. Imported history counts from its import date |
| Text you write | As long as the record it belongs to; deleted on erasure (its hash stays) |
| Accounting intervals, ended sessions | Same as the journal |
| Your account, devices and agents | While you are a member; after you leave, until erasure replaces them with a pseudonym |
| Ended claims | 30 days (their history stays in the journal) |
| Live events | 2 hours |
| Session notices | 7 days |
| Idempotency records | 24 hours |
| Outage replay records | 30 days |
| Device sign-in requests | 1 day after expiry |
| Reverse proxy access logs with IP addresses | 14 days |
| Service logs and traces (member ids only) | _to fill in: the deployment's observability retention_ |
| Database backups | At most 30 days; an erasure is re-applied after any restore |
| Outage buffer on your device | 7 days, 10,000 events or 20 MB, whichever comes first |

## Your rights

You have the rights of GDPR articles 15 to 22. In baton:

| Right | How |
| --- | --- |
| Access and a copy (article 15), portability (article 20) | Console, **Data requests**, **Download a copy of my data**, or `POST /v1/data-requests` with `{"kind": "export"}`. You get a JSON file within 1 hour that only you can download |
| Rectification (article 16) | Change your display name and time zone in your profile; rename your devices; correct your email at the identity provider. Journal entries are never edited: a correction is a new record |
| Erasure (article 17) | Console, **Data requests**, **Ask to erase my personal data**, or `{"kind": "erasure"}`. An admin approves it, and baton completes it within 30 days. baton replaces your name, email and identity with `former member N`, renames your devices, and deletes the text you wrote; the journal keeps opaque ids and hashes, so it still verifies. A legal hold delays erasure; the admin gives the reason |
| Restriction (article 18), objection (article 21) | Write to the privacy contact above. baton has no self-service for these in v1; an admin acts on them |
| Not to be subject to automated decisions (article 22) | baton makes no decisions about people. It grants and expires claims by fixed rules, which a person can override |
| Complaint | To the privacy contact, or to your data protection authority (in Spain, the Agencia Española de Protección de Datos) |

What erasure does not reach, and what to do about it:

- **Text others wrote about you** stays, attributed to them; ask the privacy contact if it should go.
- **Your vendor accounts** (Claude, ChatGPT) hold what your and your colleagues' agents received; delete those
  conversations in the vendor's settings, and remove the baton connector.
- **The identity provider** keeps your account until the admin deletes it; the erasure runbook includes that step.
- **Backups** keep erased data for at most 30 days, encrypted, and a restore re-applies the erasure.
- **Your devices** keep the installation id until you log out, the session cache until a day after each session
  ends, and the outage buffer for at most 7 days; uninstalling the CLI and deleting its data folder removes them.

## Changes to this notice

The organization publishes each new version with its date and shows it at your next sign-in.
