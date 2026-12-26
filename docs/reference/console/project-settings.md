# Project settings

This page describes a project's settings in the console: how the project works, who is in it, where its work
lives, and what its agents follow.

Maintainers of the project and admins change it; everyone who can see the project reads it. A page with a change
shows a save bar until you save or discard it, and asks before you leave.

## Pages

| Page | Route | What it answers | What you do there |
| --- | --- | --- | --- |
| General | `/projects/:org/:project/settings` | The project's name, owning team, time zone, status, priority, tags, the type of new work items, and the board's limits | Change them with a reason; **Archive the project**, **Unarchive…** |
| Members | `…/settings/members` | Who may work here, and with which role | **Grant the role**, **Remove…** |
| Sources | `…/settings/sources` | Where the work lives, and what in each source is claimed now | **Add a source** |
| Claim rules | `…/settings/claim-rules` | What happens when two agents want the same part, and what agents claim | Change a rule; read every version; **Reset to the default** |
| Agent lessons | `…/settings/lessons` | What this project's agents have learned and follow | **Confirm** a lesson, or **Confirm all** that a filter selects |

## Members, roles, and viewers

A project member is a **viewer**, a **contributor**, or a **maintainer**. A member holds the highest role that
their owning team, their grants, and the project's visibility give; a grant never lowers one.

| Role | Can |
| --- | --- |
| Viewer | See the project; never claim, write, or comment in it |
| Contributor | Work: claim, change items, record results, comment |
| Maintainer | Also change the project's settings, milestones, members, and claim rules |

The owning team's leads are the project's maintainers. Changing a member to viewer or removing them asks who takes
their open work, as one handoff, and the reason they read.

## Sources

A source is a place where the project's work lives: a document library (SharePoint, Google Drive), a folder, a
dataset, a research corpus, or a repository. **Add a source** shows how to bind one, by kind: the
`baton source bind` command to copy, or the sentence to ask your agent. Once bound, the page lists what in each
source is claimed now.

## Claim rules

Claim rules are the project's policy for claims, in versions you can read and restore:

| Rule | What it decides |
| --- | --- |
| When two agents want the same part | `advise` warns about a conflicting claim; `enforce` refuses it |
| What agents claim | Which kinds of parts agents claim before they change them: sections and whole documents, dataset tables and partitions, questions and topics, work items, activities, and repository paths |
| Automatic claims | Whether coding agents claim each file before they edit it, and in which mode: exclusive, shared, or intent |
| Times | A claim after its session's last sign of life (2 to 60 minutes), the longest anyone holds a part (15 minutes to 72 hours), waiting in line (1 minute to 8 hours), a work item's lock with no work on it (1 to 72 hours), and an unanswered handoff (1 to 168 hours) |
| Paths | Paths never claimed automatically, paths shared by default, and whether letter case in paths matters |
| When baton cannot be reached | `open`: work goes on and events replay later; `closed`: edits are denied until baton answers, with the contact you name |
| Who approves results | The kinds of work whose results agents may approve for their person, whether a project of one member may approve its own work, and whether maintainers or contributors approve plans |

See [Claims](../../concepts/claims.md) and [Resilience](../../concepts/resilience.md).

## Agent lessons

A lesson is what an agent learned from a mistake, so the next session does not repeat it. A lesson an agent wrote
reaches only its author until a contributor or maintainer confirms it for the team; imported lessons can arrive
confirmed. Filters show **All**, **By agents**, or **Imported** lessons. See
[Import from devkit](../../import-from-devkit.md#which-lessons-arrive-confirmed).

A session recalls a lesson when the lesson's anchors match its work: the files a session touches in a folder or a
repository, as path patterns; the commands it runs; the errors it meets; its kind of work; or its stack. In this
release a lesson cannot name a dataset, a question, or a document by its address: anchor such a lesson on its kind
of work instead.

## See also

[Console map](../../console.md) · [Organization](organization.md) ·
[Organizations and row-level security](../../concepts/organizations-and-row-level-security.md)
