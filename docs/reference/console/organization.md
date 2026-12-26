# Organization

This page describes the console's Organization module: who is in the organization, in which team, which agents and
devices act for its people, the kinds of work every project shares, and the requests about personal data.

Admins change it; everyone reads most of it. Open it from the sidebar's foot, **Acme · Organization**, or from the
place menu.

## Pages

| Page | Route | What it answers | Who changes it | What you do there |
| --- | --- | --- | --- | --- |
| People | `/org/people` | Who is in the organization, in which team, with which role | Admins | Copy the commands that invite people from a terminal (`baton login --admin`, then `baton invite add <email>`), **Merge…** a placeholder member an import made, **Remove a member…** |
| Teams | `/org/teams`, `/org/teams/:team` | Which teams there are, who leads each, its people with their agents, capacity, and load, and its projects | Admins create teams; a team's leads manage it | Open a team |
| Agents and devices | `/org/devices` | Every machine and chat app that acts for someone in the organization | Admins | **Revoke…** a device or a connector |
| Work types | `/org/work-types`, `/org/work-types/playbooks`, `/org/work-types/registry` | The kinds of work the organization has, their templates, their playbooks, and every registry document by its reference | Admins add types and publish templates; a project's maintainers publish its playbooks; each with a fresh sign-in | Open a type or a playbook and read each version; **Add a type…**; **Publish a new version…**; withdraw a version a newer one fixes |
| Data requests | `/org/data-requests` | Who asked for a copy or an erasure of their data, and where each request stands | Admins | **Approve the erasure** or **Refuse the erasure** with a reason |
| Sign-in | `/org/sign-in` | How the organization's people sign in, through the organization's own identity provider | Admins, with a fresh sign-in, from the console only | **Add a provider**, **Test sign-in**, and turn it on; **Verified domains**; **Teams from groups**; links under **Moving people to** the provider; **Sign-in rules** (require the provider, break-glass admins, the suspension window) |

## Roles in the organization

| Role | What it adds |
| --- | --- |
| Member | Works in the projects their teams and grants give them |
| Auditor | Reads every project's history and trace, and other members' sessions with a reason the journal keeps; changes nothing |
| Admin | Manages people, teams, devices, data requests, sign-in, retention, and the organization's surfaces |

An admin's changes need a console session signed in within the last 15 minutes, or a one-hour admin token from
`baton login --admin`; an older session asks you to sign in again first. Changes on **Sign-in** accept the console
session only, never a token, because they change who can sign in. In a team, a person is a member or a lead;
a team's leads are the maintainers of the projects it owns. Project roles are on
[Project settings](project-settings.md#members-roles-and-viewers).

## Sign-in

The **Sign-in** page has these parts, top to bottom:

| Part | What it holds |
| --- | --- |
| Provider | The organization's provider, **On** or **Off**, its settings, the client secret's last 4 characters and end date, the last test, and the redirect address to register at the provider. **Test sign-in**, **Change settings**, **Turn off…**, or **Remove…** |
| Test sign-in | The steps of the latest test, what the provider sent, and what a sign-in with that account would do |
| Verified domains | Each domain with **Waiting for the record**, **Verified**, **Record missing**, or **Lapsed**, its TXT record, **Verify**, **Let people join…**, and **Remove…** |
| Teams from groups | The group mappings, each a group to one team as member or lead |
| Moving people to the provider | The links sent to members, with **Copy link** and **Revoke…** |
| Sign-in rules | Whether only the provider signs people in, the break-glass admins, and the suspension window |

The guides start at [Set up Microsoft Entra ID](../../how-to/set-up-microsoft-entra-id-sign-in.md).

## Work types

A work type is a kind of work with its template: its fields, the done-when criteria, and the prefix of its items'
ids. A playbook is a versioned procedure for a kind of work, such as market research, a document, a data analysis,
or a code change; a run of a playbook gives each step to someone by capability and closes it only with its
evidence and approvals. Both live in the organization's schema registry as immutable versions, and every write
names the exact version it follows. See [Work](work.md#work-items) and the
[registry documents](../../../contracts/README.md).

The editor that adds a type or publishes a version checks the JSON document against its kind's schema as you type, says
what changes from the version it starts from and whom the change affects, and publishes only with a reason of 10 to 500
characters, kept with the version. A published version never changes: new items or runs take the new one, and a wrong
one is withdrawn, with a reason, once a newer version fixes it. Publishing needs a sign-in less than 15 minutes old; the
console asks for it in a small window and keeps the document and the reason meanwhile.

## See also

[Console map](../../console.md) · [Identity and sign-in](../../concepts/identity-and-sign-in.md) ·
[Privacy and retention](../../concepts/privacy-and-retention.md) ·
[People and their agents](../../concepts/people-and-agents.md)
