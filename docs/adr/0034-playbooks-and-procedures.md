# ADR 0034: Playbooks as versioned procedures, runs pinned to a version, and routing by capability

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** the developer (design v7, R45 and R46; design v8, R49) and the tech lead (Morpheus), D74, D84;
  designed by the Software architect (The Architect); Backend engineer (Tank), Senior engineer (Neo) and Frontend
  engineer (Trinity) informed
- **Applies:** R45, R46, R49; research note recommendations 10 and 11
- **Revised:** 2026-12-22, decisions 5 and 8 for D417, D419 and D424 (OQ-134, OQ-135); decision 9 for the console's
  Run view (D423, D431 to D433), with the Security engineer's review of its threat rows (M2610)
- **Amends:** [ADR 0033](0033-schema-registry-and-versioned-definitions.md) (the playbook kind); the progress run of
  R28 (execution context)

## Context

Every piece of work follows a written procedure (R49): a playbook declares steps with entry criteria, inputs, the
role or capability that does each, the results it must produce, the checks and approvals it needs, its exit
criteria and its transitions. A run is pinned to one playbook version (R49.2); no step closes without its evidence
(R49.4); work without a playbook follows its item type's single-step procedure (R49.5). Agents record capabilities,
and routing uses them (R46). baton must stay deterministic and must not use a language model in any decision
(R50.7), so the procedure language must be finite and evaluated by fixed rules.

Forces:

- **Requirements:** five built-in playbooks (market research, document generation, document analysis, data
  analysis, code change) the organization may copy and change (R45.3); start, follow and close through the API, the
  CLI and MCP, so a chat agent can run one (R45.4, R46.3); assignment to an agent without the capability is refused
  (R46.2); a transition back reopens the target step (R28.5).
- **Research findings:** PRISMA 2020's identification, screening and inclusion with counts per source; CRISP-DM's
  six phases with back-and-forth; editorial levels (developmental review, copyedit, proof, fact check); devkit's
  code change flow. Over-prescribed steps hurt small jobs, so steps may be optional.
- **What must not change:** the progress run aggregate and its invariants (R28.2 to R28.4); approval independence
  (D10); pyfly's `rule_engine` stays unadopted ([`pyfly-native.md`](../architecture/pyfly-native.md)).

## Decision

1. **The playbook language is a JSON Schema** (`contracts/schemas/meta/playbook.schema.json`): a playbook has a key,
   a name, a version, the item type it serves (or none), declared inputs, a start step, and steps. Each step has a
   key, a name, an optional kind of work (R28.1 routing), a performer (`{"role": …}` with a project role or
   `requester`, or `{"capability": …}`), `optional`, `instances` (`one` or `many`: one instance per part, joined
   before its transitions fire), entry criteria, inputs, required results (by result kind, with a minimum), required
   checks (by check kind, on which result kind, `independent` always true), required approvals (count, role),
   exit criteria, the outcomes it may close with, and transitions `{on: <outcome>, to: <step key> | "end"}`.
2. **Criteria are a closed set of predicates**, each decided from stored data only: `step_closed` (a step closed with
   an outcome), `input_present`, `results_present` (kind, minimum, from a step), `results_valid`, `checks_passed`,
   `approvals_given`, `no_open_claims` (resource kinds of the run's claims), `findings_cited` (every finding of the
   step has a citation whose latest fact check passed) and `criterion` (a statement a person checks, with its text).
   No expressions, no scripts.
3. **Runs pin one version.** Starting a playbook (`startPlaybookRun`, `baton playbook start`,
   `baton_playbook_start`) creates a progress run with `playbook_ref` and the document's digest, one run step per
   playbook step (`definition_key`), and assigns each step to the member or agent named at the start, else to an
   agent of the starter's with the capability, else to any agent with it in the project (the member's own first),
   else leaves it unassigned and says so (R45.2). Publishing a newer version changes no running run (R49.2).
4. **The evidence gate.** Starting a step checks its entry criteria and inputs and refuses with 409
   `entry-criteria-unmet` naming the first one that fails (R49.3). Closing checks its exit criteria, every required
   result recorded and valid against its kind's schema, every required check passed by someone independent, and
   every required approval given, else 409 `exit-criteria-unmet` naming what is missing (R49.4). A step's effective
   requirements are the **union** of the playbook step's and the item template's: a playbook can add requirements,
   never remove them.
5. **Transitions.** A step closes with one of its declared outcomes (`done` by default; a review declares
   `approved` and `changes_requested`); the run follows the matching transition; a transition to an earlier step
   reopens it and flags the steps that used it (R28.5). `end` closes the run when no step is pending or running.
   A step the run skipped stays skipped: a transition that names it passes on along that step's forward outcome
   (its first declared outcome) to the next step the run takes, or to `end`, and reopens that step when it is
   closed. A step skipped at the start, or later with a reason, is therefore not brought back by the transition of
   the step before it, and after a revision loop the editorial steps the run takes run again on the revised
   version. Only an explicit reopen, with a reason, brings a skipped step back. Skipping a step during the run
   follows its forward outcome the same way, so a step closed in an earlier pass (an approval that asked for
   changes) is pending again when the step before it is skipped on the next pass.
6. **The single-step procedure.** `baton:playbook/single-step@1` has one step whose results, checks, approvals and
   criteria come from the item's template (`"from_template": true`). Every built-in item type names it as its
   procedure, so work without a playbook follows the same gate (R49.5).
7. **Capabilities as data.** Built-in capabilities `research`, `writing`, `data`, `code` and `review`; an
   organization publishes more as `capability` documents. An agent records its capabilities and surfaces (R46.1,
   journaled); assigning a step or an item whose performer names a capability to an agent without it answers 422
   `capability-missing` naming it (R46.2); a person may be assigned any step.
8. **Built-in playbooks** (`contracts/playbooks/`), each listed with its steps in order, optional ones marked:
   - `market-research`: frame the question; plan the sources (optional); collect sources; screen sources
     (optional); extract findings with citations; fact check; write the report; review and approve.
   - `document-generation`: outline and owners; draft each section under a part claim; developmental review;
     revise; fact check (optional); copyedit (optional); proof the final format (optional); approve a version;
     publish.
   - `document-analysis`: register the documents with their hashes; plan the extraction; extract findings citing
     parts; verify a sample; summarize and report; approve.
   - `data-analysis`: business understanding; data understanding; validate the data; prepare the data (optional);
     analyze; evaluate; report; approve.
   - `code-change`: plan; implement; tests and CI; code review; merge and release.
   - `single-step`: decision 6.

   Steps that small jobs skip are `optional`. **A step that follows optional steps names each of them in a
   `step_closed` entry criterion without an outcome**, in the playbook's order, after the criteria it already has;
   a skipped step counts as closed, so the criterion costs a small job nothing beyond the skip, and a step that
   runs is waited for. "Approve a version" thus waits for fact check, copyedit and proof (D417), "analyze" for
   "prepare the data" (D419), "collect sources" for "plan the sources" and "extract findings with citations" for
   "screen sources" (D424). A start refused for one of them answers 409 `entry-criteria-unmet` naming the first
   that fails (decision 4): in a document generation run whose fact check closed done, whose copyedit runs and
   whose proof is pending, the copyedit. The criterion names no outcome, because a skipped step has none. `plan` derives each
   step's dependencies from these criteria, so closing the later step is also refused while one of them is reopened.
9. **How a run and its steps say how they closed** (the console's Run view, D423, D431 to D433):
   - A skipped step carries its reason: `Step.skip_reason` is the stored skip reason as authored text, with its
     author, while the state is `skipped`; a step the run never reached before it followed `end` carries baton's own
     words with no author; any other state reads null. A reopen clears it.
   - A run ends `done` when no step is pending, running or blocked, no decision waits and no approval is missing.
     Ended with a reason while one of these holds (R28.4), it ends in the new state **`ended`**, never `done`. Both
     are final. `Run.ended_by` names the member whose write ended it (the caller of `endRun`, or the member whose
     close or approval took the run to `end`) and `Run.end_reason` the reason with its author. Ending a run
     withdraws its open step approval requests in the same unit, so nobody approves a step of an ended run.
     Calibration counts `done` runs only, so a run abandoned halfway no longer teaches the estimates.
   - A step's records name their run: a step approval request (`Request.run`) and a result recorded for a step
     (`Result.run`), read through one batched step-to-run read; a step never changes run, so nothing is stored
     twice.

## Options considered

| Option | Trade-off | Verdict |
| --- | --- | --- |
| A. A declarative JSON Schema language with a closed set of predicates (chosen) | Deterministic, validated at publication, readable by every client; less expressive than code | **Chosen** |
| B. BPMN 2.0 documents | A standard with tooling, but a large language, XML, and engines that run outside baton | Rejected |
| C. pyfly `rule_engine` expressions in criteria | Expressive, but procedures stop being normative data and determinism depends on the engine | Rejected |
| D. Playbooks as plans (Markdown bodies) | Reuses plans, but steps, criteria and transitions would be parsed from prose | Rejected |
| E. Templates that create child items instead of runs | The light form some trackers use, but no evidence gate and no pinned procedure | Rejected as the mechanism; an item template may still list default children |

How a step waits for the optional steps before it (decision 8, revised 2026-12-22 for OQ-134 and OQ-135):

| Option | Trade-off | Verdict |
| --- | --- | --- |
| A. The later step names each optional step in a `step_closed` criterion without an outcome (chosen) | Explicit data an author reads and changes; no new predicate; `plan` derives the dependencies from it | **Chosen** |
| B. The server infers the wait: a step waits for every open step whose transitions lead to it | No authoring, but implicit, and the revision loops (revise back to developmental review) would make a step wait on itself | Rejected |
| C. Make fact check, copyedit, proof, preparation, plan the sources, and screen sources required | Simple, but small jobs pay for steps they do not need (D410, D417, D419) | Rejected |
| D. A new predicate `steps_closed_before` | One line per step, but grows the closed set of decision 2 for what `step_closed` already says | Rejected |

How a transition treats a skipped step (decision 5, same revision):

| Option | Trade-off | Verdict |
| --- | --- | --- |
| A. Pass on along the skipped step's forward outcome to the next step the run takes, reopening it when closed (chosen) | A skip holds; after a revision loop the editorial steps the run takes run again on the new version | **Chosen** |
| B. Leave the skipped step skipped and stop there | A skip holds, but after a revision loop with the fact check skipped, copyedit and proof stay done on the earlier version | Rejected |
| C. Reopen it, as any closed step (the behavior before this revision) | No change, but a step skipped at the start comes back pending at the first transition, so "analyze" never starts in a run that skipped the preparation (AC-413) | Rejected |

How a run and its steps say how they closed (decision 9):

| Option | Trade-off | Verdict |
| --- | --- | --- |
| A. `Step.skip_reason`; a run state `ended` with `ended_by` and `end_reason`; `run` on requests and results, read through the step (chosen) | Every reader, agents included, sees why a step was skipped and that a run stopped early; one new state for clients to know | **Chosen** (D431 to D433) |
| B. Keep `done` and add a `forced` flag | No new state, but a client that reads only the state shows an abandoned run as done (D423) | Rejected |
| C. Clients read the journal for the skip and the end | No contract change, but one more read per step, and agents could not see either | Rejected |
| D. Store `run_id` on requests and results | One join less, but a migration and a backfill for a fact the step already holds | Rejected |

## Threats

Pending the Security engineer's review; the rows on optional steps, skips and transitions were reviewed with
the Security engineer (The Keymaker) on 2026-12-22.

| Entry point | Threat | Mitigation |
| --- | --- | --- |
| Publishing a playbook | Elevation: weaker approvals than the template requires | Union of requirements; independence fixed |
| `startPlaybookRun` from a chat agent | Spam: assigning steps to many members or agents | Contributor on the project to start; assignment to others creates inbox items, no claims; rate limits |
| `reassignStep` | Taking over another member's step and its checkpoint | Run owner or a maintainer, with a reason, journaled ([ADR 0037](0037-resilience-and-recovery.md)) |
| `recordCheck` | Self-dealing on required checks | Independent runner rule (ADR 0032) |
| Step start after optional steps | Elevation: starting an approval while a copyedit or a preparation still changes what it approves | `step_closed` criteria on the optional steps (decision 8); `plan`'s dependencies refuse the close while one is reopened |
| Step skip | Elevation: skipping an optional step to start the approval early | Optional steps only; a reason is required, stored as a text; only the assignee or the run's owner; journaled |
| Step skip | Repudiation: an approver approves without knowing the fact check was skipped | The approver sees each skipped step and its reason before approving, in the Run view and in the approval request: `Step.skip_reason` carries it with its author (decision 9) |
| `getRun`, `listRuns`: skip and end reasons | Prompt injection through a reason that reaches other members' agents | Authored text, framed for agents (ADR 0026), never inside baton's own text parts; erasable texts (ADR 0016) |
| `endRun` | Elevation: ending a run early to get around its approvals | A forced end gives `ended`, never `done`; it withdraws the run's open step approval requests in the same unit; the run's owner ends it, with a reason stored as a text |
| `endRun` | Repudiation: who stopped the run | `Run.ended_by` and the `run.ended` entry with its full attribution and `outcome: ended` |
| Transition past a skipped step | Elevation: a skip that a revision loop no longer undoes | Reopen with a reason by the run's owner or a maintainer; the item template's required checks stay in the union (decision 4) |
| Skip, reopen, and start of one run | Tampering by a race: a start reads "skipped" while a concurrent reopen brings the step back | Every write of a run locks its row and is based on the revision it read, so of two writes from one revision one commits (`stale-version`) |

## Consequences

- `progress_runs` gains `playbook_ref`, `playbook_digest`, `item_id` and `inputs`; `run_steps` gains
  `definition_key`, `outcome`, `instance` and the checkpoint columns; new tables `capabilities`, `agent_capabilities`
  (data-model.md).
- New operations `listPlaybooks`, `getPlaybook`, `startPlaybookRun`, and `outcome` on step close; MCP tool
  `baton_playbook_start` (mcp-tools.json).
- The console shows each run's playbook version, the next step's entry criteria and what a step still needs to close.
- The built-in playbooks change in their version 1, because no release has shipped them yet (decision 3 of
  ADR 0033 versions a change a release ships); once a release ships them, a change like this one is version 2.
- Starting a playbook that skips optional steps at the start keeps them skipped through the run's transitions; a
  run whose optional steps run waits for them before the step that follows.
- `progress_runs` gains `ended_by_member_id` and writes its existing `end_reason_text_id`; its state check accepts
  `ended`. `Run.state`, the `listRuns` filter and `baton run ls --state` gain `ended`; `run.ended` carries
  `outcome: done | ended` (decision 9).

> **Amended** (2026-12-24, D760 and D761; asked by the Senior engineer): what decision 4's union covers, and what a
> part of decision 1 is.
>
> - **The union, step by step (D760).** The item template's required checks, approvals and done-when criteria join
>   the steps where they can hold. A required check on a result kind joins every step whose required results include
>   that kind. Every other template requirement joins every step that has a transition to `end`: a check without
>   `on`, a check on a kind no step requires, the template's approvals and its done-when criteria. A step with
>   `from_template` takes them all, as before. Applying a research item's `fact_check` on `finding` to every step of a
>   market study would block steps that produce no finding; a check that joined no step would let the playbook drop
>   it, which decision 4 forbids.
> - **A part is named when the step starts (D761).** A step of `instances: many` starts with `parts`
>   (`StepTransition.parts`, `baton_step.parts`): 1 to 100 names, such as a document's sections, the collected
>   sources or the registered documents, which the steps before it produced. The started step is the first
>   instance; one pending run step for each other part is added beside it with the same `definition_key`, numbered
>   in order, each with its part (`Step.part`, stored as a text) and the started step's assignee, journaled
>   `step.added`. Each instance claims, closes and is reassigned on its own. The step's transitions fire once every
>   instance is closed or skipped, on the outcome they all closed with, else on the first of the step's declared
>   outcomes that any of them chose. Without `parts` the step is one instance; `parts` on another event or on a
>   step of `instances: one` answers 422 at `/parts`.
> - **Options rejected.** Parts as the item template's description sections (Context, Scope: they are not a
>   document's sections, sources or documents); parts named when the run starts (the outline that names them runs
>   inside the run); and every template requirement on every step.
