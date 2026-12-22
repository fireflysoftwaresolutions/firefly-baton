# ADR 0048: Viewers, a grant's reason, revoking a grant with its work, and what the console reads of changes

- **Status:** Accepted
- **Date:** 2026-12-22
- **Deciders:** Software architect (The Architect); approval: the tech lead (Morpheus). The Security engineer (The
  Keymaker) had no live lane, so the threats below are modeled from his earlier rules and wait for his review.
  Asked by the Frontend engineer (Trinity) for the project's Members tab and the plan's Changes tab (M1237), the
  Backend engineer (Tank) for the handoff path of an assignment (M1191), and the tech lead's decisions D200 and D201
- **Applies:** D146, D190, D200, D201, R54.4, R58.3, R59.4
- **Amends:** [ADR 0011](0011-multi-tenancy-and-row-level-security.md) (decision 5, project roles),
  [ADR 0044](0044-plans-decide-who-does-what.md) (decisions 4 and 7),
  [ADR 0045](0045-work-board-projects-and-teams.md) (decisions 1 and 7)

## Context

The console's redesigned Members tab shows three things the contract cannot answer (M1237): the reason a grant was
given (`ProjectGrantPut` takes one, `ProjectGrant` never returns it), a revoke dialog that asks who takes the
person's work and why (`deleteProjectGrant` takes neither), and a Viewer role for people who follow the work without
doing it. ADR 0011 already makes everyone in the organization a viewer of a project whose visibility is
`organization`, and `Project.your_role` and `Board.read_only_reason` already name `viewer`, but nobody can be made a
viewer of a project that only its team sees, and no operation says what a viewer may do.

Two smaller gaps came with it: `WorkUnit` has no step number, so the console reads each run for its step tiles; and
`ChangelogEntry.change` is an untyped object, so the Changes tab guesses at `via` and the people an assignment named.
The Backend engineer added `Via.HANDOFF` to the assignment rule for the responsible an accepted handoff sets, which
`events.md` did not list.

**Forces.**

- Requirements: D200 (a viewer sees the project and never claims, writes or comments; option A), D201 (a revoke with a
  reason and `work_to` that moves the person's open work as one handoff; option A), R59.4 and D146 (work never stays
  with someone who cannot see or do it), D190 (steps in other people's runs are reassigned, take requests withdrawn).
- Constraints: `/v1` changes are additive (ADR 0014): new enum values, new optional fields, new operations; v1
  clients treat an unknown enum value as other. The server's contract test derives each operation's expression from
  `x-baton-authorization.roles`, so the prose `public` and `admin` must not change.
- Quality attributes: one place says where a viewer stands for every operation, checkable by a test; least
  privilege (a viewer's agent reads, never writes); no work left orphaned by a change of rights.
- Must not change: the meaning of `deleteProjectGrant` for a grant whose removal moves nothing; the assignment rule
  as one pure function; ADR 0011's role sources.

## Decision

1. **Viewer is the lowest project role (D200).** Roles rank viewer, contributor, maintainer. A member holds the
   highest that three sources give: their role in the owning team (lead is maintainer, member is contributor, viewer
   is viewer), their project grant, and the project's visibility (everyone in the organization views an
   `organization` project). A grant never lowers a role. Admins hold every right; auditors keep viewer and journal
   rights everywhere (ADR 0011). `ProjectGrant.role`, `ProjectGrantPut.role` and the team roles (`TeamMember`,
   `TeamMemberPut`, `MemberTeam`, `Invitation.team_role`, `InvitationCreate.team_role`, the team view's rows) gain
   `viewer`. A team viewer sees the team's projects as a viewer and is never a lead, never takes team work
   (`takeInboxItem`), never receives the team's handoffs (`acceptHandoff`) and is never a distribution candidate; the
   team view lists them with a load of 0.
2. **A viewer reads, and every operation says so.** `x-baton-authorization` gains `viewer` on all 295 operations:
   `reads` (a viewer of the project gets the answer, filtered as for anyone), `refused` (403 `forbidden` for a member
   whose role in the project is viewer, and for their agents, since an agent never exceeds its person) or
   `unaffected` (the right does not come from a project role: public, admin, organization and self-service
   operations, and withdrawing, declining or releasing what the caller already holds or asked for). Writes,
   comments, claims, runs, lanes, results, lessons, requests, decisions and handoffs are `refused`. A viewer may watch
   an item (`watchItem`: being informed is following the work), check paths (`checkPaths`, never claiming), recall
   lessons and verify the journal or a plan's body. A viewer may start a session, which reads only: it holds no
   claims and starts no runs or lanes, and an edit intent from it answers as a refused claim does (deny where the
   policy enforces, warn where it advises), so a viewer's chat agent can read the board through `/mcp`. A viewer is
   never made responsible: the assignment rule answers 422 `validation` naming the person, as for an agent whose
   person may not work in the project. An import skips the records of projects the importer only views.
3. **A grant keeps its reason.** `ProjectGrant.reason` is the `AuthoredText` given with the latest `putProjectGrant`,
   null for a grant set before reasons were kept. It lives in `texts` (erased with the person's data) and
   `project_grants.reason_text_id` points at it.
4. **Revoking a grant hands its work over (D201).** `revokeProjectGrant`
   (`POST /v1/projects/{projectId}/grants/{memberId}:revoke`) takes a reason of 10 to 500 characters, `work_to`
   (an active person who may work in the project and not the member; the caller by default) and `keep_viewer`. When
   the member keeps no right to work in the project, their open work there moves as one handoff to `work_to`, exactly
   as a removal from a team does (D146, D190): their items with their locks, their claims and parked claims, their
   runs; the steps they hold in other people's runs are reassigned; their open take requests are withdrawn.
   `previewProjectGrantRevoke` (`GET …:revoke-preview`) lists that work as `WorkToHandOver`. `keep_viewer` leaves a
   viewer grant. A `putProjectGrant` to viewer that leaves the member no right to work moves the work the same way
   (`ProjectGrantPut.work_to`), and so does an `addTeamMember` that makes a member a team viewer
   (`TeamMemberPut.reason` and `work_to`). The revoke, and any grant change that moves work, are never made through
   a token an agent holds (403 `person-required`, ADR 0044 decision 7).
5. **`deleteProjectGrant` stays, for grants that move nothing.** When the deletion would leave open work with a
   member who can no longer work in the project, it answers 409 `work-in-flight` with that work in `blocking` (which
   gains `items` and `steps`) and changes nothing. A grant without open work, or a member who keeps a team role, is
   deleted as before.
6. **What the console reads of steps and changes.** `WorkUnit.number` is a step's number in its run (null for an
   item). `ChangelogEntry.change` is `ChangelogChange`: the entry's payload as `events.md` lists it, with `version`,
   `event`, `from` and `to` (states), `changed`, `via`, `over_capacity` and `wip` typed, and for an assignment
   `assignee_from` and `assignee_to` resolved at read time as `AssigneeRef`s the reader may see, the person first. The
   payload's raw member, team and agent ids stay as they are.
7. **An accepted handoff is an assignment path.** `item.assigned.via` and `step.assigned.via` gain `handoff`, with
   the `handoff` it came from; `project.grant_set` and `project.grant_removed` gain role `viewer`, `previous_role` and
   `handoff`; `team.*` gain role `viewer`.

> **Amended 2026-12-22 (the Security engineer's contract change 13).** A viewer is never accountable either: the
> assignment rule answers 422 `validation` naming the person when an item's or a step's accountable, a plan's
> default accountable or a distribution would be a viewer of the project, exactly as for the responsible. "The
> session carries the member's role" (Threats, `startSession`) means the session carries the member, and every
> operation from it reads the member's current role in the project: the role is never stored in the session or its
> token, so a grant lowered to viewer, or a viewer made a contributor, takes effect at the session's next call.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../architecture/diagrams/project-roles-dark.svg">
  <img src="../architecture/diagrams/project-roles-light.svg" alt="A member's role in a project is the highest that the owning team, their project grant and the project's visibility give; a viewer only reads. Revoking a grant, or lowering it to viewer, leaves a member who can no longer work in the project, so their open work moves as one handoff to the person named in work_to." width="100%">
</picture>

## Options considered

| Decision | Option | Trade-off | Verdict |
| --- | --- | --- | --- |
| Where a viewer stands | A. A `viewer` key (`reads`, `refused`, `unaffected`) on every `x-baton-authorization` | One value per operation, read by a test and by the permission evaluator; the prose roles stay, so the derived expressions do not move | **Chosen** |
| | B. Rewrite all 295 `roles` texts to name viewers | Prose a test cannot read; touches `public` and `admin`, from which the contract test derives expressions | Rejected |
| | C. One sentence in the contract's conventions | Short, but leaves each operation to the reader's guess, as today | Rejected: D200 asks every text to say it |
| A viewer's session | A. A read-only session | A chat agent reads through `/mcp`, which needs a session; nothing it does claims | **Chosen** |
| | B. No session for viewers | Simpler, but a viewer's chat agent cannot read at all | Rejected |
| Revoke | A. `revokeProjectGrant` with reason, `work_to` and `keep_viewer`; `deleteProjectGrant` kept for grants that move nothing | Backward compatible; work never moves without a reason, as D146 requires | **Chosen** (D201) |
| | B. `deleteProjectGrant` gains an optional body | DELETE bodies are poorly supported by proxies and clients; an old client still deletes with work left behind | Rejected |
| | C. `deleteProjectGrant` moves the work to the caller | No reason recorded and a silent change for v1 clients | Rejected |
| Lowering to viewer | A. `ProjectGrantPut.work_to` and `TeamMemberPut.work_to` move the work as the revoke does | One rule for every change that takes the right to work | **Chosen** |
| | B. Refuse a lowering with open work (409) | The person makes two calls, and the dialog cannot do it in one | Rejected |
| The revoke's answer | A. 204, as `removeTeamMember`; the journal names the handoff | Same shape as the removal | **Chosen** |
| | B. The handoff and the moved work | One more schema; the preview already lists the work | Rejected |
| `ChangelogEntry.change` | A. Typed common fields plus `assignee_from` and `assignee_to` resolved | The payload stays as recorded; names that no payload uses, so a transition's `from` and `to` keep meaning states | **Chosen** |
| | B. `to` and `from` as `AssigneeRef` for assignments | Same field names with two types, chosen by the entry type | Rejected |
| | C. One schema per entry type (`oneOf`) | Exact, but every new event type changes the union and the generated clients | Rejected |

## Threats

Modeled from the Security engineer's rules for ADR 0045 (rights, agents, personal data); his lane was closed, so the
tech lead routes these rows to his review before the release.

| Entry point | Threat (STRIDE) | Mitigation |
| --- | --- | --- |
| Every `refused` operation | Elevation: a viewer, or a viewer's agent, writes through an operation whose prose names no project role | The permission evaluator checks the operation's `viewer` value, not the prose; a contract test asserts every operation has one; a test per `refused` operation calls it as a viewer and expects 403 |
| `startSession` and hook events | Elevation: a viewer's session claims or starts work | The session carries the member's role; claims, lanes and runs from it answer 403; edit intents answer as a refused claim |
| `putProjectGrant`, `addTeamMember` | Elevation: an agent lowers a colleague to viewer to take their work | Any change that moves work answers 403 `person-required` through a token an agent holds |
| `revokeProjectGrant` | Repudiation and lost work | A reason of 10 to 500 characters, kept in `texts`; the work moves as one journaled handoff naming the receiver |
| `revokeProjectGrant.work_to` | Tampering: work handed to someone who cannot do it, or back to the member | `work_to` must be an active person who may work in the project, not the member (422 `validation`) |
| `deleteProjectGrant` | Lost work: an old client removes a grant and leaves work with nobody able to do it | 409 `work-in-flight` with the work in `blocking` |
| `previewProjectGrantRevoke` | Information disclosure: another person's open work | Maintainers and admins only; viewers `refused` |
| `ProjectGrant.reason` | Information disclosure: a reason that names a person | Free text in `texts`, shown as `AuthoredText` to members who may see the project, erased with its author's data |
| `ChangelogChange.assignee_*` | Information disclosure: a former assignee the reader may not see | Resolved at read time as the reader may see them (`former`, ADR 0025), as every `AssigneeRef` |

## Consequences

- The Members tab shows Viewer, the grant's reason in its From column, and a revoke that hands the work over in one
  call; a lowering to viewer does the same.
- A person can follow a team-only project without being able to change it, and their agent can read it through
  chat.
- Every operation now states where a viewer stands, and the evaluator reads that value; adding an operation means
  choosing it.
- Old clients keep `deleteProjectGrant` for grants that move nothing; for the rest they get a 409 that names the work
  instead of leaving it with someone who cannot do it.
- The Changes tab reads typed fields instead of guessing; the payload stays as the journal recorded it.
- To revisit: viewers commenting (D200 says nowhere for v1); a viewer requesting access from the project page.

## Plan of work

| Owner | Work | Contract |
| --- | --- | --- |
| Senior engineer (Neo) | Portfolio: `ProjectGrant.reason`, `viewer` grants, `revokeProjectGrant` and its preview (reusing the removal handover), `deleteProjectGrant`'s 409 with `blocking.items` and `steps`, `putProjectGrant`'s lowering with `work_to`; the effective role as the highest of the three sources; work: viewers `refused` on writes and never responsible (422), `WorkUnit.number`, `ChangelogChange` with `assignee_from` and `assignee_to` resolved as of the read | openapi.yaml, events.md |
| Backend engineer (Tank) | `via: handoff` with `handoff` on `item.assigned` and `step.assigned`; the revoke's handover through the same path as the removal's; a viewer's session (no claims, lanes or runs; edit intents answer as refused claims); `addTeamMember` to viewer with `reason` and `work_to`; team viewers never take team work or receive team handoffs | openapi.yaml, events.md, hooks.md |
| Database engineer (Dozer) | A revision: `project_grants.role` and `team_members.role` allow `viewer`; `project_grants.reason_text_id` | data-model.md |
| Security engineer (The Keymaker) | The permission evaluator's role order and the `viewer` value per operation, with the contract test; review the threat rows | openapi.yaml, this record |
| Frontend engineer (Trinity) | Regenerate the API types; the Members tab's Viewer, From with the reason, the revoke dialog (preview, reason, who takes the work, keep as viewer); step tiles from `WorkUnit.number`; the Changes tab from `ChangelogChange` | openapi.yaml |
