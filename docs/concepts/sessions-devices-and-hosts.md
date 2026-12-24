# Sessions, devices, and hosts

This page explains how baton knows who works where: hosts are the apps people and agents work in, devices are what
baton trusts to act for a person, and sessions are one stretch of work in one project.

## Hosts: where the work happens

A host is the app a person or an agent works in. baton reaches each one the way it can:

| Host | How it connects | What baton does there |
| --- | --- | --- |
| claude.ai, Claude Desktop, Cowork, the Claude mobile apps | A connector to baton's MCP endpoint, signed in with the organization's account or a connector token | The agent calls baton's tools: status, boards, claims, handoffs, findings, search |
| ChatGPT | An app to the same MCP endpoint | The same tools |
| Claude Code, Codex | baton's hooks and the `baton` command on the computer, plus the MCP endpoint | The hooks start a session, brief the agent, and check each edit against live claims before it happens |
| git | Git hooks installed by `baton hooks install --git` | Commits and pushes are checked against live claims |
| A browser | The console | People see the whole picture and do what only a person should do |
| A program | The Python SDK and the REST API | Anything the API offers, with a token of its own |

Chat hosts list the 21 tools people use in chat; agent hosts list every tool. A chat connector to `/mcp/all` lists
every tool too. See [MCP tools](../reference/mcp-tools.md).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../images/diagrams/hosts-connect-dark.svg">
  <img src="../images/diagrams/hosts-connect-light.svg" alt="Chat apps reach baton's MCP endpoint from their vendors' servers with an OAuth grant or a connector token; Claude Code and Codex run baton's hooks and the baton command on the person's computer, which call the REST API with a device token; people use the console with a cookie session. Every path ends at the same server, which acts with no more rights than the person." width="100%">
</picture>

## Devices: what acts for a person

A device is something a person approved to act for them, and each one has its own tokens:

| Device | How it is approved | Its token |
| --- | --- | --- |
| A computer | `baton login` prints a code; the person compares it on the console's **Sign in a device** page and approves it | A device token, kept in the computer's credential store |
| A chat connector | The person signs in through Claude or ChatGPT with the organization's account, or makes a connector token on **My agents** | An OAuth grant, or a connector token that lasts 30 days |
| A program | An admin makes a service account; a person delegates to it | A service or delegated token |

A person can see and revoke each of their devices on **My agents**, and admins every device on **Agents and
devices**. A revoked device stops working on every server within 5 seconds. An admin's rights never travel on a
device token: an admin acts from a console session signed in within 15 minutes, or with a one-hour admin token from
`baton login --admin`.

## Sessions: one stretch of work in one project

A session is one host session's work in one project: a Claude chat, a Claude Code window, a `baton` command run by
hand. It records its place (the project and, where it applies, the document, the dataset, or the repository and
branch), its host, its device, and the claims it holds. The sessions of Claude Code, Codex, and programs on the SDK
can edit files; the API and its answers call them coding sessions.

| State | What it means |
| --- | --- |
| Active | The session acted recently |
| Idle | The session is alive but has not acted for a while |
| Stale | No sign of life: 90 seconds without a heartbeat for a Claude Code, Codex, or SDK session, 10 minutes without a call for a chat |
| Ended | The host ended it, the person or an admin ended it, or its device was revoked |

A session's start brings a **briefing** of at most 2,000 characters: the handoffs waiting for the person, their
items, items locked by others, who else works there, and the lessons the project's agents follow. Inside one Claude
Code or Codex session, parallel subagents work in **lanes**, whose claims never conflict with each other.

An agent can read the briefing again later (`baton_briefing`, or `GET /v1/sessions/{id}/briefing`). That read
shows the work as it is now: a past moment does not apply to it, and a request with `as_of` answers `422`. It leaves
out the lessons the session was shown in the last hour, and only the session's start counts as recalling the lessons
it shows; a later read records nothing. Its JSON lists at most 3 of the other live sessions and counts the rest.

### Which sessions a caller acts in

Each credential acts only in the sessions that belong to it, so an agent cannot reach into its person's work on
another device:

| Credential | The sessions it acts in |
| --- | --- |
| A session token | Its own session |
| A device token, a connector's included | The sessions of its device: a connector's sessions run on its connector |
| A delegated token, held by a program that acts for a person | The sessions its own service account started |

Any other session, including one of the same person on another device, answers as an unknown one does
(`not-found`, "No such session."), and nothing changes. A person signed in to the console keeps their whole reach:
they end any of their own sessions, carry a run into one, or accept a handoff into one. An agent with a delegated
token does none of these for a session it does not act in, whatever its person's role.

An admin's forced stop of another member's session is the person's alone: an admin signed in to the console, or
holding the one-hour admin token. The admin's agents cannot do it; to them, the other member's session does not
exist.

## See also

[People and their agents](people-and-agents.md) · [Claims](claims.md) · [Connect Claude](../connect-claude.md) ·
[Connect ChatGPT](../connect-chatgpt.md) ·
[ADR 0017: sessions, lanes, and host sessions](../adr/0017-sessions-lanes-and-host-sessions.md)
