# Console

This page lists every page of the baton console, with the question it answers and what you can do there, so you
know where to look.

In v1, people change their work through their agents, the `baton` command, and MCP, and open the console to see
the whole picture and to do the few things only a person should do. Where the console does not do
something, the page shows the command to copy. Its address is your baton's address; links copied from the console
or the CLI open the same view, filters included.

## Now

| Page | Route | What it answers, and what you do there |
| --- | --- | --- |
| Board | `/board` | Who and which agents work on what right now, and what is in someone's way. Filter by team or person; connect Claude; a team's leads start a new project |
| My work | `/work` | The work board of your own items and your agents' |
| Inbox | `/inbox` | What waits for you: handoffs, requests, decisions, mentions, and work your team may take. Accept or decline a handoff, answer a request, approve a step, take work, or mark an item done |
| Confirm a request | `/confirm/:id` | Whether a change the `baton` command asked for on your device should go through. Approve or decline it |

## Project

The project switcher in the header sets the project of these pages.

| Page | Route | What it answers, and what you do there |
| --- | --- | --- |
| Overview | `/p/:project` | What the project is, where its work lives, and where it stands. Its handoff note and sources are here |
| Milestones, Members, Sources, Settings | `/p/:project/milestones`, `/members`, `/sources`, `/settings` | What the project aims at and by when; who may work here and with which role; where the work lives and what in it is claimed; the project's settings. Maintainers change milestones and settings |
| Work | `/p/:project/work`, `/p/:project/items` | What is open in the project, who has it, and what is in the way. Switch between the board and the list; add a work item from its type's template |
| Work item | `/items/:id` | What an item is, where it stands, who holds each role, and what the work produced. Open its trace |
| Plans | `/p/:project/plans` | Which plans the project follows, and whether each is covered |
| Who does what, The plan, Changes | `/plans/:id`, `/plans/:id/text`, `/plans/:id/changes` | Who does which part of a plan and who answers for it; the plan's text; its revisions. Take work, ask to take it, answer take requests, or hand your own work back |
| Claims map | `/p/:project/claims` | Who holds which part of the work, in every source, and who waits for it |
| Trace | `/trace?from=:ref` | Who and what made a result, with which agent, from which device, and why. Walk from a result, an item, a plan, or a commit, both ways |
| Lessons to confirm | `/p/:project/lessons` | Which lessons reach only their author. Contributors and maintainers confirm one, so it reaches the team's sessions |
| Policy | `/p/:project/policy` | The rules the project follows for claims, and what changes if you change one. Maintainers change it |

## Organization

| Page | Route | What it answers, and what you do there |
| --- | --- | --- |
| Teams, a team | `/teams`, `/teams/:team` | Which teams there are, who leads each and what they own; a team's people with their agents, capabilities, capacity, and load |
| Members | `/members` | Who is in the organization. Admins invite people and merge the placeholder members an import made |
| Devices and connectors | `/devices` | Which machines and chat apps act for you. Connect Claude, make a connector token, rename or revoke a device; admins see everyone's |
| Data requests | `/data-requests` | How to get a copy of your data or have it erased, and where your request stands. Admins approve or refuse erasures |
| Types and playbooks | `/definitions`, `/definitions/playbooks` | The kinds of work and the procedures the organization has, and what each requires. Read only in v1 |

## Sign-in pages

| Page | Route | What it answers, and what you do there |
| --- | --- | --- |
| Sign in | `/sign-in` | How you get in: sign in with your organization's account |
| Choose an organization | `/choose-organization` | Which of your organizations you work in now, when you belong to more than one |
| Sign in a device | `/device` | Whether the terminal asking to sign in is yours. Enter the code `baton login` printed, compare it, and approve or deny the device |

## Reading a past moment

The time control in the header shows every page as it was at a past moment: a time, or a journal position from an
answer. **Back to now** returns to the live view. What you may see is decided by your rights today.

## Not in the v1 console

Editing an item's fields, writing a plan, report and accounting screens, retention and legal hold, and switching
surface families on or off. Use the [`baton` command](cli.md) or your agent; [Operations](operations.md) covers
retention.

## See also

[Work together](work-together.md) · [Connect Claude](connect-claude.md) · [Console design](design/console.md) ·
[Design system](../DESIGN.md)
