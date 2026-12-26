# ADR 0026: One frame and one inline sanitizer for text that reaches agents; lesson provenance; what vendors receive

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** Software architect (The Architect), with the Security engineer (The Keymaker) and the Compliance
  reviewer (Persephone); approval: the tech lead (Morpheus)
- **Applies:** D44 (TM-09), D47 (TM-01), the threat model's controls C-BE-15, C-BE-16, C-SN-01, C-SN-02, C-AI-03,
  C-AI-04 and C-DX-10
- **Amends:** [ADR 0008](0008-integration-surfaces-and-fail-open.md), [ADR 0010](0010-mcp-server-sessions-and-mcp-app.md)

## Context

Cross-agent prompt injection is the first risk of the threat model (TM-01): reasons, notes, handoff context,
titles, names, branch names and paths written by one member reach another member's agent, which can run shell
commands. The design framed free text as quoted data, but the frame could be closed early by a `»` in the text,
names and titles were concatenated unframed, and lessons are instructions by design, so a malicious member could
plant one. The overview also said tool results "hold metadata only," which is not true for plans, notes, comments
and handoff context: every agent surface sends them to its vendor under the member's own account terms (R40,
TM-09). MCP tools that give up or move what someone holds were not marked destructive, so Claude did not ask before
running them (TM-23).

## Decision

1. **Two functions, one place.** `shared.kernel.text.frame(text, author, role, limit)` for free text and
   `sanitize_inline(value, limit)` for names, titles, labels, keys, branches and paths are the only way such text
   reaches an agent; templates have fixed slots that take only their output. The rules (normalization, the removed
   code points, delimiter escaping, cuts) and the list of fields per function are in
   [Text that reaches agents](../architecture/overview.md#text-that-reaches-agents).
2. **Lesson provenance (D47).** A lesson reaches other members' sessions only when it was recorded through the
   console or the CLI, or when a person confirmed it in the console (`confirmLesson`); otherwise only its author's
   sessions get it. Recalled lessons carry their author, trust, and confirmer.
3. **What vendors receive is stated, not denied (D44).** v1 keeps the design's content: chat surfaces and hooks
   receive names and project text, never file contents, diffs, prompts, or transcripts. The table of
   [What vendors receive](../architecture/overview.md#what-vendors-receive) is the truthful statement the
   processing notice, the DPIA, and the member guidance repeat. `baton_search` and `baton_plan_get` reach connectors
   only while the surface switch is on, as every connector tool does.
4. **Destructive tools.** `baton_release`, `baton_handoff` and `baton_handoff_respond`, like `baton_session_end`,
   carry `destructiveHint: true` (C-AI-04), and every MCP output schema has `type: "object"` at its top.

## Options considered

| Option | Trade-off | Verdict |
| --- | --- | --- |
| A. Two shared functions with property tests, fixed template slots (chosen) | One place to get right and to test; every renderer depends on it | **Chosen** |
| B. Each renderer escapes its own text | No shared dependency, but four renderers drift apart and one forgets a field | Rejected |
| C. Strip free text from connector results unless the organization opts in (D44 option B) | Less data at vendors, but connectors lose the handoff context and reasons that make them useful | Rejected for v1; field-level redaction is next release (R38.18) |
| D. Every lesson reaches everyone, framed (D47 option B) | No confirmation step, but a framed instruction is still an instruction | Rejected |

## Consequences

- Imported lessons (trust `imported`) and lessons agents write wait for a person's confirmation before they reach
  colleagues; the console lists unconfirmed lessons.
- A text's frame and its sanitized names cost a little length inside each budget; the budgets of the overview
  include them.
- Claude asks before releasing, handing off or answering a handoff; ChatGPT already asks for every tool that is not
  read-only.
- Framing lowers the chance that a model obeys quoted text; it does not remove it. Host permissions and baton's rule
  of never asking an agent to run anything but its own fixed commands remain the other defenses.

> **Amended by [ADR 0030](0030-console-only-flows-and-imported-lesson-confirmation.md)** (2026-12-21): imported
> lessons whose author maps to the importing member are stored confirmed by that member (D67); a contributor or
> maintainer can confirm a counted set at once with `confirmLessons` (D62, R29.10).
