# You: Inbox, My work, My agents, and Your data

This page describes the console's own area of each person: what waits for you, what you and your agents are
responsible for, which agents act for you, and your personal data. It is the same in every project.

Everyone uses it. The **Inbox** is the console's home page, so every session in the console starts with what waits
for you.

## Pages

| Page | Route | What it answers | What you do there |
| --- | --- | --- | --- |
| Inbox | `/inbox`, `/inbox/:id` | What waits for me? | Answer each item: accept or decline a handoff, answer a request, approve or reject a step, take work your team may take, mark a notice done |
| My work | `/my-work` | What am I and my agents responsible for, in every project? | Open an item; follow **Open Work in …** to the project it belongs to |
| My agents | `/my-agents` | Which agents act for me, and where do they run? | Connect a chat app or a computer, make a connector token, and rename or revoke a device |
| Your data | `/my-data`, from the person menu | What does baton hold about me? | Ask for a copy of your data, or for its erasure, and follow the request |

## Inbox

The Inbox is the only list of what waits for you; no other page repeats it. Its sections are **Waiting for you**,
**For your information**, **Waiting on others** (what you sent), and **Done**.

| An item that is | Comes from | Your answers |
| --- | --- | --- |
| A handoff | A teammate, or your own earlier session, passing claims, items, or runs to you with context | **Accept**, or **Decline…** with a reason the sender reads |
| A request to hand over | Someone who meets your claim and asks for it | **Hand it over…**, or decline |
| A request to take work | Someone who **asks to take** work you are accountable for | **Accept** makes them responsible; **Decline…** needs a reason |
| An approval | A run's step that needs your approval | **Approve** or **Reject…**, against the step's evidence. baton never asks it of whoever produced what the step approves; in this release the request does not list which of the step's inputs you wrote |
| A question or a decision | A teammate or an agent that needs your answer | **Answer** or **Decide** |
| A lesson to confirm | An agent's lesson that reaches only its author until a person confirms it | Open it in Agent lessons |
| Work your team may take | An item given to your team, not to a person | **Take it** |
| A notice | A mention, a connector's first call, a token that ends soon, a handoff that lost claims | **Mark done** |

Requests you sent wait under **Waiting on others**, where **Withdraw…** takes one back. `j` and `k` move between
items.

## My work

One list of everything you and your agents are responsible for: work items and the steps of runs, mixed in one
list per project, with each row's state, who holds it, and its due date. The context line counts them, the total
first, such as **4 open for you and Claude Cowork: 3 items and 1 step in 2 projects**.

| A row of | Shows |
| --- | --- |
| A work item | Its type's icon, its title, and its type, such as **Research** |
| A step of a run | The step's number in the same tile, its name, and a caption that names its item, such as **Step of EU fee benchmarks**. A pending step says under its state what it waits for, such as **Waits for 7 Write the report**, or **Ready to start** when nothing holds it back |

A step's due date is its item's. Items and steps come in due-date order, undated last; at one date items come
before steps, and the steps of one run by number. Steps of runs that belong to no project come last, in a group of
their own. A line under the list names the work given to your teams that nobody has taken yet. My work changes
nothing: an item opens its page, and a step opens its run at that step. To give work to someone else, open the
project in **Work**.

## My agents

An agent is an AI identity that acts for you: your Claude, your ChatGPT, Claude Code or Codex on a computer. It
never has more rights than you, and you answer for what it does. The page offers two equal ways to connect one:

- **Connect in your chats:** Claude or ChatGPT, through a connector that signs in with your organization's account,
  or a connector token you make here (**Make a new token**; baton shows it once). See
  [Connect Claude](../../connect-claude.md) and [Connect ChatGPT](../../connect-chatgpt.md).
- **Connect on a computer:** the `baton login` command to copy, which leads to the **Sign in a device** page, where
  you compare the code and approve the device. See [Install the clients](../../how-to/install-the-clients.md).

The page groups your agents by where they run: **In your chats** for your connectors, then one group per computer
or cloud environment. baton tells your agents apart by their host and the device or connector they run on, so Claude
Code on your laptop and Claude Code on your desktop are two agents, and two windows of it on the laptop are one.
An agent whose device the page does not list, such as one on a revoked device, shows under **Place not known yet**,
so the page never hides an agent of yours.

Each device and connector shows when it last acted. **Rename** names a device; **Revoke this device…** ends its
tokens on every server within 5 seconds and keeps your records.

## Your data

**What baton holds about you** lists the records that name you. **Download a copy of my data** asks for a copy,
and **Your requests** lists your requests for a copy of your data or for its erasure, and where each one stands. An
erasure waits for an admin's approval; see
[Export and erase personal data](../../how-to/export-and-erase-personal-data.md).

## See also

[Console map](../../console.md) · [People and their agents](../../concepts/people-and-agents.md) ·
[Handoffs](../../concepts/handoffs.md) · [Work together](../../work-together.md)
