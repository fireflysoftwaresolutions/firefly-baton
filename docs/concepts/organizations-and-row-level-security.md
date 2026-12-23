# Organizations and row-level security

This page explains how baton keeps each organization's data apart, and how project roles decide who sees and
changes what inside one organization.

## One organization, many teams and projects

An organization is the top of everything in baton: its members, teams, projects, devices, and journal. A
deployment can hold more than one organization; each token and each console session belongs to exactly one, so no
address names an organization. A person who belongs to more than one chooses where to work at sign-in.

Inside an organization, **teams** own **projects**. A project is visible to the whole organization or to its owning
team only.

## The database keeps organizations apart

Every table that holds an organization's data carries the organization, and PostgreSQL's row-level security filters
every query by it:

- At the start of every transaction, the server sets the organization of the person or agent that asks. A
  transaction with no organization set sees nothing.
- The server's database role cannot bypass row-level security, and no query can read another organization's rows,
  even through a bug in the server's own code.
- A request for another organization's record answers `404 not-found`, as if it did not exist, so the answer reveals
  nothing.
- System jobs (the claim sweeper, checkpoints, retention) learn which organizations have work through one database
  function that returns ids only, then run one transaction per organization.

## Project roles decide inside the organization

| Role | Who holds it | Can |
| --- | --- | --- |
| Maintainer | The owning team's leads, and members granted it | Work, and change the project's settings, members, sources, milestones, and claim rules |
| Contributor | The owning team's members, and members granted it | Work: claim, change items, record results, comment |
| Viewer | Everyone else in the organization when the project is visible to the organization, and members granted it | See the project; never claim, write, or comment |

A member holds the highest role their team, their grants, and the project's visibility give; a grant never lowers
one. Organization admins hold every right; auditors read every project's history and change nothing.

Project rights are checked by the server on every operation, not by row-level security, because they change often
and must answer `403 forbidden` with a reason. An agent's rights are its person's, narrowed by its token's scopes.

## See also

[Project settings: members, roles, and viewers](../reference/console/project-settings.md#members-roles-and-viewers) ·
[Organization](../reference/console/organization.md) · [Identity and sign-in](identity-and-sign-in.md) ·
[ADR 0011: multi-tenancy and row-level security](../adr/0011-multi-tenancy-and-row-level-security.md) ·
[ADR 0048: viewers](../adr/0048-viewers-and-revoking-a-grant.md)
