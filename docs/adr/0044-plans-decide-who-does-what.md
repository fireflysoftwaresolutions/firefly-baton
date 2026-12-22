# ADR 0044: Plans decide who does what: one assignment rule, RACI roles, previewed distribution, take requests

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** Software architect (The Architect), with the Security engineer (The Keymaker) on authorization,
  agents' rights and personal data; approval: the tech lead (Morpheus). Asked by the developer through the tech lead
  ("the plans decide who does what, change who does what, distribute the tasks, and let people request them;
  identify people and agents"), the Business analyst's requirements v11 (OQ-85 to OQ-91, OQ-95, OQ-98, OQ-102) and
  the Product owner's review 5 (H1 to H6)
- **Applies:** D137, D138, D139, D147, D149 (as the Product owner's review 5 changed it), D151, D158, D159, R24.1,
  R24.2, R26.8 to R26.11, R28.10 to R28.13, R37.1, R46.5 to R46.8, R54, R55, R56; review 5 H1 to H4 and H6
- **Amends:** [ADR 0034](0034-playbooks-and-procedures.md) (who reassigns a step),
  [ADR 0040](0040-non-file-claims-in-chat-sessions.md) (a session's place)
- **Related:** [ADR 0045](0045-work-board-projects-and-teams.md) (the board, projects, teams, capacity and
  availability)

## Context

Until now a plan is a versioned text. Nothing in the contract says who answers for work: `Plan` has no owner, a
work item points at a plan only through a loose `ItemLink` of kind `plan`, a run ties to a plan only through its
item, and items and steps have one `assignee` and nothing else. The developer wants plans to decide who does what,
change it, distribute it and let people ask for it. Requirements v11 add the rules (R26.8 to R26.11, R54 to R56) and
nineteen gaps for the architect (OQ-85 to OQ-103). This record takes the ones about who does what; ADR 0045 takes the
board, projects and teams.

What the contract had wrong or missing, with the evidence:

- **No owner, no work, no roles (OQ-85).** `Plan` has no owner; `WorkItem` no plan; `Run` only `item`; `Step` only
  `assignee`; no accountable, consulted or informed anywhere.
- **An agent without its person (OQ-86).** `AgentRef` is id, host kind and label; a card or a claim naming an agent
  cannot name its person without a second read, and `SessionRef` has no surface (R46.5).
- **Three assignee shapes (OQ-87).** Items take a member, a team or an agent; steps a member, an agent or a lane;
  `ItemDelegate.to` only a member. R37.1 and R54.1 allow a team on steps and every kind in delegation.
- **A lock that only code renews (OQ-88).** P4 in claims.md renews a work item lock only through work on its linked
  branch, so research, writing and data items fall back to ready while they are worked: code first, against
  AGENTS.md.
- **Agents with every right of their member (OQ-89).** A coding agent could reassign a colleague's work or apply a
  distribution with no person involved, the risk ADR 0043 closed for approvals.
- **`reassignStep` and `updateStep` (OQ-90, OQ-91).** The reassign rights differ from R54.4, and `StepUpdate.why`
  is optional when it replaces a responsible.
- **No take request (OQ-98)** among the request kinds, and **`takeInboxItem` (OQ-102)** only for the member, not
  for an agent taking a team's work for itself or its person.
- **A session's place is a branch (the fourth pass of contract gaps).** `Session.branch` and `SessionLogLine.branch`
  name the place of every session as a git branch; a researcher's Cowork session has no branch, only a source and a
  part of it.

**Forces.**

- Requirements: R54.1 (at most one responsible: a person, a team until someone takes it, an agent with its person,
  or for a step a lane), R54.2 (exactly one accountable person per step, at most one per item; consulted up to 20,
  informed up to 50; an item's informed are its watchers), R54.4 to R54.7 (who changes what; a reason when someone
  is replaced; work in progress changes hands only by handing it over), R55 (three ways to distribute, always
  previewed, deterministic, applied only as previewed, 412 with a fresh preview), R56 (take at once or ask; one
  decider chain; limits), R46.7 (an agent changes only its own runs and its person's own work), R24.2 (a lock renews
  through any work on the item).
- Constraints: v1 additive (ADR 0014): new operations, optional fields, enum values, problem types; one operation
  has one scope list (`@pre_authorize` is derived from it); every tracked change has its journal entry in the same
  transaction (ADR 0036); deterministic answers, sorted lists with the id last, no language model in a decision
  (ADR 0035); free text in `texts`, never in a payload (ADR 0016); no token an agent holds carries `admin`
  (ADR 0024).
- Quality attributes: one rule for every path that changes who does what (the API, the CLI, MCP, the board, a
  distribution, a take), so a path cannot be more permissive than another; deny by default for agents; the same
  answer for the same data at the same journal position; general purpose, never code first.
- Must not change: the work item and step state machines, the lock as a member-bound claim, the request states of
  R37.2, approvals following the step's definition and never the RACI roles (R54.3), the inbox model.

## Decision

1. **A plan holds its work (D137, OQ-85).** `work_items.plan_id` and `progress_runs.plan_id` name the one plan an
   item or a run belongs to; there is no join table and no `ItemLink` for it (a `plan` link stays a reference to
   read, not membership). A plan of kind plan, spec, spike or bug fix has an `owner` (its creator, or the member for
   whom an agent created it) and settings: `open_to_take`, `default_accountable` and `milestone`, versioned apart
   from the body (`Plan.settings.version`), so a settings change never touches the body's version or its approval
   (R26.9). Operations: `getPlanWork` (Who does what, JSON or Markdown, `as_of`), `addPlanWork` and
   `removePlanWork` (a reason of 10 to 500 characters; adding an item that is in another plan moves it),
   `updatePlanSettings` (a new owner needs a reason). ADR and doc plans take no work (422). `supersedePlan` moves the
   open items and the running and blocked runs to the superseding plan with its reason. A run joins the plan of its
   item at its start; `RunStart.plan` and `PlaybookStart.plan` name one for a run without an item, which needs the
   plan's owner, a maintainer or an admin.
2. **One shape for who holds a role (OQ-87).** `AssigneeRef` in answers: `kind` (person, team, agent, lane), the
   person (`member`, also set for an agent and a lane: the agent's person), `team`, `agent`, `lane`. `AssigneeWrite`
   in requests: exactly one of `member`, `team`, `agent`, `lane`. `WorkItem.assignee` and `Step.assignee` gain
   `kind` (and `team` on steps) in place; `ItemDelegate.to` and `StepReassign` take a team or an agent too.
3. **RACI roles on items and steps (D138, D147, OQ-95).** `WorkItem` and `Step` gain `accountable` (a `MemberRef`),
   `consulted` and `informed` (lists of `AssigneeRef`, without lanes). An accountable that is a team or an agent
   answers 422 `validation` with "The accountable is one person." A step's accountable defaults to its plan's default
   accountable, else to the run's owner; steps and items from before this change read as R54.10 says. An item's
   informed are its watchers: `watchItem` and `unwatchItem` add and remove the caller as informed, and the
   `watchers` table becomes `work_item_roles` rows. devkit's crew roles map as R28.13 says: no step has an agent or
   a lane as accountable; a crew member accountable for a kind of work becomes the responsible of the review step.
   The roster and routing stay in devkit (D14).
4. **One assignment rule, one operation per unit.** `assignItem` (`POST /v1/items/{itemId}:assign`) and
   `assignStep` (`POST /v1/runs/{runId}/steps/{stepId}:assign`) change any role with one `AssignmentChange`:
   `responsible` (an `AssigneeWrite` or `null`), `accountable`, `consulted_add`, `consulted_remove`,
   `informed_add`, `informed_remove`, `reason`, `base_version`. Every other path runs the same rule: the assignee
   fields of `updateItem`, `updateStep` and `addSteps` (kept, now marked deprecated for updates), `delegateItem`,
   `reassignStep`, `takeInboxItem`, a take, a board move between lanes and a distribution. The rule is a pure
   function in `shared.kernel.assignment` (who may change which role of which unit, R54.4 and R46.7), so work and
   execution call the same code; the answer is an `AssignmentResult` with the unit and its `warnings` (over
   capacity, R59.5). Replacing a responsible or an accountable needs a reason of 10 to 500 characters (422
   `reason-required`), on every path (OQ-91). An item under another member's lock, or a step a live session runs,
   answers 409 `work-in-progress` naming the holder or the session and the handoff that moves it (R54.7). An agent
   whose person may not work in the project answers 422 `validation` naming the person; an agent without the
   capability the unit names answers 422 `capability-missing`, and a person may be assigned any work. Items gain
   `capability` for that (R46.2).
   **Hand back (D159, H2).** The responsible sets their own work back to unassigned with `responsible: null` and a
   reason of 10 to 500 characters; whoever assigned it, the accountable and the informed are told, and an item under
   the responsible's own lock has it released as a delegation does (R24.5). No assignment waits for the assignee's
   acceptance.
5. **Who reassigns a step (OQ-90).** `reassignStep`, `updateStep` and `assignStep` follow R54.4: the run's owner,
   the plan's owner, the step's accountable, a maintainer or an admin; the responsible for their own work; an agent
   as decision 7 says. This replaces ADR 0034's "a live session of the step's assignee" for reassignment; resumption
   keeps it.
6. **Distribution is a deterministic read, then an apply of exactly that read (R55).** `previewDistribution`
   (`GET /v1/plans/{planId}/distribution?by=capability,load&reassign_not_started=…`) changes nothing and stores
   nothing: it answers each unit's current and proposed responsible with the reason in fixed words ("has research;
   free capacity 3"), the units it
   leaves alone with why, the candidates of each unit, and a `basis` (`position`, `by`, `reassign_not_started` and
   `inputs_sha256`, the SHA-256 of the RFC 8785 form of every input it read: units with their state, responsible and
   version; candidates with capacity, load and away periods). `applyDistribution` (`POST`) sends the basis, the
   `changes` the person confirms (a proposal or an override for each unit they keep) and a reason of 10 to 500
   characters. baton recomputes the inputs now: when their digest differs from the basis, the apply answers 412
   `stale-version` with a fresh `preview` and the `differences` in words ("Ana Ruiz · Claude Cowork agent: capacity
   4 → 1"), and nothing changes (R55.4); baton reads the old inputs as of `basis.position` to name the differences
   (ADR 0036). By capability, the candidates of a unit that names a capability are the people and the agents who
   list it (D158, H1: people list capabilities too, ADR 0045); free capacity orders them as R55.3 says, and an agent
   is a candidate only while both it and its person have free capacity, the lower of the two counting (H4). When
   they agree, the changes apply as one change set `dst_…` in one transaction, each a journal entry
   that names it, then one `distribution.applied` entry; each person whose work changed gets one inbox entry. Load
   counts only projects the previewing person may see, so a preview reveals nothing the person may not read, and the
   apply recomputes for the same person (EC-110, with the Security engineer). A preview covers at most 500 units in
   the plan's rank order and says how many remain. The same apply with the same idempotency key answers the first
   answer.
7. **What an agent does alone, and `person-required` (D151, OQ-89).** A caller acting through a token an agent holds
   (a session token, a connector token, a delegated or service token acting for a member) may, on its own: take or
   ask to take work for itself or its person; assign and reassign the steps of a run its own session owns; move work
   between its person and that person's agents; change the state, rank and lane of work assigned to itself, its
   person, one of its person's agents, a team of its person, or nobody; create plans its person owns; preview any
   distribution. Every other change to another person's work answers 403 `person-required`, whose `how` names the
   console page and the CLI command the person uses (the console, or the CLI outside an agent session with the
   device token). The one exception is a destructive MCP tool the host confirms with the person, honored only from
   the person's own chat or Cowork session, as `baton_step_approve` is (ADR 0043, H6): `baton_distribute_apply`
   (apply a previewed distribution), `baton_take_answer` (accept or decline a take request) and `baton_assign` (an
   assignment or RACI change of another person's work); from any other session they answer 409
   `session-not-eligible`. Project, milestone, team, limit, owner, capacity, capability and away writes have no
   agent path at all (ADR 0045); an agent never sets its own capacity (F11). Whatever an agent changes on its
   person's work is journaled with both in the attribution chain: the person as member, the agent beside them.
8. **Take requests are requests of kind `take` (D139, OQ-98, OQ-102).** `takeItem`
   (`POST /v1/items/{itemId}:take`) and `takeStep` (`POST /v1/runs/{runId}/steps/{stepId}:take`) take at once what
   R56.1 allows (an unassigned item in no plan, the unassigned work of a plan open to take) and otherwise open a
   `Request` of kind `take`, answering `TakeResult` with `outcome` `taken` or `requested`. baton chooses the decider:
   the work's accountable, else the plan's owner, else a maintainer of the project (the first in member id order who
   is neither away nor without a role; any maintainer may answer), and passes an open request on when its decider
   goes away or loses the role (`request.passed`). The decider accepts with `answerRequest` (`accept: true`), which
   assigns through decision 4 with the request as its reason and withdraws the unit's other open take requests;
   declines with `declineRequest` and a reason of 10 to 500 characters. Work under another member's lock, or a step a
   live session runs, answers 409 `work-in-progress` and opens nothing. At most one open take request per requester
   and unit, 10 per person and 3 per agent in a project: 429 `rate-limited` naming the open ones in
   `open_requests`. The two limits and the distribution's 500 units are organization settings with these defaults
   (`Organization.work_limits`, admins), not constants. `takeInboxItem` lets an agent take a team's work for itself or its person (`TakeInboxItem.for`).
9. **A person and their agent, everywhere (R46.5, R46.6, OQ-86).** `AgentRef` gains `member` (the agent's person)
   and `service_account` (the integrating system of a service account's agent), so every record that names an agent
   names its person in the same read. `SessionRef` and `Attribution` gain `surface` (the surface names of R38 and
   R12.1; `console` and `cli` for sessionless writes). An erased member reads `former member` through
   `MemberRef.former`.
10. **A lock renews through any work on the item, and through its holder's actions (D149 as changed, H3, OQ-88).**
    P4 renews a member-bound work item lock after a heartbeat or call of a live session of the holder in the item's
    project when the session runs an activity in the item, runs a step of the item's run, holds a claim linked to
    the item or to one of its activities, or, when the work is code, its place is the linked branch. Any action of
    the holder on the item renews it too, with or without a session: a comment, a state change, a result or check, a
    claim on one of its parts, or a save that `baton watch` records in a source part linked to the item.
    `claim.renewed` names the cause (`lock_cause`: activity, step, claim, branch, action, watch). One hour before a
    lock would expire, the holder gets one inbox notice of kind `lock_expiring` with a renew action:
    `renewItemLock` (`POST /v1/items/{itemId}/lock:renew`), from the console, `baton task renew` or a chat. Nothing
    else renews a lock, whatever the item's kind.
11. **A session's place is a source and a part of it.** `WorkPlace` is a source (`src_` id, kind, name) and a part
    of it (`kind`: folder, document, section, dataset, partition, path, branch, or other; a `label`), either of
    them `null`. `Session.place`, `SessionLogLine.place`, `SessionStartRequest.place`, `Heartbeat.place` and
    `SessionLogWrite.place` carry it; `branch` stays on those schemas, deprecated, as the place's part when it is a
    git branch. `session.place_changed` journals a change; `session.branch_changed` stays for git sessions. Other
    fields that name a branch, a path or a commit are only about code and stay as they are: a claim's branch scope,
    a lock's linked branch, a commit result's details, the git and hook events.
12. **Nothing about who does what is buffered (R54.9).** Assignments, take requests and their answers,
    distributions and board moves are never written to the outage buffer: unreachable, the CLI and hooks answer
    exit 5 and print "baton is unreachable; nothing changed." hooks.md lists them beside the commands.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../architecture/diagrams/distribution-dark.svg">
  <img src="../architecture/diagrams/distribution-light.svg" alt="A plan's owner previews a distribution, which reads stored data at one journal position and answers proposals with a digest of their inputs; the apply sends that basis back, and baton applies the changes as one change set only when the inputs it reads now have the same digest, else it answers 412 with a fresh preview and the differences." width="100%">
</picture>

## Options considered

| Decision | Option | Trade-off | Verdict |
| --- | --- | --- | --- |
| Plan membership | A. `plan_id` on items and runs | At most one plan by construction; one index serves Who does what and the plan's board | **Chosen** |
| | B. A `plan_units` join table | Many plans per unit, which R26.9 forbids, so a unique constraint undoes its only gain | Rejected |
| | C. `ItemLink` kind `plan` | Already exists, but a free text reference with no owner, no integrity and no runs | Rejected |
| Consulted and informed | A. `work_item_roles` and `run_step_roles` with real foreign keys; watchers become informed rows | One read for every role; watching and informing cannot disagree | **Chosen** |
| | B. Keep `watchers` and add a table for the rest | Two places for the informed of an item | Rejected |
| | C. One polymorphic `unit_roles` table | Fewer tables, but no foreign keys (the data model's reference rule) | Rejected |
| The assignment rule | A. A pure rule in the shared kernel, called by every path | One place to test R54.4 and R46.7; work and execution share it without depending on each other | **Chosen** |
| | B. Each operation checks its own rights | Five paths that drift; the board or a distribution ends up more permissive | Rejected |
| | C. A work service that execution calls | A dependency from execution to work for every step change | Rejected |
| Distribution | A. A deterministic GET preview with an inputs digest; the apply recomputes and compares | No stored state; any agent may preview with a read; differences come from `as_of`; the requirement's determinism does the work | **Chosen** |
| | B. A stored preview record, applied by id | Easy to diff, but a table of throwaway rows that agents could fill, and a second source of truth for the proposals | Rejected |
| | C. Apply without a preview | Breaks R55.2's "always previewed" | Rejected |
| Load in a preview | A. Only projects the previewing person may see | Reveals nothing hidden (EC-110); two readers may get two previews of the same plan | **Chosen**, with the Security engineer |
| | B. Every project | One preview for everyone, but "free capacity 3" exposes work in team-visible projects | Rejected |
| An agent's free capacity | A. The lower of the agent's and its person's (H4) | The person answers for every unit their agents take; three agents never put 9 units behind a capacity of 4 | **Chosen** |
| | B. The agent's own only | Simpler, but overloads the person | Rejected by H4 |
| Declining an assignment | A. Hand back to unassigned with a reason (D159) | One transition; the unit is open to take again | **Chosen** |
| | B. Assignments wait for acceptance | A second request kind, and work stalls on every assignment | Rejected by D159 |
| Lock renewal | A. Live sessions' work on the item, the holder's own actions, and a notice an hour before expiry (D149 as changed) | People who draft without an agent session keep their lock | **Chosen** |
| | B. Live sessions only (D149 as first taken) | A writer's card falls back to Ready every night | Rejected by review 5 |
| Take requests | A. A `Request` of kind `take`, opened by `takeItem` and `takeStep` | One inbox, R37.2's states, `answerRequest` and `declineRequest` as they are | **Chosen** |
| | B. A `take_requests` resource | Its own states and endpoints, duplicating the request model | Rejected |
| | C. `createRequest` with kind `take` | The requester would choose the decider, which R56.3 gives to baton | Rejected |
| Agents' rights | A. 403 `person-required` with how the person acts, plus host-confirmed chat tools | Agents keep their own work fast; other people's work needs the person; chat users confirm in the host | **Chosen** (D151) |
| | B. Agents keep their member's rights | The risk ADR 0043 closed for approvals | Rejected by D151 |
| | C. No chat path at all | Safest, but a lead who plans in Claude Desktop could never apply a distribution there (AC-301) | Rejected |
| A session's place | A. `WorkPlace`: a source and a part, `branch` kept as the git case | General purpose; old clients keep working | **Chosen** |
| | B. Rename `branch` to `place` | Breaks v1 clients | Rejected |

## Threats

Modeled with the Security engineer's rules (2026-12-21); the Security engineer had no live lane, so the tech lead
confirmed the eleven authorization items (M846), adding the attribution of an agent's changes and the limits as
settings. The security review step re-reads this record before the release.

| Entry point | Threat (STRIDE) | Mitigation |
| --- | --- | --- |
| `assignItem`, `assignStep`, `updateItem`, `updateStep`, `delegateItem`, `reassignStep` | Elevation: a prompt-injected coding agent reassigns a colleague's work or makes itself accountable | One rule for every path; agents limited to their own runs and their person's work; 403 `person-required` |
| `baton_assign`, `baton_distribute_apply`, `baton_take_answer` | Elevation through the chat path | Destructive, so the host asks the person; only the person's own chat or Cowork session; 409 `session-not-eligible` elsewhere |
| `applyDistribution` | Tampering: an apply that differs from what the person saw, or a replayed apply | The basis digest must match the inputs now (412 with a fresh preview); changes limited to the previewed units and eligible holders; idempotency key |
| `previewDistribution` | Information disclosure: load and away dates of people in projects the reader may not see | Load from visible projects only; away dates only to people who share a team or a project (ADR 0045) |
| `previewDistribution` | Denial of service: repeated previews of large plans | A read with no stored state, at most 500 units, the read rate limits |
| `takeItem`, `takeStep` | Denial of service: flooding a decider's inbox | One open request per requester and unit, 10 per person and 3 per agent per project (429) |
| `takeItem`, `takeStep` | Spoofing: an agent asks for another person's work in its person's name | Asking for work assigned to another person needs the person (403 `person-required`) |
| `answerRequest` on a take | Elevation: a requester accepts their own request, or a stale decider answers | Only the current decider (the chain is recomputed at answer time); a passed-on request answers 409 to the old decider |
| `addPlanWork`, `removePlanWork`, `updatePlanSettings` | Tampering: moving work into a plan to take it over | The plan's owner, a maintainer or an admin; a reason; journaled with the plan the work came from |
| `takeInboxItem` | Spoofing: an agent takes a team's work for someone else | For itself or its own person only; its person must be in the team |
| Lock renewal | Elevation: a session keeps someone else's lock alive | Only the holder's live sessions and the holder's own actions on the item; database time |
| `updateAgent.capacity`, people's capabilities | Elevation: an agent raises its own capacity or lists a capability so distributions route more work to it | Set by the person only (F11, D158); session and connector tokens answer 403 `person-required` |
| Assignment entries | Repudiation | Every change journaled with the previous and new holder, each person with their agent, the reason in `texts`, the chain and the distribution or request |
| Inbox and notices | Information disclosure: free text in a notice | Summaries are fixed words and ids (`sanitize_inline`); reasons and notes reach readers through `frame()` |

## Consequences

- Plans become the place where work is organized: the console's Who does what, `baton plan work` and
  `baton_plan_work` read the same answer.
- Every path that changes who does what is refused for the same reason; a test of the rule covers them all.
- Agents work faster on their own runs and their person's work, and ask their person for the rest; chat users
  confirm three tools in the host.
- Distribution needs no table; its preview costs one read and its apply two (now, and the inputs at the basis
  position), bounded by 500 units.
- The server's contract test sees new operations and widened rights: `reassignStep`, `updateStep` and
  `takeInboxItem` change their roles text, none their scopes.
- `baton_protocol.problems` gains `person-required`, `work-in-progress`, `work-in-flight` and `last-lead` (this ADR
  and ADR 0045); its test fails until the Backend engineer adds them.
- To revisit: weighted capacity (estimates instead of unit counts) if leads ask for it; a stored distribution
  history view if auditors need more than the journal's change sets.

## Plan of work

| Owner | Work | Contract |
| --- | --- | --- |
| Senior engineer (Neo) | Hand back; `renewItemLock` and the `lock_expiring` notice; plan owner, settings and work (`getPlanWork`, `addPlanWork`, `removePlanWork`, `updatePlanSettings`, supersede moves); `assignItem`, the RACI roles of items, watchers as informed; `previewDistribution`, `applyDistribution`; `takeItem` and the take requests (decider chain, pass-on, limits, accept and decline through the inbox); `takeInboxItem` for agents | openapi.yaml, events.md |
| Backend engineer (Tank) | `shared.kernel.assignment` (the one rule and `person-required`); `assignStep`, `takeStep`, the RACI roles of steps, `reassignStep` and `updateStep` rights; `AgentRef.member`, `SessionRef.surface`, `Attribution.surface`; `WorkPlace` on sessions and the log; lock renewal by any work (claims.md P4); the four problem types in `baton_protocol.problems` | openapi.yaml, events.md, claims.md |
| Database engineer (Dozer) | `plan_id` on items and runs, plan owner and settings, `work_item_roles` and `run_step_roles` (watchers copied, then dropped), `run_steps.assignee_team_id` and `accountable_member_id`, `work_items.accountable_member_id` and `capability`, take requests on `requests`, session places, the indexes | data-model.md |
| AI engineer (Rama-Kandra) | `baton_plan_work`, `baton_assignments`, `baton_take`, `baton_take_answer`, `baton_assign`, `baton_distribute`, `baton_distribute_apply`; `person-required` answers rendered with `how` | mcp-tools.json |
| DevEx engineer (Kid) | `baton plan work`, `add`, `remove`, `set` and `distribute`; `baton work assign`, `mine`, `take`, `answer` and `requests`; `baton task renew`; exit 5 with nothing buffered | hooks.md |
| Frontend engineer (Trinity) | Who does what with distribution and take requests; RACI editing; the person first on every agent record | openapi.yaml |
| Security engineer (The Keymaker) | Review of the rule's tests (agents, chat tools); the processing notice for load and away periods (NFR-11) | this ADR |

> **Amended by [ADR 0047](0047-places-person-confirmations-and-chain-breaks.md)** (2026-12-21): decision 7's "the CLI outside an agent session with the device token" needs a person confirmation the person approves in the console for every write a token an agent holds could not make (D169), and at `/mcp` a device token never counts as the person for such a write; decision 11's place is also `baton_session`'s input, and every git field says it is git only.
>
> **Amended by [ADR 0048](0048-viewers-and-revoking-a-grant.md)** (2026-12-22): decision 4's rule never makes a viewer of the project responsible or accountable (422 `validation` naming the person) and takes `via: handoff` for the responsible an accepted handoff sets; decision 7 also covers a change of rights that moves another person's work (a grant lowered to viewer, a revoke, a team member made a viewer): never through a token an agent holds (`person-required`). A viewer's agent reads only.
