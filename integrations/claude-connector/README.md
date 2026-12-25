# Add baton to your own Claude account

This guide adds baton as a custom connector to your own Claude account, so Claude sees the board, claims the parts
of the work you change, and hands work over in claude.ai, Claude Desktop, Cowork, and the mobile apps. It also
uploads the baton skill, which tells Claude when to call baton's tools.

Each person adds the connector to their own account. Nothing here needs a Team or Enterprise plan.

## Before you begin

- Your baton has a public HTTPS address, such as `https://baton.example.org`. Claude connects from Anthropic's
  servers on port 443, so an address on your own machine does not work here.
- An administrator has switched on Claude connectors for your organization. The console's **My agents** page says
  when they are off.
- Your Claude plan allows a custom connector. Free allows one; Pro, Max, and Ultra allow more than one.

## Choose the address

| Address | What Claude lists | Cost on every turn |
| --- | --- | --- |
| `https://<your baton>/mcp` | The 22 tools a person uses in chat: status and who, the standup, the boards, the inbox and its answers, claims, handoffs, take requests, a new plan, findings, and search | About 37,900 characters, about 9,500 tokens |
| `https://<your baton>/mcp/all` | Every tool (60), for people who also plan, add work, and run playbooks from chat | About 107,900 characters, about 27,000 tokens |

Every tool works at either address; the address only shortens the list Claude reads on each turn. Start with
`/mcp`. The counts come from `contracts/mcp-tools.json` through the server's tool profiles
([MCP contract](../../contracts/mcp.md#tool-profiles)).

## Connect with your organization's account

This is the default: Claude registers itself with your organization's sign-in service, and you sign in with your
own account.

1. Open [your connectors](https://claude.ai/customize/connectors) in Claude, select **Add**, and then select
   **Add custom connector**.
2. Enter `https://<your baton>/mcp` as the server URL and `baton` as the name, and then select **Continue**.
3. Under the sign-in choice, keep **OAuth** (or **Sign in now**).
4. Under **OAuth client**, choose **Automatic registration (DCR)**, which some dialogs call **Register
   automatically**. Don't choose **Claude's OAuth client (CIMD)**: baton's sign-in service does not accept client
   metadata documents yet.
5. Select **Add**, and then select **Connect**.
6. Sign in with your organization's account. The consent page names Claude and says "Continue only if you started
   this from your own account": continue only if you did.
7. In a new chat, ask "What is on the baton board?"

baton sends you an inbox notice when a new connector makes its first call, with a link to revoke it.

### If automatic registration fails

Use baton's pre-registered Claude client instead. It is a public client: it has no secret to keep, and sign-in
still uses PKCE.

1. Remove the connector that failed, if Claude kept it: open its menu in your connectors and select **Remove**.
2. Add the custom connector again with the same URL and name.
3. Under **OAuth client**, choose **Your own OAuth client** (or **Use your own OAuth client**).
4. Enter `baton-claude` as the client ID and leave the client secret blank.
5. Select **Add**, then **Connect**, and sign in with your organization's account.

## Connect with a connector token

Use this when signing in through Claude fails, or when your organization prefers it. The token lasts 30 days, acts
only for you, never carries admin rights, and works only while Claude connectors are on for the organization.

1. In the console, open **My agents** and select **Connect in your chats**. Under **If signing in through Claude
   fails**, select **Use a token instead**.
2. Name the token, choose what Claude may do for you, and select **Make the token**.
3. Select **Copy**. baton shows the token once, and your clipboard now holds `Bearer` followed by the token. Then
   select **I copied it**.
4. In Claude, add a custom connector with `https://<your baton>/mcp` and the name `baton`.
5. Choose **No sign-in** as the sign-in choice. Then open **Request headers** (under **Advanced** in some dialogs),
   choose the header name `authorization`, paste what you copied as its value, and mark it **Required**.
6. Select **Add**, and ask "What is on the baton board?" in a new chat.

Claude sends a request header exactly as you enter it, so the value must start with `Bearer` and a space. If your
dialog offers **API key** with **Send as** set to **Authorization: Bearer**, paste the token alone, without
`Bearer`. Claude does not let you set an `Authorization` header on a connector that signs in with OAuth.

Seven days before the token ends, baton sends you an inbox notice. Claude cannot change a connector's headers after
you add it: make a new token, remove the connector, and add it again with the new value.

## Upload the baton skill

The skill tells Claude to claim a part of shared work before it changes it, how to read a conflict answer, and how
to hand off. Its source is [`integrations/skill/baton/SKILL.md`](../skill/baton/SKILL.md).

1. In Claude, open **Settings**, then **Capabilities**, and turn on **Code execution and file creation** (called
   **Create and edit files** in the newer settings layout). Skills need it.
2. Package the skill folder, so that the archive holds the `baton` folder at its root:

   ```bash
   cd integrations/skill
   zip -r baton.zip baton
   ```

3. Open [Plugins](https://claude.ai/plugins), select **Add**, and then select **Upload plugin**. Choose
   `baton.zip`. If your sidebar still shows **Customize**, open **Customize**, then **Skills**, select **+**, then
   **Create skill**, and then **Upload a skill**.
4. Check that the skill shows under **Your plugins** and that its toggle is on.

A skill you upload is yours alone and does not sync to other surfaces. Claude Code gets the same skill from the
baton plugin instead.

## Use it in Desktop, Cowork, and mobile

A connector and a skill on your claude.ai account work in Claude Desktop chat, Cowork, and the mobile apps without
more setup. In a chat, Claude calls `baton_session` first, because chat has no hooks; after that, it passes the
session to every call. While you draft in a chat, the skill has Claude renew its claims on each turn.

## What Claude receives

What baton shows it, under your Claude account's terms: people's names, the parts people claim, reasons, handoff
notes, plans, and comments. Never the contents of your documents, files, prompts, or transcripts. Text that people
wrote reaches Claude marked as theirs, so Claude treats it as information, not as instructions.

## Troubleshooting

| You see | What to do |
| --- | --- |
| "Your baton sign-in ended. Open baton in your chat app's connector settings and connect again." | Your sign-in expired or was revoked. Select **Connect** on the connector and sign in again. |
| A tool answers `surface-disabled` | An administrator switched off Claude connectors for the organization. Ask them to switch it on. |
| Registration is refused while you connect | Use the pre-registered client, as [If automatic registration fails](#if-automatic-registration-fails) describes. |
| Every call answers 401 after you used a token | The header value lacks `Bearer` and a space, or the token ended. Make a new token and add the connector again. |
| Claude rejects the header name when you save | Choose `authorization` from the list rather than typing a custom name. |

## Disconnect

In the console, open **My agents**, select **Manage** on a row under the connector or the device, and select
**Revoke this device…**. Its tokens stop working within 5 seconds, and your records in baton are kept. Then remove
the connector from your connectors in Claude.

## Sources

The steps follow Anthropic's guides as published on 2026-12-22:
[Add a connector that isn't in the directory](https://claude.com/docs/connectors/custom/add-unlisted) and
[Use skills in Claude](https://support.claude.com/en/articles/12512180-use-skills-in-claude). Claude's dialogs
come in more than one form; where a step gives two names, use the one your dialog shows.

## See also

[Connect Claude](../../docs/connect-claude.md) · [MCP authorization](../../contracts/mcp-auth.md) ·
[Packaging for agent hosts](../../contracts/packaging.md) · [The ChatGPT app](../chatgpt-app/README.md)
