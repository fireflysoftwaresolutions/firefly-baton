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

The Inbox is the only list of what waits for you; no other page repeats it. It has three tabs:

| Tab | What it lists |
| --- | --- |
| **To you**, with the count of what waits | **Waiting for you**: what asks you to act, from every project, who waits on you now first, then what ends first. **For your information**: notices that ask nothing of you |
| **Done** | What you answered or marked done, for a day |
| **Sent by you** | **Waiting on others**: the handoffs and requests you sent, until someone answers them |

Select a row to open its item in a sheet beside the list, or over it on a phone. `j` and `k` move between items.
After you answer one, the sheet opens the next item that waits for you.

| An item that is | Comes from | In its sheet |
| --- | --- | --- |
| A handoff | A teammate, or your own earlier session, passing claims, items, or runs to you with context | Choose where its claims go, then **Accept handoff**; or **Decline…** with a reason the sender reads |
| A request for a claim you hold | Someone who meets your claim and asks for it | **Hand it over…**, **Answer**, or **Decline…** with a reason |
| A question or a review request | A teammate or an agent that needs your answer | **Answer**, or **Decline…** with a reason |
| A request to approve a plan | A teammate who asks you to approve a version of a plan | The console does not approve plans yet: run the `baton plan approve` command the sheet shows, or ask your agent. **Read version …** opens the plan; **Decline…** needs a reason |
| A request to take work | Someone who **asks to take** work you are accountable for | **Accept** makes them responsible; **Decline…** needs a reason |
| A decision | A teammate or an agent that needs your choice | Choose an option, the recommended one marked, and select **Decide** |
| An approval of a result | A result that needs your approval | **Approve** against the checks you keep selected, or **Reject…** |
| An approval of a step | A run's step that needs your approval | **Approve** against the evidence you keep selected, or **Reject…**. Between the step's marks and its evidence, a line says what you wrote of the step's inputs, such as **You wrote none of its inputs.** or **You wrote 1 of its 4 inputs: NL fees.**, each name a link to its record in History. baton never asks it of whoever produced what the step approves: when you did, the sheet says so, tells you to ask another maintainer of the project, and has no **Approve** |
| Agent lessons to confirm | An agent's lessons, which reach only their author until a person confirms them | **Open Agent lessons**; the item leaves the Inbox when no lesson waits |
| Work given to your team | An item given to your team, not to a person | **Take it** |
| A lock of yours that ends | A claim or item lock you hold that ends soon; it counts in the header until you answer | **Renew** keeps it for another lease; **Let it go** releases it so whoever waits can have it |
| A notice | A mention, a claim of yours that was broken, a session of yours that an admin ended, a conflict in your work, a change not applied, a new device or connector of yours, a connector token that ends soon, a result of yours that was rejected | A link to what it is about, such as **Open the item**, and **Mark done**, which moves it to **Done** |

Under **Sent by you**, open a handoff or a request and select **Withdraw…** to take it back.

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
