# Connect ChatGPT

This guide connects baton to your own ChatGPT account and to Codex, so they see the board, claim the parts of the
work you change, and hand work over.

## Choose your path

| You work in | How it connects | Tools it lists | Support in v1 |
| --- | --- | --- | --- |
| ChatGPT (a chat host) | A custom MCP app to `https://<your baton>/mcp` (or `/mcp/all` for every tool), signed in with your organization's account | The 21 tools a person uses in chat, or every tool at `/mcp/all` | Best effort: it works where your plan allows custom MCP servers |
| Codex: the CLI, the IDE extension, the Codex app (agent hosts) | baton's hooks, and baton's MCP server with a session token from the `baton` command | Every tool | Supported on every plan |

OpenAI documents custom MCP servers in ChatGPT for Business, Enterprise, and Edu; some Plus and Pro accounts allow
them too, but OpenAI does not document it ([OpenAI help](https://help.openai.com/en/articles/12584461-developer-mode-and-mcp-apps-in-chatgpt)).
baton needs no business plan. Codex reads its MCP configuration and hooks on your machine, so it works with any
ChatGPT plan that includes Codex.

## Before you begin

- For ChatGPT, your baton has a public HTTPS address, such as `https://baton.example.org`, and the server has
  connector sign-in on ([Operations](operations.md#configure-the-server)). For Codex, any address you can reach works,
  `http://127.0.0.1:8000` included.
- For ChatGPT, an admin has switched on the ChatGPT app surface for the organization:

  ```bash
  baton login --admin
  baton org surface chatgpt-app on --reason "Ana and Ben work from ChatGPT too."
  ```

## Connect ChatGPT

1. In ChatGPT, add a custom MCP app or connector, as [OpenAI's help](https://help.openai.com/en/articles/12584461-developer-mode-and-mcp-apps-in-chatgpt)
   describes for your plan, with the address `https://<your baton>/mcp`. To list every tool, use
   `https://<your baton>/mcp/all` instead.
2. Sign in through OAuth. ChatGPT registers itself with your organization's sign-in service and opens its sign-in
   page, where you sign in with your organization's account.
3. In a chat, ask "What is on the baton board?"

ChatGPT asks you to confirm every tool that changes something. baton also marks the tools that give up or move what
someone holds, such as releasing a claim or handing work over, so hosts confirm them.

## Connect Codex

1. Install the `baton` command, so Codex can run it. On macOS or Linux:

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

3. Install the Codex hooks and baton's MCP server for you on this device:

   ```bash
   baton hooks install --codex
   ```

   It writes the hooks to `~/.codex/hooks.json` and the `[mcp_servers.baton]` table to `~/.codex/config.toml`, at
   the server you logged in to. The table's header helper runs `baton mcp-headers --host codex --url
   https://<your baton>/mcp`, with the full path of the `baton` command. It gives Codex the token of Codex's own
   baton session, which it starts again when the token expires after 12 hours or is revoked, so baton records what
   Codex does as Codex's, never as yours. It gives that token only to the server the table names. Codex runs a new
   or changed hook only after you trust it: open Codex and run `/hooks`.

   To keep the hooks in this repository instead, add `--scope project`: it writes them to `.codex/hooks.json`, in
   trusted projects only, and adds no MCP server, so [add the MCP server by hand](#add-the-mcp-server-by-hand).

4. Check the whole setup:

   ```bash
   baton doctor
   ```

   Its `codex mcp` line says `ok` with your server's `/mcp` address, and `codex mcp get baton` lists
   `http_headers_helper` among the server's settings.

The hooks check the files Codex changes with `apply_patch` before it writes them. Shell commands that write files
are not checked before they run; when the work is code, `baton hooks install --git` adds git hooks that catch them
at commit.

### Add the MCP server by hand

Do this only when you installed the hooks with `--scope project`, which adds no MCP server:

1. Add baton's MCP server:

   ```bash
   codex mcp add baton --url https://<your baton>/mcp
   ```

2. Add the header helper to the table that the last command wrote, and check the setup:

   ```bash
   baton doctor --repair
   ```

   Its `codex mcp` line says `fixed`, then `ok`. The `[mcp_servers.baton]` table in `~/.codex/config.toml` now
   reads as follows, with the full path of the `baton` command:

   ```toml
   [mcp_servers.baton]
   url = "https://<your baton>/mcp"
   http_headers_helper = "baton mcp-headers --host codex --url https://<your baton>/mcp"
   ```

   Codex tells the helper nothing about who runs it or which server it calls, so the two arguments say it: `--host
   codex` makes the helper start Codex's own baton session, and `--url` repeats the table's `url`, so the helper
   gives a token only to that server. If you write the helper yourself, keep both arguments: without them, it
   prints no token.

### If Codex's MCP calls answer 401

A Codex setup written before the header helper took `--host codex` and `--url` lacks them, so the helper prints no
token and baton's MCP server answers 401 to every call. `baton doctor` reports it on its `codex mcp` line: `its
header helper lacks --host codex`, or `its header helper names no server`. Run `baton hooks install --codex` once,
or `baton doctor --repair` when your hooks are in a repository: it rewrites the helper for the server the table
names and adds no hooks.

After `baton logout` of the server the table names, the helper prints no token either. Run `baton login --url
https://<your baton>` again, or `baton hooks install --codex`, which points Codex at your current server.

## What ChatGPT and Codex receive

What baton shows them: people's names, the parts people claim, reasons, handoff notes, plans, and comments, under
your OpenAI account's terms. Never the contents of your documents, files, prompts, or transcripts.

## Disconnect

In the console, open **My agents**, select **Manage** on a row under the connector or the device, and select
**Revoke this device…**. Its tokens stop working within 5 seconds; your records in baton are kept.

## Release check

Before each release, a maintainer connects ChatGPT with their own ChatGPT Plus or Pro account, signs in, makes a
claim that shows on the console board, and opens the MCP App board in the chat
([Release a version](operations/release.md#2-check-each-surface-on-a-real-account)). ChatGPT is best effort: when
the account does not allow a step, the result says what it allowed, such as the read tools only, and the release
goes on. The table holds the last check; Codex's is on
[the Codex plugin's page](../integrations/codex-plugin/README.md#release-check).

| Surface | Release | Plan | Date | Result |
| --- | --- | --- | --- | --- |
| ChatGPT on the web | None yet | – | – | Not checked yet |
| ChatGPT desktop app | None yet | – | – | Not checked yet |

## See also

[Connect Claude](connect-claude.md) · [Work together](work-together.md) · [Command reference](cli.md) ·
[MCP authorization](../contracts/mcp-auth.md) · [ADR 0023: individual plans only](adr/0023-individual-plans-only.md)
