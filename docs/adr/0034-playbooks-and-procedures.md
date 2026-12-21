# ADR 0034: Playbooks as versioned procedures, runs pinned to a version, and routing by capability

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** the developer (design v7, R45 and R46; design v8, R49) and the tech lead (Morpheus), D74, D84;
  designed by the Software architect (The Architect); Backend engineer (Tank), Senior engineer (Neo) and Frontend
  engineer (Trinity) informed
- **Applies:** R45, R46, R49; research note recommendations 10 and 11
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
6. **The single-step procedure.** `baton:playbook/single-step@1` has one step whose results, checks, approvals and
   criteria come from the item's template (`"from_template": true`). Every built-in item type names it as its
   procedure, so work without a playbook follows the same gate (R49.5).
7. **Capabilities as data.** Built-in capabilities `research`, `writing`, `data`, `code` and `review`; an
   organization publishes more as `capability` documents. An agent records its capabilities and surfaces (R46.1,
   journaled); assigning a step or an item whose performer names a capability to an agent without it answers 422
   `capability-missing` naming it (R46.2); a person may be assigned any step.
8. **Built-in playbooks** (`contracts/playbooks/`): `market-research` (frame, plan sources, collect, screen, extract
   findings, fact check, synthesize, review and approve), `document-generation` (outline, draft each section under a
   part claim, developmental review, revise, fact check, copyedit, proof, approve, publish), `document-analysis`
   (intake, extraction plan, extract, verify a sample, summarize, approve), `data-analysis` (business
   understanding, data understanding, preparation, analysis, evaluation, report, approve), `code-change` (plan,
   implement, tests and CI, code review, merge and release), and `single-step`. Steps that small jobs skip are
   `optional`.

## Options considered

| Option | Trade-off | Verdict |
| --- | --- | --- |
| A. A declarative JSON Schema language with a closed set of predicates (chosen) | Deterministic, validated at publication, readable by every client; less expressive than code | **Chosen** |
| B. BPMN 2.0 documents | A standard with tooling, but a large language, XML, and engines that run outside baton | Rejected |
| C. pyfly `rule_engine` expressions in criteria | Expressive, but procedures stop being normative data and determinism depends on the engine | Rejected |
| D. Playbooks as plans (Markdown bodies) | Reuses plans, but steps, criteria and transitions would be parsed from prose | Rejected |
| E. Templates that create child items instead of runs | The light form some trackers use, but no evidence gate and no pinned procedure | Rejected as the mechanism; an item template may still list default children |

## Threats

Pending the Security engineer's review.

| Entry point | Threat | Mitigation |
| --- | --- | --- |
| Publishing a playbook | Elevation: weaker approvals than the template requires | Union of requirements; independence fixed |
| `startPlaybookRun` from a chat agent | Spam: assigning steps to many members or agents | Contributor on the project to start; assignment to others creates inbox items, no claims; rate limits |
| `reassignStep` | Taking over another member's step and its checkpoint | Run owner or a maintainer, with a reason, journaled ([ADR 0037](0037-resilience-and-recovery.md)) |
| `recordCheck` | Self-dealing on required checks | Independent runner rule (ADR 0032) |

## Consequences

- `progress_runs` gains `playbook_ref`, `playbook_digest`, `item_id` and `inputs`; `run_steps` gains
  `definition_key`, `outcome`, `instance` and the checkpoint columns; new tables `capabilities`, `agent_capabilities`
  (data-model.md).
- New operations `listPlaybooks`, `getPlaybook`, `startPlaybookRun`, and `outcome` on step close; MCP tool
  `baton_playbook_start` (mcp-tools.json).
- The console shows each run's playbook version, the next step's entry criteria and what a step still needs to close.
