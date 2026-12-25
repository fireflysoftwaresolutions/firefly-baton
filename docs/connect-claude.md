# Connect Claude

This guide connects baton to your own Claude account, so Claude sees the board, claims the parts of the work you
change, and hands work over, in claude.ai, Claude Desktop, Cowork, the mobile apps, and Claude Code.

## Choose your path

Claude reaches baton in one of two ways, and the way decides which baton tools it lists:

| You work in | How it connects | Tools Claude lists |
| --- | --- | --- |
| claude.ai, Claude Desktop, Cowork, the mobile apps (chat hosts) | A custom connector to `https://<your baton>/mcp`, signed in with your organization's account | The 22 tools a person uses in chat: status and who, the boards, the inbox and its answers, claims, handoffs, take requests, a new plan, findings, search, and the standup |
| The same, when you also plan, add work, and run playbooks from chat | A custom connector to `https://<your baton>/mcp/all` | Every tool |
| Claude Code (an agent host) | baton's hooks, and baton's MCP server with a session token from the `baton` command | Every tool |

Every tool works for every host; the address only shortens the list Claude reads on each turn. Rights are always
yours. Claude never has more than you do, and a change to another person's work needs that person.

baton runs on individual Claude plans. Free, Pro, Max, and Ultra all allow custom connectors, and Free allows one.
Each person adds the connector to their own account; nothing needs a Team or Enterprise plan.

Claude in Chrome needs no setup of its own: it controls the browser for a claude.ai or Claude Code session, and that
session's connection to baton carries its work.

## Before you begin

- Your baton has a public HTTPS address, such as `https://baton.example.org`. Claude's servers open the connector,
  so an address on your own machine, such as `http://127.0.0.1:8000`, works for Claude Code only.
- An admin has switched on Claude connectors for the organization. The console's **My agents** page says so when
  they are off. An admin switches them on with an admin token:

  ```bash
  baton login --admin
  baton org surface claude-connectors on --reason "The team works from Claude."
  ```

- For signing in through Claude, the server has connector sign-in on; see [Operations](operations.md#configure-the-server).

## Connect claude.ai, Claude Desktop, or Cowork

1. In Claude, open **Customize**, then **Connectors**, then **Add custom connector**.
2. Name it baton and paste `https://<your baton>/mcp`. To list every tool, paste `https://<your baton>/mcp/all`
   instead.
3. Select **Connect** and sign in with your organization's account. The consent page names Claude: continue only if
   you started this from your own account.
4. In a chat, ask "What is on the baton board?"

The connector works in claude.ai, the desktop app, Cowork, and the mobile apps alike. baton sends you an inbox notice
when a new connector makes its first call, with a link to revoke it. In the console, **My agents**, then **Connect in
your chats**, shows the same steps with your organization's address.

### If signing in through Claude fails

Connect with a connector token instead. It lasts 30 days, and baton sends you an inbox notice 7 days before it ends.

1. In the console, open **My agents** and select **Connect in your chats**. Under **If signing in through Claude
   fails**, select **Use a token instead**.
2. Name the token, choose what Claude may do for you, and select **Make the token**.
3. Select **Copy**: baton shows the token once, and your clipboard now holds `Bearer` and the token. Then select
   **I copied it**.
4. In Claude, add a custom connector named baton with `https://<your baton>/mcp`, add a request header named
   `Authorization` with what you copied as its value, and save.

A connector token never carries admin rights, and works only while Claude connectors are on for the organization.

## Connect Claude Code

Claude Code gets baton in two parts: hooks that start a baton session, brief Claude, and check each edit against live
claims before it happens; and the MCP server, for everything else Claude does in baton.

1. Install the `baton` command, so Claude Code can run it. On macOS or Linux:

   ```bash
   curl --proto '=https' --tlsv1.2 -fsSL https://github.com/fireflysoftwaresolutions/firefly-baton/releases/latest/download/install.sh | sh
   ```

   On Windows 11, in PowerShell:

   ```powershell
   irm https://github.com/fireflysoftwaresolutions/firefly-baton/releases/latest/download/install.ps1 | iex
   ```

   The same command upgrades it later; [Install the clients](how-to/install-the-clients.md) has the details.

2. Sign this device in, and approve the code in the console:

   ```bash
   baton login --url https://<your baton>
   ```

3. Install the Claude Code hooks for you on this device (`--scope project` writes them to this repository's
   `.claude/settings.json` instead):

   ```bash
   baton hooks install --claude-code
   ```

4. Add baton's MCP server. `baton mcp-headers` gives Claude Code the token of the baton session that the hooks
   started. When they started none, it starts Claude Code's own baton session, and a new one when that session's
   token expires after 12 hours or is revoked. It never gives your own session, so baton records what Claude does as
   Claude's, and it gives a token only for the server you logged in to:

   ```bash
   claude mcp add-json --scope user baton '{"type": "http", "url": "https://<your baton>/mcp", "headersHelper": "baton mcp-headers"}'
   claude mcp list
   ```

   `claude mcp list` shows `baton: https://<your baton>/mcp (HTTP) - ✔ Connected`.

5. Check the whole setup:

   ```bash
   baton doctor
   ```

When the work is code, install the git hooks too, which check commits and pushes against live claims:
`baton hooks install --git`.

The hooks check edits made with Claude Code's edit tools. Shell commands that write files are not checked before
they run; the git hooks catch them at commit. If baton is unreachable, Claude keeps working uncoordinated and the
hooks replay what happened once baton is back.

## What Claude receives

What baton shows it: people's names, the parts people claim, reasons, handoff notes, plans, and comments, under your
Claude account's terms. Never the contents of your documents, files, prompts, or transcripts.

## Disconnect

In the console, open **My agents**, select **Manage** on a row under the connector or the device, and select
**Revoke this device…**. Its tokens stop working on every replica within 5 seconds; your records in baton are kept.
An admin revokes anyone's device or connector in the organization's **Agents and devices** page.

## Release check

Before each release, a maintainer connects these surfaces with their own account on an individual Claude plan, signs
in, makes a claim that shows on the console board, and opens the MCP App board in the chat
([Release a version](operations/release.md#2-check-each-surface-on-a-real-account)). The table holds the last check;
Claude Code's is on [the Claude Code plugin's page](../integrations/claude-code-plugin/README.md#release-check).

| Surface | Release | Plan | Date | Result |
| --- | --- | --- | --- | --- |
| claude.ai on the web | None yet | – | – | Not checked yet |
| Claude Desktop chat | None yet | – | – | Not checked yet |
| Cowork | None yet | – | – | Not checked yet |

## See also

[Connect ChatGPT](connect-chatgpt.md) · [Work together](work-together.md) · [Command reference](cli.md) ·
[MCP contract](../contracts/mcp.md) · [MCP authorization](../contracts/mcp-auth.md)
