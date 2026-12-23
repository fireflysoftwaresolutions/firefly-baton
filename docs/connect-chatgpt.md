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

1. Install the `baton` command from a checkout of this repository, so Codex can run it:

   ```bash
   uv tool install ./packages/cli
   ```

   It installs the SDK and protocol packages with it. After you pull a newer checkout, run it again with
   `--reinstall`: a plain repeat rebuilds only the CLI.

2. Sign this device in, and approve the code in the console:

   ```bash
   baton login --url https://<your baton>
   ```

3. Install the Codex hooks for you on this device (`--scope project` writes them to this repository's
   `.codex/hooks.json`, in trusted projects only):

   ```bash
   baton hooks install --codex
   ```

   Codex runs a new or changed hook only after you trust it: open Codex and run `/hooks`.

4. Add baton's MCP server:

   ```bash
   codex mcp add baton --url https://<your baton>/mcp
   ```

5. Open `~/.codex/config.toml` and add the headers helper under the `[mcp_servers.baton]` table that the last
   command wrote, so Codex sends the token of its baton session:

   ```toml
   [mcp_servers.baton]
   url = "https://<your baton>/mcp"
   http_headers_helper = "baton mcp-headers"
   ```

   `codex mcp get baton` lists `http_headers_helper` among the server's settings.

6. Check the whole setup:

   ```bash
   baton doctor
   ```

The hooks check the files Codex changes with `apply_patch` before it writes them. Shell commands that write files
are not checked before they run; when the work is code, `baton hooks install --git` adds git hooks that catch them
at commit.

## What ChatGPT and Codex receive

What baton shows them: people's names, the parts people claim, reasons, handoff notes, plans, and comments, under
your OpenAI account's terms. Never the contents of your documents, files, prompts, or transcripts.

## Disconnect

In the console, open **Devices and connectors**, select the connector or the device, and select **Revoke…**. Its
tokens stop working within 5 seconds; your records in baton are kept.

## See also

[Connect Claude](connect-claude.md) · [Work together](work-together.md) · [Command reference](cli.md) ·
[MCP authorization](../contracts/mcp-auth.md) · [ADR 0023: individual plans only](adr/0023-individual-plans-only.md)
