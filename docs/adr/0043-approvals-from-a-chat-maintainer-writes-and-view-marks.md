# ADR 0043: Step approvals from a chat through a confirmed tool, maintainer writes in the console, view marks

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** Software architect (The Architect), with the Security engineer (The Keymaker) on authorization and
  the chat path; approval: the tech lead (Morpheus). Asked by the Senior engineer (Neo), the Backend engineer (Tank),
  the Database engineer (Dozer), the Security engineer and the Business analyst's requirements v10 (OQ-70 to OQ-84)
- **Applies:** D119, D120 to D124, D127, D128, R33.6, R35.8, R37.7, R37.9 to R37.13, R46.1, R48.4
- **Amends:** [ADR 0042](0042-role-scoped-writes-self-service-and-version-usage.md) (decisions 1, 8 and 10)

## Context

The second pass over the contracts found gaps the builders could not implement as written:

- `putProjectPolicy` requires the `admin` scope while naming maintainers, so a maintainer who is not an admin can
  never change their project's policy. D119 decides: maintainers, from the console with a fresh sign-in, never
  with an agent's token.
- Fifteen mutating operations inherit the top-level security, which names the console session without the CSRF
  header. The filter already checks every mutating call, so the contract and the generated clients disagree with
  the server.
- An accept whose claims all park reaches no session, yet `run.carried.to_session` is a required id.
- `dismissHandoff` sets `dismissed_at`, but neither the operation nor events.md says whether it is journaled, and
  `handoffs` is a tracked table, whose changes need a journal position.
- The Database engineer's revisions 0014 to 0021 changed the schema while building; data-model.md must say what
  the migrations do, line for line.
- `approveResult` and `rejectResult` answer 412 `stale-version` for a stale `covers_version`, but list no 412.
- Requirements v10 (OQ-70 to OQ-84): an agent answers a person's approval through `baton_answer` (OQ-70); the
  roles of a step approver (OQ-71); a step that requires no check has no evidence to name (OQ-73, D124); an
  approval with no text (OQ-76); a read-only token sets an agent's capabilities (OQ-77); an agent publishes a
  project playbook with a `work` token (OQ-78); whether the last approval closes the step (OQ-80); what a chat
  agent can see before it approves (OQ-81); corpus entries through MCP (OQ-82); an approver who loses the role
  (OQ-83); and the built-in playbooks whose requester performs and approves the same step (OQ-84, D127).
- The Security engineer's review of the chat path: `baton_answer` is not destructive, so a host never asks before
  it runs, and a prompt-injected chat agent could approve a step by itself.

**Forces.** Requirements: D119, D122 to D124, D127, R33.6 (the producer never approves), R37.7 (a person's
approval only by that person), R37.9 to R37.13. Constraints: no token an agent holds carries `admin` (ADR 0024);
one operation has one scope list, from which `@pre_authorize` is derived; v1 stays additive (ADR 0014; payload
types change in place only before any entry exists, as the threat model review did); every tracked change has its
journal entry (ADR 0036). Quality attributes: deny by default, least privilege for agents, a person's approval
confirmed by a person. Must not change: the step-up rule, the journal's content rules, the run's pinned version,
and the inbox and request model of ADR 0042.

## Decision

1. **Project policy (D119).** `putProjectPolicy` takes scopes `[read]`; an admin needs the admin scope, and a
   maintainer of the project writes from the console session with a sign-in under 15 minutes old (403
   `recent-sign-in-required` otherwise), never with a token an agent holds. `Me.principal.recent_sign_in_until`
   (console only, `signed_in_at` plus 15 minutes for every member) lets the console ask for step-up before the
   dialog, as `admin_until` does for admins.
2. **Project playbooks in the console (OQ-78).** `publishSchemaVersion` and `withdrawSchemaVersion` accept a project
   playbook from a maintainer of the project in the console session only, the team lead pattern of ADR 0042
   decision 1, with a sign-in under 15 minutes old (403 `recent-sign-in-required` otherwise), as for project policy
   in decision 1 (D128, changed on the Product owner's review 4). Organization definitions keep the admin scope
   (D116).
3. **An agent's capabilities need `work` (OQ-77).** `updateAgent` takes scopes `[work]`, as `baton_agent_set` does.
   The agent's member changes any of their agents from the console or the device CLI; a session or connector token
   changes only its own calling agent.
4. **The CSRF header is named where it is checked.** The fifteen mutating operations that inherited the top-level
   security name `consoleCsrf` with the console session, as every other write does: `consoleLogout`,
   `heartbeatSession`, `replaySession`, `checkPaths`, `recallLessons`, `verifyJournal`, `validateAgainstSchema`,
   `postCheckpoint`, `resumeStep`, `postActivityCheckpoint`, `recordFinding`, `addCorpusEntry`,
   `removeCorpusEntry`, `reportDocumentAlias`, `verifyState`. The server already refuses them without it.
5. **Step approvals from a chat go through a confirmed tool (OQ-70, D122, the Security engineer).** A new MCP tool
   `baton_step_approve` (`destructiveHint: true`, scope `baton.inbox`, operation `answerRequest`) approves or
   rejects a run step's approval request. Its answer counts as the approver's from the approver's own chat or Cowork
   session, with the agent and surface in `answered_by`; any other caller, a coding session local or cloud
   included, answers 409 `session-not-eligible` and nothing changes. `baton_answer` answers a step approval request
   with `confirmation-required` and changes nothing. In the console the approver answers in the inbox; the MCP App
   board still has no Approve button (D117).
6. **Who approves a step (OQ-71, OQ-84, D127).** The members its approvals name: the holders of that project role
   on the run's project, or the member who started the run for `requester`, contributors included. Never a member
   on whose behalf the results or checks the step approves were produced, nor their producing session (R33.6, 409
   `self-approval`). An approval step's own assignee may approve it, so the requester who performs the built-in
   market research and data analysis playbooks' approval step approves it. This replaces ADR 0042 decision 10's
   rule that never asked the step's assignee.
7. **Evidence of a step without checks (OQ-73, D124).** `ApprovalCreate.evidence`, `RequestAnswer.evidence` and
   `Approval.evidence` take result ids (`res_`) beside check ids (`chk_`): the checks when the step requires any,
   else the results the step produced; one kind per approval (422 `validation` otherwise). `approvals` gains
   `evidence_result_ids` and a check that only one list is filled; `approval.recorded` gains `evidence_kind`.
8. **Text of an answer (OQ-76).** `RequestAnswer.text` is optional: required for a question, a review, or a handoff
   answer (422 `validation`), optional when approving, and the reason when rejecting, 10 to 2,000 characters for a
   run step (422 `reason-required`). `baton_step_approve.text` is at most 2,000 characters.
9. **What an approval does (OQ-80, OQ-83, D121, D123).** The last approval a step needs closes it with the outcome
   approved, and the run follows that transition in the same transaction; a rejection closes it with the outcome
   its definition gives a rejection. Once the step has its approvals or leaves running, and whenever an approver no
   longer holds the role, baton withdraws the open requests (`request.withdrawn.reason`); an answer to a withdrawn
   request answers 409 `transition-not-allowed`. A step approval request past its due time stays open while the
   step runs (D123). When no member may approve, `Step.needs` names the role and says no member can now (D121).
10. **What a chat agent reads before it approves (OQ-81).** `Step.marks` lists the marks of the results the step
    uses and produced, computed at read time, so `baton_run` shows what the console's approval shows. A request
    baton opens itself names the run's owner in `Request.from`, with trust `system`.
11. **Corpus entries through MCP (OQ-82).** Enough for v1: a chat agent adds entries with `baton_corpus_add`; listing
    and removing stay in the CLI (`baton corpus ls|remove`) and the console. `baton_search` does not cover corpus
    entries, and no tool is added.
12. **A handed-off run that reaches no session.** `run.carried.to_session` is `null` with `via: handoff` when the
    accept gave no session, as when every claim parked; the run has no session until the receiver's next session
    carries it with `carryRun` (`via: session`). On a split accept (D96) the run goes to the session that got the
    session-bound claims, and `handoff.accepted.session` is set beside `parked_claims`.
13. **View marks are not journaled.** `dismissHandoff` is a receiver-only mark (`dismissed_at`), like
    `markInboxDone`: no journal entry, no version change; `handoffs.dismissed_at` is an excluded column of the
    handoff's history, and an update of excluded columns only needs no journal position.
14. **The build's schema changes are the data model.** data-model.md states revisions 0014 to 0021: the relaxed
    `handoffs_claims_parked_until_ck`, the search function's order, `work_items.priority_rank` and its indexes, the
    results lookups by commit, file and session, `trace_edges_retracts_ix`, the deferred
    `results_superseded_by_result_id_fk`, `requests.addressee_id` and the list indexes, the handoff sender's
    attribution columns, and the reminder clause of `baton_due_organizations()`.
15. **Smaller contract points.** `approveResult` and `rejectResult` list 412 `stale-version`; `member.joined.via`
    takes `import` for the importer's placeholder members (the Security engineer); `withdrawSchemaVersion` says that
    items on a withdrawn template version are validated under it (D120).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../architecture/diagrams/step-approval-dark.svg">
  <img src="../architecture/diagrams/step-approval-light.svg" alt="When a running step has everything it needs except its approvals, baton opens an approval request to each member who may approve it, never a producer of what it approves. The approver answers in the console inbox, or in a chat through baton_step_approve, which the host confirms, against the step's checks or results; the last approval closes the step and baton withdraws the step's other open requests." width="100%">
</picture>

## Options considered

| Decision | Option | Trade-off | Verdict |
| --- | --- | --- | --- |
| Project policy | A. Scopes `[read]`; admin scope for admins, a recent console sign-in for maintainers | D119 as decided; agents never change policy; one operation | **Chosen** |
| | B. Scopes `[work]` for maintainers | Any agent of a maintainer could relax the project's claim enforcement | Rejected by D119 |
| | C. Admins only | A maintainer who is not an admin can never act, as today | Rejected by D119 |
| Recent sign-in for non-admins | A. `Me.principal.recent_sign_in_until` | The console asks before the dialog; the 15 minutes stay on the server | **Chosen** |
| | B. The console adds 15 minutes to `signed_in_at` | No contract change, but the rule lives in two places | Rejected |
| | C. Widen `admin_until` to maintainers | Changes a field's meaning for every admin client | Rejected |
| Chat approvals | A. A separate destructive tool `baton_step_approve` | The host asks before an approval; ordinary answers stay unconfirmed | **Chosen** |
| | B. Mark `baton_answer` destructive | One tool, but every answer to a question asks the person first | Rejected |
| | C. Step approvals in the console only | Safest, but D122 chose the chat path for approvers who work in Claude | Rejected by D122 |
| Evidence of a step without checks | A. One `evidence` list of check or result ids | One field, the TypeID prefix says the kind; patterns widen | **Chosen** |
| | B. A second field `evidence_results` | Strictly additive, but two lists with an exclusive-or rule and readers who miss the second | Rejected |
| | C. No evidence (D124 option B) | Breaks R33.6's named evidence | Rejected by D124 |
| `updateAgent` scope | A. `[work]` for the whole operation | A read-only token changes nothing; labels need `work` too | **Chosen** |
| | B. `[read]` with a handler rule for capabilities | Keeps label changes on read tokens, but a handler bug elevates a read-only token | Rejected |
| Run of an all-parked accept | A. `to_session` nullable, carried later with `carryRun` | No new type; the receiver's next session takes it the way it takes an orphaned run | **Chosen** |
| | B. Park the run like the claims, adopted at session start | A second adoption mechanism for a rare case | Rejected |
| Dismissal | A. A view mark, not journaled | Like inbox done marks; the briefing is the receiver's own view | **Chosen** |
| | B. A `handoff.dismissed` entry | An entry nobody but the receiver reads, in a hash chain kept for ever | Rejected |

## Threats

Modeled with the Security engineer (2026-12-21); one change from the review (decision 5).

| Entry point | Threat (STRIDE) | Mitigation |
| --- | --- | --- |
| `putProjectPolicy` | Elevation: a maintainer's injected agent relaxes enforcement with a device token | Maintainers only from the console with a recent sign-in; agent-held tokens never; journaled with a reason |
| `putProjectPolicy` from the console | Tampering through a stolen, idle console session | A sign-in under 15 minutes old; the CSRF header |
| `publishSchemaVersion`, `withdrawSchemaVersion` (project playbook) | Tampering: an agent changes the procedure of every new run | Console session only for maintainers; organization definitions need the admin scope |
| `updateAgent`, `baton_agent_set` | Tampering: a read-only or foreign token routes steps to an agent | `work` scope; a session or connector token only for its own agent; journaled `agent.capabilities_changed` |
| `baton_step_approve` | Elevation: a prompt-injected chat agent approves on its person's behalf | Destructive, so the host asks the person; only the approver's own chat or Cowork session; coding sessions 409 |
| `baton_answer` on a step approval request | Elevation by the unconfirmed path | Answers `confirmation-required`, changes nothing |
| Claude Desktop's stored connector token (D170, ADR 0047) | Elevation: a local process reads the token and calls `baton_step_approve` without the host's confirmation | Accepted residual risk: `/mcp` only, consented scopes, never `admin`, revocation within 5 seconds, each call journaled with the connector's device |
| `answerRequest`, `approveStep` | Elevation: a producer approves their own work | 409 `self-approval` for producers of what the step approves and their sessions (R33.6) |
| An approver who loses the role | Elevation with a stale request | baton withdraws the request; while the step runs the answer answers 403 `forbidden` with `missing`, approveStep's own check, before anything is recorded (D861); once the step left running, 409 `transition-not-allowed` |
| Evidence of results | Repudiation: an approval names results it never saw | One kind per approval; results only where the step requires no check; journaled with `evidence_kind` |
| The fifteen writes | Tampering by cross-site request with the console cookie | `X-Baton-CSRF` on every mutating call, now in the contract and the generated clients |
| `dismissHandoff` | Repudiation: no record of a dismissal | It hides an accepted handoff from the receiver's own briefing only; the accept is journaled |
| `carryRun` after a parked accept | Spoofing: another member carries the run | Only the run's member; journaled `run.carried` |

## Consequences

- Maintainers change policy and project playbooks in the console; the CLI has no path for them, admins keep the
  admin token path.
- A chat approver confirms each step approval in the host; agents that called `baton_answer` for it get
  `confirmation-required` and switch tools.
- The built-in playbooks' approval steps can be approved by their requester; the producing member still cannot.
- Steps that require no check can be approved; approvals carry checks or results, never both.
- The server's contract test sees new expressions for `putProjectPolicy` (`read`) and `updateAgent` (`work`); the
  controllers follow.
- data-model.md and the migrations agree again; `approvals.evidence_result_ids` needs a new revision.
- To revisit: a chat path to list and remove corpus entries when researchers ask for it (OQ-82).

## Plan of work

| Owner | Work | Contract |
| --- | --- | --- |
| Senior engineer (Neo) | `putProjectPolicy` rights and the recent sign-in; `approveStep`, `answerRequest`: producers excluded, assignee allowed, result evidence, optional text and the 10 to 2,000 character rejection reason, the last approval closes the step, withdrawals with a reason, 409 `session-not-eligible` outside the console and chat sessions; 412 on `approveResult` and `rejectResult`; `Step.marks`, `Step.needs` for D121, `Request.from` of baton's requests | openapi.yaml, events.md |
| Backend engineer (Tank) | `run.carried` with `to_session` null on an all-parked accept, `carryRun` of such a run; `dismissHandoff` without a journal entry or version change; the handoff sender columns in the answers | openapi.yaml, events.md, data-model.md |
| Security engineer (The Keymaker) | `Me.principal.recent_sign_in_until`; `updateAgent` with `work` and the own-agent rule; console-only project playbooks; controls.md C-BE-08 (done) | openapi.yaml |
| AI engineer (Rama-Kandra) | `baton_step_approve`; `baton_answer` answers `confirmation-required` for a step approval request; result ids in `evidence`; `$defs` `Request`, `Approval`, `Step` | mcp-tools.json, mcp.md |
| Frontend engineer (Trinity) | Step-up before the policy dialog from `recent_sign_in_until`; the Approve action with checks or results and optional text; the rejection reason of 10 to 2,000 characters; the CSRF header on the fifteen writes (the generated client) | openapi.yaml |
| Database engineer (Dozer) | A revision for `approvals.evidence_result_ids` and its check; `handoffs.dismissed_at` excluded from the handoff history when `baton_track_history` lands | data-model.md |

> **Amended by [ADR 0047](0047-places-person-confirmations-and-chain-breaks.md)** (2026-12-21, D170): Claude Desktop stays a confirmed chat host for `baton_step_approve` and ADR 0044's three destructive tools. It may keep its OAuth tokens where another process of the same user can read them, and such a process could call those tools without the host's confirmation; the risk is accepted because the team works there, the token reaches only `/mcp` with the consented scopes and never `admin`, and a revocation ends it within 5 seconds. The threat model records it under accepted residual risks.

> **Amended** (2026-12-24, D858, D861, D881): decision 9's refusal of a withdrawn request is now narrower. While
> the step runs, an answer through `answerRequest` or `baton_step_approve`, approve or reject, goes through
> `approveStep`'s check first: one whose approval would count toward none of the approvals still needed (the caller
> holds none of their roles now, or their approval counts already) answers 403 `forbidden` with them in `missing`,
> and nothing is recorded; a request of a step that left running, or any other request no longer open, still
> answers 409 `transition-not-allowed`. An approval that leaves the step waiting withdraws the requests that can no
> longer count (`approver_ineligible`), asks who can still give a missing role, and tells the run's owner once
> which roles nobody can give. Decision 6 gains `lead`: a lead of the owning team of the run's project gives it
> (R2.11, R2.12), counted before `maintainer`; a member granted maintainer who leads no owning team cannot.
