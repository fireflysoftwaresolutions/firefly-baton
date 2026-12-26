# Console

This page is the map of the baton console: its seven modules, what each one is for, and where each page lives, so
you know where to look before you open it.

People change their work through their agents, the `baton` command, and MCP, and open the console to see the whole
picture and to do the few things only a person should do. The console's address is your baton's address. Links
copied from the console or the CLI open the same view, filters included.

## The modules

The sidebar has three zones: your own area at the top, the place you work in (a project, **All projects**, or the
organization), and a foot that leads to the other place. Each module does one job and has one home page.

| Module | Scope | What it answers | Who opens it most | Page |
| --- | --- | --- | --- | --- |
| **You** | Yours | What waits for me, what am I responsible for, and which agents act for me? | Everyone; the **Inbox** is the console's home | [You](reference/console/you.md) |
| **Overview** | One project | What is this project, and where does it stand? | Everyone who can see the project | [Overview](reference/console/overview.md) |
| **Work** | One project | What has to be done, who is responsible for each part, and what is in the way? | Team leads and contributors | [Work](reference/console/work.md) |
| **Live** | One project, or all | Who and which agents work right now, what does each hold, and who waits? | Everyone, before they start a part | [Live](reference/console/live.md) |
| **History** | One project, or all | What did the project produce, and who and what made each result? | Auditors, leads, anyone after a result | [History](reference/console/history.md) |
| **Project settings** | One project | How does this project work, who is in it, where does its work live, and what do its agents follow? | Maintainers change it; everyone reads it | [Project settings](reference/console/project-settings.md) |
| **Organization** | The organization | Who is in it, in which team, and what does every project share? | Admins change it; everyone reads most of it | [Organization](reference/console/organization.md) |

What each module is not: Overview lists no people and no work, it links to them; Live assigns nothing, which is
Work's job; Work shows no live sessions, a card names its agent and links to Live; History changes nothing.

## Every page and its address

| Module | Page | Route |
| --- | --- | --- |
| You | Inbox (the home page) | `/inbox`, `/inbox/:id`; `/` opens it |
| You | My work | `/my-work` |
| You | My agents | `/my-agents` |
| You | Your data (in the person menu) | `/my-data` |
| Overview | Overview | `/projects/:org/:project` |
| Work | Board, List, Plans, Milestones | `/projects/:org/:project/work`, `…/work/list`, `…/work/plans`, `…/work/milestones` |
| Work | A work item, and a run on it | `/items/:id`, `/items/:id?run=:run` |
| Work | A plan: Who does what, The plan, Changes | `/plans/:id`, `/plans/:id/text`, `/plans/:id/changes` |
| Live | People, In use | `/projects/:org/:project/live`, `…/live/in-use`; `/live` and `/live/in-use` for all projects |
| History | Results and a result's trace, Standup | `/projects/:org/:project/history`, `…/history/standup`; `/history` and `/history/standup` for all projects |
| Project settings | General, Members, Sources, Claim rules, Agent lessons | `/projects/:org/:project/settings`, `…/settings/members`, `…/settings/sources`, `…/settings/claim-rules`, `…/settings/lessons` |
| Organization | People, Teams, a team | `/org/people`, `/org/teams`, `/org/teams/:team` |
| Organization | Agents and devices, Data requests | `/org/devices`, `/org/data-requests` |
| Organization | Work types, a type, playbooks, a playbook, the Registry | `/org/work-types`, `/org/work-types/:key`, `/org/work-types/playbooks`, `/org/work-types/playbooks/:namespace/:name`, `/org/work-types/registry` |
| Organization | Add a type; publish a template; publish a playbook | `/org/work-types/new`, `/org/work-types/:key/publish`, `/org/work-types/playbooks/new`, `/org/work-types/playbooks/:namespace/:name/publish` |
| Organization | Sign-in | `/org/sign-in` |

A project key has two parts or more, such as `acme/eu-fee-launch`, so a project's pages read
`/projects/acme/eu-fee-launch/work`.

## Pages outside the modules

These pages open without the sidebar, because each asks one question and nothing else should distract from it.

| Page | Route | What you do there |
| --- | --- | --- |
| Sign in | `/sign-in` | Sign in with your organization's account |
| Choose an organization | `/choose-organization` | Pick the organization you work in now, when you belong to more than one |
| Sign in a device | `/device` | Compare the code `baton login` printed, and approve or deny the device |
| Confirm a request | `/confirm/:id` | Approve or decline a change the `baton` command asked for on your device |
| Move your sign-in | `/link/:id` | Follow an admin's link that moves your sign-in to your organization's own provider |
| Signed in again | `/step-up-done` | Where a fresh sign-in lands before an action that affects other people |

## Find your way

- **The place block** in the sidebar is the only scope control. Choose a project, **All projects**, or the
  organization in its menu; a link into another place names it, such as **Open in Payments**.
- **Keyboard shortcuts,** while they are on in the person menu: `g i` Inbox, `g m` My work, `g o` Overview, `g w`
  Work, `g l` Live, `g h` History, `g s` Project settings, `p` the place menu, `/` or `Ctrl K` search, `j` and `k`
  the next and previous inbox item, `?` the list, and `Esc` to close a sheet or dialog.
- **A past moment.** The time control in the header shows a page as it was at a time or a journal position; **Back
  to now** returns to the live page. What you may see is decided by your rights today. See
  [Read a past moment](how-to/read-a-past-moment.md).
- **Commands to copy.** Where the console does not make a change itself, it shows the `baton` command or the
  sentence to ask your agent.

## Not in the v1 console

Editing an item's fields, writing or approving a plan, accounting screens beyond an item's spent time and History's
standup, and retention and legal hold. Use the [`baton` command](cli.md) or your agent; [Operations](operations.md)
covers retention.

## See also

[First research brief](tutorials/first-research-brief.md) · [Work together](work-together.md) ·
[Console design](design/console.md) · [Design system](../DESIGN.md)
