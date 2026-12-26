<picture>
  <source media="(prefers-color-scheme: dark)" srcset="brand/repository-banner-dark.svg">
  <img src="brand/repository-banner.svg" alt="firefly baton: Claim the work. Pass it on. Trace every change. The live ledger for people and their AI agents." width="100%">
</picture>

# firefly baton

firefly baton coordinates teams of people and their AI agents on any shared work: market research, a report, a
pricing sheet, a dataset, a deck, or code. It is for teams whose people work on the same documents and files,
each with their own Claude, ChatGPT, Claude Code, or Codex. A plan says who does what, a claim says who
changes which part right now, a handoff passes the work on with its context, and a hash-chained journal records
every change, so nobody overwrites anybody and anyone can trace a result back to the people and agents behind it.

[Why](#why) · [Install](#install) · [Quick start](#quick-start) · [How it works](#how-it-works) ·
[What's inside](#whats-inside) · [Documentation](#documentation) · [Credits and license](#credits-and-license)

## Why

When people and agents share work, they step on each other. Ana's Claude rewrites the section of the EU fee report
that Lea's Cowork is drafting; Ben's Codex reloads the dataset while an analysis reads it; nobody can say who owns
the fee model this week, or what changed while someone was away.

| Problem | What baton does |
| --- | --- |
| Two people or agents change the same section, sheet, dataset, or file | Claim the part before you change it; the next one learns who holds it, since when, and why, and waits, asks for it, or picks other work |
| Nobody knows who does what | A plan names the responsible and the accountable person of each item; people ask to take work and leads distribute it by capability and load |
| Work stops when someone leaves for the day | A handoff carries the claims, the items, and five context notes to a teammate, who accepts it with new claims |
| Nobody can say how a result came about | Every change is a journal entry attributed to a person, their agent, the device, and the session, linked in a trace you can walk both ways |
| Agents need the same rules as people | Claude and ChatGPT connect through MCP, Claude Code and Codex through hooks; an agent never has more rights than its person, and a change to another person's work needs that person |

## Install

baton runs as one server on PostgreSQL 17. People sign in through your organization's identity provider, and Claude
and ChatGPT connectors through a Keycloak realm; on your machine, Keycloak stands in for both. You need git,
[uv](https://docs.astral.sh/uv/), and Docker with Compose. These four commands start PostgreSQL and Keycloak on your
machine:

```bash
git clone https://github.com/fireflysoftwaresolutions/firefly-baton.git && cd firefly-baton
uv sync
uv run python tools/compose_secrets.py
docker compose -f deploy/compose/compose.yaml up --detach --wait
```

Then follow [Getting started](docs/getting-started.md): it prepares the database, starts the server at
`http://127.0.0.1:8000`, and fills it with a demo team so you can try everything below.

To put the `baton` command and its agent hooks on a teammate's computer, paste one command. It installs the newest
release from baton's GitHub release and checks every file by its hash; baton is on no package index. On macOS or
Linux:

```bash
curl --proto '=https' --tlsv1.2 -fsSL https://github.com/fireflysoftwaresolutions/firefly-baton/releases/latest/download/install.sh | sh
```

On Windows 11, in PowerShell:

```powershell
irm https://github.com/fireflysoftwaresolutions/firefly-baton/releases/latest/download/install.ps1 | iex
```

The same command upgrades it; [Install the clients](docs/how-to/install-the-clients.md) has the rest.

## Quick start

The steps use the demo organization Acme from [Getting started](docs/getting-started.md), where Ana Ruiz does
research and her team lead Lea Park writes the EU fee report with Claude Cowork.

1. **Sign in.** Open your baton address, select **Sign in**, and sign in with your organization's account (Ana's in
   the demo).
2. **Connect Claude or ChatGPT.** In Claude, open **Customize**, then **Connectors**, then **Add custom connector**,
   name it baton and paste `https://<your baton>/mcp`. Chat apps reach baton only at a public HTTPS address; on your
   own machine, connect Claude Code instead. [Connect Claude](docs/connect-claude.md) and
   [Connect ChatGPT](docs/connect-chatgpt.md) have every path.
3. **See the board.** Open **Board** in the console, or ask Claude "What is on the baton board in EU fee launch?"
   From a terminal, once `uv run baton login` has signed your device in:

   ```bash
   uv run baton board --project acme/eu-fee-launch --by person
   ```

4. **Claim a part of a document.** Ask Claude "Claim section 4 Recommendation of EU fee report.docx for drafting."
   baton grants the claim; anyone else who asks for that section learns that Ana holds it and why.
5. **Hand it over.** Ask Claude "Hand 4 Recommendation to Lea Park. Current state: an outline and two sources. Next:
   write the final paragraph and cite the ECB survey." Lea sees the handoff in her inbox and accepts it; the claim
   moves to her with a new token.

[Work together](docs/work-together.md) goes further: plans, take requests, distributing work, and handoffs.

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/diagrams/how-baton-works-dark.svg">
  <img src="docs/images/diagrams/how-baton-works-light.svg" alt="People in the console and their agents in Claude, ChatGPT, Claude Code and Codex reach one baton server. The server decides who does what and who may change each part of the work, passes work on in handoffs, and writes every change with its journal entry to PostgreSQL in one transaction; the organization's identity provider signs people in." width="100%">
</picture>

People use the console. Chat agents in Claude and ChatGPT call baton's tools over MCP. Claude Code and Codex run
baton's hooks, which start a session, brief the agent, and check each edit against live claims before it happens;
git hooks check commits too. Every answer comes from one server, which decides each claim inside one PostgreSQL
transaction on the database clock and appends the change to the journal in the same transaction. If baton is
unreachable, agents keep working and their events replay later.

## What's inside

| Path | What it holds |
| --- | --- |
| [`packages/server`](packages/server/README.md) | The baton server, with REST under `/v1`, MCP under `/mcp`, the live stream, the console's sign-in, the scheduler, and the database migrations |
| `packages/cli` | The `baton` command, the Claude Code, Codex, and git hook adapters, the heartbeat, and the outage buffer |
| `packages/sdk` | The typed Python client of every API operation |
| `packages/protocol` | Paths, claim patterns, ids, and the canonical hook event, which the server and the clients share |
| [`packages/devkit-import`](packages/devkit-import/README.md) | The importer behind `baton import devkit` |
| `console/` | The Angular console and its component library |
| [`contracts/`](contracts/README.md) | The REST, MCP, hooks, and events contracts, and the built-in item types and playbooks |
| [`deploy/`](deploy/compose/README.md) | The local Compose stack, the server image, the PostgreSQL installation, and the Keycloak realm |
| `e2e/` | End-to-end tests against a real server, and the demo world seed |
| [`docs/`](docs/README.md) | Guides, the architecture, the decisions (ADRs), security, and compliance |
| [`brand/`](brand/README.md) | The baton mark, banners, icons, and design tokens |

## Documentation

| Guide | For when you want to |
| --- | --- |
| [Getting started](docs/getting-started.md) | Run baton on your machine with a demo team, and sign in |
| [Your first project](docs/tutorials/first-research-brief.md) | Write a research brief with a Claude agent and a ChatGPT agent, from plan to history |
| [Connect Claude](docs/connect-claude.md) | Use baton from claude.ai, Claude Desktop, Cowork, and Claude Code |
| [Connect ChatGPT](docs/connect-chatgpt.md) | Use baton from ChatGPT and Codex |
| [Install the clients](docs/how-to/install-the-clients.md) | Put the `baton` command and its hooks on macOS, Windows, or Linux, and upgrade or remove it |
| [Work together](docs/work-together.md) | Plan who does what, take and distribute work, claim parts, hand work over |
| [Console](docs/console.md) | Find the console module and the page for a task |
| [Command reference](docs/cli.md) | Look up a `baton` command, its options, and its exit codes |
| [Import from devkit](docs/import-from-devkit.md) | Bring a devkit handoff repository into baton |
| [Operations](docs/operations.md) | Deploy, configure, back up, upgrade, and monitor a deployment |
| [Concepts](docs/README.md#concepts) | Understand claims, handoffs, plans, the journal, and time travel |
| [All documentation](docs/README.md) | Find every tutorial, guide, reference, and explanation |

## Credits and license

firefly baton is built by the Firefly Software Foundation on [pyfly](https://github.com/fireflyframework/fireflyframework-pyfly),
PostgreSQL, Keycloak, and Angular. The code is licensed under the [Apache License 2.0](LICENSE). The Manrope font is
under the SIL Open Font License 1.1, and the Firefly names and marks remain trademarks; see the
[brand notice](brand/NOTICE.md).
