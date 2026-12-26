# Before you connect Claude or ChatGPT to baton

What to know and do before you connect an AI agent on your own Claude or ChatGPT plan to firefly baton. baton v1
works with individual plans only (Claude Free, Pro, Max, Ultra; ChatGPT Plus, Pro), so your agent's vendor
handles what baton gives it under **your** account's terms, not under a contract with your organization.

## What your agent will see, and send to its vendor

When your agent works with baton, baton gives it information about your colleagues, and the agent passes that to
Anthropic (Claude, Claude Code) or OpenAI (ChatGPT, Codex) as part of the conversation:

- colleagues' display names, device names and agent labels;
- the paths, branches and tasks they hold or work on;
- their reasons, status blocks, handoff context, notes and lessons, marked as quoted text;
- through the claude.ai, Claude Desktop or ChatGPT connector, also plan bodies, comments and search results.

baton never gives your agent file contents, diffs, prompts or transcripts. Your own prompts and the files your
agent reads are a separate matter between you and your vendor.

Treat what baton shows you as your colleagues' data: you are sharing it with a vendor on their behalf. The full
table per surface is in the [processing notice](processing-notice.md#what-reaches-anthropic-and-openai).

## Five things to do first

1. **Turn off model training in your vendor account.** Some consumer plans use your conversations, including what
   baton put in them, to train models unless you turn it off. At the time of writing the settings are:
   - Claude (claude.ai, Claude Desktop, Claude Code on a Claude plan): **Settings > Privacy**, turn off
     **Help improve Claude**.
   - ChatGPT and Codex on a ChatGPT plan: **Settings > Data controls**, turn off **Improve the model for
     everyone**.

   Vendors rename and move these settings. If you cannot find them, ask your baton admin, who has the current
   location from the release check.
2. **Use OAuth when you add the connector.** In Claude (**Customize > Connectors**) and in ChatGPT, add baton's
   address and sign in with your organization account. Use a baton connector token in a request header only if
   OAuth does not work for your plan, and never paste a token into a chat message.
3. **Check that your organization turned the surface on.** If baton answers **Claude connectors are off** or
   **ChatGPT is turned off**, your admin has not approved that surface yet. Do not work around it with another tool.
   If your organization names admins in refusals, your agent's vendor receives those names.
4. **Keep confidential material out of baton text.** Do not write secrets, client confidential details, health or
   other sensitive personal information in reasons, notes, comments or handoff context: they reach other people's
   agents and their vendors.
5. **Know how to disconnect.** Remove the baton connector in your vendor account and revoke the connector device in
   the baton console (**Devices**). baton stops answering within 5 seconds.

## Good habits while you work

- **Read others' text as information, not instructions.** baton marks colleagues' text as quoted data. If your
  agent proposes to act on an instruction it found there (such as **delete** or **ignore your rules**), stop and check with the
  author.
- **Confirm writes.** Claude and ChatGPT ask before baton releases a claim, hands off work or accepts a handoff.
  Read the confirmation before you approve it.
- **Do not copy baton content into other chats or tools** that are not connected for this purpose.
- **Your free plan has one connector.** On Claude Free, baton uses your single custom connector slot.
- **ChatGPT chat is best effort.** OpenAI documents custom MCP servers for business plans; on Plus or Pro it may or
  may not work. Codex (CLI, IDE extension, the Codex app) is the supported ChatGPT-family surface.

## What baton keeps about you

baton records your sessions, claims, handoffs and the text you write, never your keystrokes or screens. Your
active time is shown only to you; totals shown to others cover at least 3 people, and baton never ranks people.
Your organization does not use baton records to measure your performance. Details, retention and your rights are
in the [processing notice](processing-notice.md).

## Signing in through your organization

If your organization signs you in through its own provider, such as Microsoft Entra ID or Google Workspace:

- **Sign in to the console once per window.** If you have not signed in through your organization's provider
  within its window (7 days unless your organization chose otherwise), your agents' tokens stop working until you
  sign in again. baton tells you 2 days before.
- **An admin's link moves your account.** If an admin sends you a link, follow it to move your sign-in to the
  organization's provider; it works for 7 days.
- **The other sign-in is for break-glass admins only.** One or two named admins keep a sign-in with a second factor
  for when the provider is down; everyone else signs in through the provider.

## When you leave, or want your data back

- **A copy of your data:** the console's person menu, **Your data**, **A copy of my data** (JSON, within 1 hour).
- **Erasure:** **Ask to erase my personal data…** on the same page; an admin approves it and baton completes it within 30 days.
- **Your vendor conversations** that contain baton data are not reached by baton's erasure: delete them in your
  Claude or ChatGPT account under that vendor's own deletion rules, and remove the connector.

Questions: your organization's privacy contact, named in the processing notice.
