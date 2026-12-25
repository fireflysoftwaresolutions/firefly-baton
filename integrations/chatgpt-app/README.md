# The baton app for ChatGPT

This folder holds baton's ChatGPT app definition: the name, descriptions, and icons ChatGPT shows, the MCP address
and how it signs in, and the tools a person sees in chat. It also holds `app.py`, which checks the definition
against the contracts and builds the plugin package for one deployment.

| File | What it holds |
| --- | --- |
| `app.json` | The listing (name, descriptions, three example prompts, brand color), the icons from `brand/exports/`, the MCP paths `/mcp` and `/mcp/all`, OAuth with dynamic client registration and baton's scopes, and the 21 tools of the chat core set |
| `app.py` | `check` compares `app.json` with the contracts and the server; `package` builds `firefly-baton.zip` for one deployment |

## Add baton to your ChatGPT

1. Open [ChatGPT Plugins](https://chatgpt.com/plugins), select **+**, and then select **Add custom MCP server**.
2. Enter `firefly baton` as the name and `Claim work. Pass it on.` as the description.
3. Under **Connection**, choose the public endpoint and enter `https://<your baton>/mcp`. To list every tool, enter
   `https://<your baton>/mcp/all` instead.
4. For authentication, choose OAuth. ChatGPT reads baton's sign-in details from
   `https://<your baton>/.well-known/oauth-protected-resource/mcp`, registers itself with your organization's
   sign-in service, and opens its sign-in page.
5. Review the risk warning, select **I understand and want to continue**, and then select **Create as a plugin**.
6. Review the tools ChatGPT found. At `/mcp` they are the 21 tools in `app.json`, from `baton_session` to
   `baton_work_board`.
7. Sign in with your organization's account, and ask "What is on the baton board?"

ChatGPT asks you to confirm every tool that changes something. baton also marks the tools that give up or move what
someone holds, such as releasing a claim, handing work over, or approving a step, as destructive.

### Which plans can add it

OpenAI documents custom MCP servers for ChatGPT Business and Enterprise/Edu, on the web. Some Plus and Pro accounts
allow them too, but OpenAI does not document it, so baton supports ChatGPT on those plans on a best-effort basis
([ADR 0023](../../docs/adr/0023-individual-plans-only.md)). Deep research uses only the read tools `search` and
`fetch`.

## How it signs in

- OAuth only. ChatGPT registers a client with the organization's Keycloak realm through dynamic client
  registration, which accepts redirect addresses on `chatgpt.com` and `chat.openai.com` only
  ([MCP authorization](../../contracts/mcp-auth.md#client-registration-per-host-oq-30)).
- ChatGPT has no fixed-header option for this kind of app, so the connector token of the console is for Claude only.
- The scopes are `baton.read`, `baton.claims`, `baton.work`, `baton.ledger`, `baton.handoffs`, `baton.inbox`, and
  `offline_access`. You consent once; what ChatGPT may do is still bounded by your own roles in baton.
- The surface must be on for the organization: an administrator runs
  `baton org surface chatgpt-app on --reason "…"`. While it is off, every tool answers `surface-disabled`.

## Check the definition

```bash
uv run python integrations/chatgpt-app/app.py check
```

The check exits 1 and names each problem when:

- `app.json` leaves out a tool of the chat core set, lists one outside it, or lists them out of the order of
  `contracts/mcp-tools.json`; the core set is the one in the Tool profiles section of `contracts/mcp.md`, and the
  server's `CHAT_CORE` must hold the same tools;
- a listed tool has no title, `readOnlyHint`, or `destructiveHint`, which ChatGPT reads to decide what to confirm;
- the listing breaks ChatGPT's limits: 30 characters for the display name and the short description, 4,000 for the
  long description, three example prompts of at most 128 characters, a `#rrggbb` brand color, and square icons
  from `brand/exports/`.

`packages/sdk/tests/test_integrations_chatgpt_app.py` runs the same checks in the test suite.

## Build the plugin package

A workspace administrator, or someone who submits the app, builds the package for their deployment:

```bash
uv run python integrations/chatgpt-app/app.py package \
  --baton-url https://baton.example.org \
  --issuer https://id.example.org/realms/firefly \
  --privacy-url https://example.org/baton/processing-notice \
  --out dist/
```

`--privacy-url` is the organization's published processing notice. Add `--terms-url` when the organization has
terms of use, and `--full` to point the app at `/mcp/all`. The package `dist/firefly-baton.zip` follows OpenAI's
Agent Plugins format:

| Path in the package | Contents |
| --- | --- |
| `firefly-baton/plugin.json` | The listing under `extensions.com.openai.interface`, the version of the `baton` command, the website address, and the privacy address |
| `firefly-baton/mcp.json` | The server `baton` (`streamable-http`) at the deployment's `/mcp`, with OAuth through the realm's authorization, token, and registration endpoints and `client.mode` `dcr` |
| `firefly-baton/assets/` | The baton symbol from `brand/exports/`: in color and reversed, at 512 pixels and at 64 pixels |

The package never holds a client secret, a token, or an address with credentials, and `package` refuses an address
that is not HTTPS.

## What the model reads

At `/mcp`, the names, descriptions, and input schemas of the 22 tools come to about 37,900 characters, about 9,500
tokens on every turn. At `/mcp/all`, the 60 tools come to about 107,900 characters, about 27,000 tokens. Each answer's
text is at most 6,000 characters, and the briefing at most 2,000.

## Sources

The steps and limits follow OpenAI's documentation as published on 2026-12-22:
[Connect and test in ChatGPT](https://developers.openai.com/plugins/deploy/connect-chatgpt),
[Package your plugin](https://developers.openai.com/plugins/build/plugins),
[Submission requirements](https://developers.openai.com/plugins/deploy/submission), and
[Developer mode and MCP apps in ChatGPT](https://help.openai.com/en/articles/12584461-developer-mode-and-mcp-apps-in-chatgpt).

## See also

[Connect ChatGPT](../../docs/connect-chatgpt.md) · [MCP contract](../../contracts/mcp.md) ·
[MCP authorization](../../contracts/mcp-auth.md) · [The Claude connector](../claude-connector/README.md)
