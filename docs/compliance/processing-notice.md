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
| Identity providers and where each runs: the deployment's identity provider, the organization's own provider (Microsoft Entra ID, Google Workspace, or another OpenID Connect provider), and Keycloak only where OAuth chat connectors are on | _to fill in_ |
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
| Identity | Display name, email, organization role, team memberships, time zone, account state and dates. For each sign-in identity: the provider, the issuer (for Entra ID it names the tenant), the stable subject (for Entra ID the `oid`, plus the per-application `sub`), how and when it was linked, and your last accepted sign-in. Your email as your provider verified it, updated at each sign-in; teams set from your provider's groups. Your capacity and capabilities; your away dates and their note; for each cloud runner environment, the subject its workload tokens carry for you. The invitations to your email, with who sent them; whether you are a break-glass admin; your grants on projects, with who granted them and the reason they gave | The identity provider at sign-in; the admin who invites you; you (name and time zone) |
| Devices | Device name you choose, platform and OS version, a hash of a random installation id, connector host (such as claude.ai), cloud runner platform, state; the chat connectors whose earlier sign-ins you revoked | `baton login` and the device approval page; the connector sign-in |
| Device sign-in requests | Requested device name, platform, country of the requesting IP address (two letters, not the address) | The device login flow |
| Person confirmations | When a device asks for a change only you may make: the device, the change it asks for (operation, path, and digests of its query and body), baton's summary of it, which names the people the change concerns, and when you approved, declined or used it | A write from the `baton` CLI that needs you; your answer in the console |
| Agents | The agent host kind (`claude-code`, `codex`, `mcp:claude-ai`, `mcp:chatgpt`, SDKs) and an optional label | Created on your first session with that host |
| Tokens and console sessions | Only SHA-256 hashes of tokens and cookies, with creation, last-use and expiry times; the delegations you give a service account, with their scopes, projects, and expiry | Issued by baton |
| Sessions and presence | Session start and end, state (active, idle, stale, ended), last activity and last heartbeat time (no heartbeat history), project, branch, host version, whether hooks are active, sub-agent lanes | Your agent hosts' hooks, the CLI, the console, the connectors |
| Coordination and the journal | Which paths, documents, tasks and resources you or your agents claimed, released, handed off or broke, and when; commit SHAs; results, checks and approvals; work item and plan changes; every state change as a hash-chained journal entry that names you by an opaque id, including the entries others made about you, with the reasons they wrote | Hooks, git hooks, the CLI, MCP tools, the API |
| Accounting | Active intervals per session (start and end of each active stretch), linked to the project, item, activity or step | Computed from your sessions' events |
| Text you write | Reasons, notes, comments, status blocks, handoff context, item descriptions, plan bodies, lesson text, session log outcomes; mentions of people, and the text that mentions you unless baton would no longer show it to you: work of a project or initiative you may not read, or a handoff you are not a party to | You and your agents; your agents' text counts as yours |
| Inbox | Requests, decisions, approvals, mentions and notices addressed to you, and whether you marked them done, with the reason a person gave for a reassignment, a break or a handoff | baton; for a reason, the person who gave it |
| Imported history | If your organization imports a devkit handoff repository: its items, plans, notes, lessons, session logs and audit records, with the original `user@machine` identity and times | The import of a devkit handoff repository, which an admin approves |
| Sign-in records | Login attempts with the email you typed and the console page you were opening, without its query (10 minutes); refused sign-ins in the journal with a fixed reason and your member id when baton knows it, never an email, a token, or the provider's text; break-glass sign-ins, journaled, with every admin notified; links that move your sign-in (7 days to use, with the admin's reason); provider tests, an admin's own claims, deleted after 24 hours | The console's sign-in, your organization's provider, its admins |
| Data protection requests | Your export and erasure requests: who asked for them and who approved them, their state, due date and failed tries, when your copy was ready, its download window and when you downloaded it, and an admin's reason for a refusal; your copy itself until you download it | You, or an admin who asks for you; the admin who approves or refuses an erasure |
| Work that names you | The work that names you as its object: items and run steps you are responsible for, accountable for, consulted or informed on, items you watch, handoffs and requests you receive, decisions addressed to you, plans you own or are the default accountable of, progress runs you own or ended, workstreams you own, and lessons you confirmed. Your copy holds a reference to each, with your role and since when, never its content | Whoever names you on the work: people, their agents, and plan settings |
| Technical logs | IP address and request line in the reverse proxy's access logs, with the email you typed to sign in redacted from it; your member id (never your name, email or token) in service logs and traces | The server and its proxy |
| On your own device | Your device and session tokens and a random installation id in the OS credential store; a session cache of ids and held claims; an outage buffer of event metadata (no tokens, no contents) | The `baton` CLI |

## Why baton records it, and the legal basis

The organization relies on its **legitimate interests** (GDPR article 6(1)(f)) for the purposes below, because
consent is rarely free in a working relationship. It has weighed those interests against your rights in its data
protection impact assessment ([dpia.md](dpia.md)); you may object (see [Your rights](#your-rights)). Legal review:
the basis for each purpose, and whether a contract or legal obligation applies instead, is for counsel to confirm.

| Purpose | Data used | Basis |
| --- | --- | --- |
| Coordinate work so people and agents do not collide: claims, presence, conflicts, queues, handoffs | Identity, devices, agents, sessions, coordination | Legitimate interest in safe collaboration (GDPR article 6(1)(f)) |
| Keep a tamper-evident record of who changed what, with which agent, and what it produced | Journal, results, approvals, attribution | Legitimate interest in accountability and the integrity of work records (article 6(1)(f)) |
| Secure the service: sign-in, tokens, revocation, abuse detection | Identity, devices, tokens, person confirmations, technical logs | Legitimate interest in security (article 6(1)(f)); GDPR article 32 requires it |
| Sign in through the organization's own provider, keep teams in step with its groups, and stop access for people who left | Identity, sign-in records | Legitimate interest in security (article 6(1)(f)); GDPR article 32 requires it. Legal review: to confirm |
| Manage work: items, plans, notes, lessons, the inbox, the briefing your agents receive | Text you write, inbox, work records | Legitimate interest in organizing the work (article 6(1)(f)) |
| Show you your own time and estimates, and show teams totals over at least 3 people for planning | Accounting | Legitimate interest in planning the work (article 6(1)(f)); per-person figures are shown only to you |
| Move the existing devkit history onto baton | Imported history | Legitimate interest in keeping the records complete (article 6(1)(f)) |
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
| A colleague's AI agent and its vendor, when that agent calls a surface your organization switched off (admins only) | The organization's name and, if your organization names admins and you are one of the first 3 active admins by display name, your display name | Your colleague learns whom to ask to switch the surface on |
| The organization's service providers (hosting, backup storage, identity provider host) | Everything stored, as processors under a data processing agreement | Running the service |
| The organization's identity provider, as its processor | The sign-in request and the email you typed as a hint | Signing you in |
| Keycloak, only where chat connectors are on | Your member id, never your email or name | Signing your chat connectors in |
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
- A switched-off surface still answers. When a member's connector or API agent calls a surface your organization
  switched off, baton refuses the call and names whom to ask, as your organization's setting says: nobody, a contact
  text the admins set, or up to 3 of its active admins by display name, never an email. The vendor of that agent
  receives that text, even though the surface is off. Admins choose it in the console under **Organization**,
  **Agents and devices**, **Surfaces**, **Whom to ask**; nobody is the default.
- The local hooks of Claude Code and Codex are not behind that switch: when you use them in a baton project, the
  briefing above reaches the vendor.
- API and SDK use runs under the operator's commercial API terms, not consumer terms.

## How long baton keeps it

| Data | Kept |
| --- | --- |
| Journal entries (with their attribution) | The organization's retention (default 13 months; 3 months to 10 years); a legal hold stops removal. Imported history counts from its import date |
| Text you write | As long as the record it belongs to; deleted on erasure (its hash stays) |
| Accounting intervals, ended sessions | Same as the journal. Once removal of a month has begun, time reports no longer show that month, even if the retention is lengthened or a legal hold is set later |
| Inbox items | Same as the journal, counted from when the item was created, open or done. A notice that still waits for someone (lessons to confirm, a placeholder to merge) stays until it closes |
| Your account, devices and agents, and your tokens (their hashes and times) | While you are a member; after you leave, until erasure replaces them with a pseudonym |
| Console sessions | 30 days after they expire |
| Ended claims | 30 days (their history stays in the journal) |
| Live events | 2 hours |
| Session notices | 7 days |
| Idempotency records | 24 hours |
| Outage replay records | 30 days |
| Device sign-in requests | 1 day after the request expires |
| Person confirmations, with their summary | 1 day after the confirmation expires (it expires 5 minutes after it was asked); the journal's record that it was asked, approved, declined or used follows the journal |
| Sign-in records | Login attempts: 10 minutes. Links that move your sign-in: usable for 7 days, then kept as the journal; a legal hold stops removal; their reason goes at your erasure. Provider tests: 24 hours. Refused and break-glass sign-ins: as the journal |
| Data protection requests | Finished requests: as the journal, counted from when they ended (a refused or failed one from when it was asked for); a legal hold stops removal. Your copy: until you download it, at most 24 hours after it is ready. Legal review: to confirm |
| Work that names you | As long as the record that names you |
| Reverse proxy access logs with IP addresses | 14 days |
| Service logs and traces (member ids only) | _to fill in: the deployment's observability retention_ |
| Database backups | At most 30 days; an erasure is re-applied after any restore |
| On your own device | Installation id and tokens: until you log out. Session cache: until a day after each session ends. Outage buffer: 7 days, 10,000 events or 20 MB, whichever comes first |

## Your rights

You have the rights of GDPR articles 15 to 22. In baton:

| Right | How |
| --- | --- |
| Access and a copy (article 15), portability (article 20) | Console, person menu, **Your data**, **Download a copy of my data**, or `POST /v1/data-requests` with `{"kind": "export"}`. You get a JSON file within 1 hour that only you can download |
| Rectification (article 16) | Change your display name and time zone in your profile; rename your devices; correct your email at the identity provider. Journal entries are never edited: a correction is a new record |
| Erasure (article 17) | Console, **Your data**, **Ask to erase my personal data…**, or `{"kind": "erasure"}`. An admin approves it, and baton completes it within 30 days. baton replaces your name, email and identity with `former member N`, removes your sign-in identities (issuer and subjects) and the subjects your organization's cloud runners carry for you, deletes your connectors' sign-in watermarks and every invitation to your email, renames your devices, and deletes the text you wrote. It also deletes the reasons others wrote on records about you: on each link that moved your sign-in, on your data protection requests and the notices about them, and on your project access; on the journal entries about you, such as removing you from a team, changing your role, unlinking one of your sign-in identities, and the reason an admin or auditor gave for reading your history; and on notices that only you received. It also rewrites, in every member's inbox, the notices baton worded with one of your names, as it was then or shortened to fit, or with one of your devices' names: they read `former member N` and the device's new name. A notice keeps its words, not whom it named, so a notice about another member whose name is the same as one of yours, or is shortened to the same words, is rewritten too. The journal keeps opaque ids and hashes, so it still verifies. A legal hold delays erasure; the admin gives the reason |
| Restriction (article 18), objection (article 21) | Write to the privacy contact above. baton has no self-service for these in v1; an admin acts on them |
| Not to be subject to automated decisions (article 22) | baton grants and expires claims by fixed rules, which a person can override. Where your organization signs in through its own provider: if you have not signed in through it within the organization's window (1 to 30 days, 7 by default), your tokens stop working until you sign in again, with a notice 2 days before; and teams mapped from your provider's groups follow those groups, while memberships an admin set by hand never change. Legal review: to confirm how this rule is worded |
| Complaint | To the privacy contact, or to your data protection authority (in Spain, the Agencia Española de Protección de Datos) |

What erasure does not reach, and what to do about it:

- **Text others wrote about you** on shared work (an item, a comment, a handoff, a reason on a notice others received
  too) stays, attributed to them; ask the privacy contact if it should go. The reasons on records about you, which the
  erasure row lists, go.
- **Your vendor accounts** (Claude, ChatGPT) hold what your and your colleagues' agents received; delete those
  conversations in the vendor's settings, and remove the baton connector.
- **Your account at your organization's provider** is managed by your organization, outside baton. Where chat
  connectors are on, the erasure runbook deletes the Keycloak user that carries your member id.
- **Backups** keep erased data for at most 30 days, encrypted, and a restore re-applies the erasure.
- **Your devices** keep the installation id until you log out, the session cache until a day after each session
  ends, and the outage buffer for at most 7 days; uninstalling the CLI and deleting its data folder removes them.

## Changes to this notice

The organization publishes each new version with its date and shows it at your next sign-in.
