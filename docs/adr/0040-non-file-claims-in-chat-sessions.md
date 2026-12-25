# ADR 0040: Claims that are not git paths in chat and Cowork sessions: receiving, adopting, and their own lease

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** the Product owner (review 2, D93) and the tech lead (Morpheus), requirements v8 R4; designed by the
  Software architect (The Architect); Backend engineer (Tank) and Database engineer (Dozer) informed
- **Applies:** D93, D96, D99, requirements v8 R38.24 and R35.12 to R35.14 (OQ-63), D68
- **Revised:** 2026-12-25, decision 4 for D1111 (a connector claim renews only with a call that renews its session,
  at most one every 15 seconds on a replica)
- **Amends:** [ADR 0029](0029-parked-claims-after-an-accepted-handoff.md) (which session receives and adopts),
  [ADR 0005](0005-lease-model-and-grant-serialization.md) (a fifth lease class), D28 and D71 for claims that are not
  git paths

## Context

ADR 0029 sends accepted claims to a coding session (Claude Code, Codex, an SDK runner) or parks them, and lets only
coding sessions adopt parked claims (D71), because a chat cannot edit files in a repository. Multipurpose work
(R41 to R47) changes that for everything that is not a git path: a researcher works on a document section, a
dataset partition or a research question from Claude Desktop chat, Cowork or ChatGPT. The Product owner's D93 lets
chat and Cowork sessions receive and adopt accepted claims that are not git paths, and keeps the coding-session rule
for git paths. Separately, a connector session goes stale 10 minutes after its last tool call (D28), and its claims
lapse with it: too short for a person who reads and writes a section in a chat between tool calls.

Forces:

- **Requirements:** D93; R4 of requirements v8 (a connector session's lease on non-file claims); D68 (adoption keeps
  the maximum hold's end set at the acceptance); mutual exclusion and fencing unchanged (NFR-7); waiters never
  starve past the maximum hold.
- **What must not change:** the park key and the lock order of ADR 0029; git path claims follow ADR 0029 as before.

## Decision

1. **Two classes of carried claims.** A **git path claim** is a claim of kind `path` in a source of kind `git`. Every
   other claim (documents, parts, datasets, named resources such as questions, topics and deliverables, activities,
   and paths in folder sources) is a **non-file claim** here.
2. **Who receives on accept (P10).** A named session (`HandoffAccept.session`) receives every carried claim, as
   before. Without one: git path claims go to the calling session if it is an eligible coding session, else to the
   member's latest eligible coding session, else park (unchanged). Non-file claims go to the calling session if it
   is an eligible **agent session** (a coding session, or a chat or Cowork session: `host_kind` `mcp:…`), else to the
   member's latest eligible coding session, else to their latest eligible chat or Cowork session, else park. Each
   claim follows its own default, so one accept can send git paths to a coding session and a section to the chat
   (D96). The CLI outside an agent (`direct`) never receives claims by default, and a console sign-in is never
   eligible, not even named (D99).
3. **Who adopts (P16).** A coding session adopts as before (git path claims of its source, and every non-file
   claim). A chat or Cowork session of the member in the project adopts the parked **non-file** claims at its start or
   when it returns from stale, under the same park key; it never adopts a git path claim (D71 stays for those).
4. **A fifth lease class, `connector`.** A non-file claim held by a connector session (device kind `connector`:
   claude.ai, Claude Desktop chat, Cowork through the connector, ChatGPT) is granted with lease class `connector`:
   its holder is the session, and it has its own `lease_end = now() + policy.connector_claim_lease` (default 60
   minutes, from 10 to 240). A call that renews the session (at most one every 15 seconds on a replica, D1111) renews
   it to `GREATEST(lease_end, now() + connector_claim_lease)`
   when less than half of the lease is left, with one `claim.renewed` entry (`via: connector_call`), so a busy chat
   writes at most two renewals an hour per claim. The session's staleness (D28) does not end it; it ends at its
   `lease_end` (expired, `ended_reason: lease`), at its maximum hold, or at the session's end (released). A connector
   session's stale timeout counts from the later of its last call and the latest `lease_end` of its connector claims,
   so the session is not ended under a live claim (R4.5 releases claims at session end). Every tool call counts,
   the MCP App board's app-only tools included. Ten minutes before a connector claim's `lease_end` the next tool
   answer of its session carries a `lease_warning` notice, and the member's inbox gets one. The session still goes
   stale 10 minutes after its last call for presence (D28). Git path claims of a connector session keep lease class
   `session` and lapse with its staleness. The skill tells chat agents to call `baton_renew` on each turn while they
   draft. This is the rule OQ-63 of requirements v8 asks for; done-when item 6 (a playbook run by one member on a chat
   surface) passes with it, since its document steps hold their part claims across pauses of up to the lease.
5. **Adoption keeps the maximum hold (D68).** An adopted claim's `hold_until` is the parked claim's `lease_end` (the
   acceptance time plus the maximum hold), never a fresh maximum hold; this corrects ADR 0029 decision 3.

## Options considered

| Option | Trade-off | Verdict |
| --- | --- | --- |
| A. A `connector` lease class with its own lease, renewed by calls at half-life (chosen) | Document work survives pauses between tool calls; bounded writes; waiters still capped by the maximum hold | **Chosen** |
| B. A longer staleness for connector sessions | One knob, but every claim of the session, git paths included, would outlive the person's attention | Rejected |
| C. Renew connector claims on every call | Simplest rule, but one journaled write per tool call per claim | Rejected |
| D. Keep D71 for every claim | No change, but a researcher who accepts a section in a chat never gets it there | Rejected by D93 |

## Threats

Pending the Security engineer's review.

| Entry point | Threat | Mitigation |
| --- | --- | --- |
| Connector claims | Denial of service: a chat holds a section for hours with nobody working | 60-minute lease by default, renewed only by calls; the maximum hold caps it; a lead may break it |
| Adoption by chat sessions | Spoofing: a connector token adopts the member's parked claims | The same connector token checks as any call; adoption is journaled with the session; revocation releases what it adopted |

## Consequences

- `claims.lease_class` gains `connector`, with a partial index for its sweep (data-model.md); claims.md P1, P4, P7,
  P10, P13 and P16 name the class.
- Policy gains `connector_claim_lease` (default 60 minutes, 10 to 240).
- The chat board's copy computes the lapse of a connector claim from its `lease_end` (OQ-44 for the UX designer).
