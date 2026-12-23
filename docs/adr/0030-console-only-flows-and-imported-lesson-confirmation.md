# ADR 0030: The operations of the console-only flows, and imported lessons of the importing member

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** the tech lead (Morpheus), D62 (Product owner's design review) and D67; designed by the Software
  architect (The Architect)
- **Applies:** D62, D67, D338
- **Amends:** [ADR 0026](0026-text-that-reaches-agents-and-vendors.md), [ADR 0015](0015-devkit-importer-and-backend-contract.md)

## Context

D62 adds six console-only flows to the v1 console: the Claude connector token, lesson confirmation, step-up sign-in,
admin-purpose device approval, the history access reason, and merging an import placeholder. Each needs its
operation in `contracts/openapi.yaml`, and the console must know before a dialog what the server will refuse.
D67 decides what the devkit importer does with lessons: the developer's 2,400 imported lessons carry trust
`imported`, so under D47 none would reach his colleagues until he confirmed each one in the console.

## Decision

The check of each D62 flow against the contract, with what this revision adds:

| Flow | Operation | Added |
| --- | --- | --- |
| Claude connector token | `createConnectorToken`, `listTokens`, `revokeToken` (present) | An inbox item 7 days before the token ends (mcp-auth.md) |
| Lessons to confirm | `confirmLesson` (present) | `listLessons` filters `shared`, `recorded_by`, `recorded_trust` and `LessonPage.total`; `confirmLessons` confirms a counted set (contributors and maintainers of the project, in the console, R29.10; 409 `selection-changed` when the count moved; 500 lessons per transaction, one `lesson.confirmed` each) |
| Step-up sign-in | `consoleLogin` | `step_up=true` (fresh login with `max_age=0`), `Me.principal.signed_in_at` and `admin_until`, and the 403 problem `recent-sign-in-required` |
| Admin-purpose device approval | `getDeviceApproval` (`purpose`, present), `approveDevice` | The rules on `approveDevice`: an admin only, signed in within 15 minutes, else `recent-sign-in-required` |
| History access reason | `listSessions`, `listJournalEntries` (present) | `getSession` takes `X-Baton-Access-Reason` for another member's session ended more than 24 hours ago; `TraceNode.restricted` for such a node in a walk |
| Merge an import placeholder | `mergeMember` (present) | `previewMemberMerge` counts what moves; `mergeMember` states that it needs a recent sign-in |
| Sign-in page and session end (the Frontend engineer's questions) | `getMeta`, `getMe`, `consoleCallback` | `Meta.organization` and `auth.identity_provider_name` for the signed-out page; `Me.principal.session_expires_at` and `session_idle_expires_at` for the expiry warning; a failed callback redirects to `/sign-in?problem=<slug>` |

**Imported lessons (D67).** The importer records each imported lesson's author as the member or placeholder its
`user@machine` maps to (`recorded_by`). A lesson whose author maps to the member who runs the import is stored
confirmed by that member (`lesson.confirmed` with `via: import`, trust `imported`), so it is shared at once: they are
that member's own lessons. Every other imported lesson waits for a person's confirmation in the console (D47); a
later `mergeMember` re-points the author and confirms nothing.

> **Amended** (2026-12-22, D338): the importing member's own lessons arrive confirmed **unless an agent recorded
> them**. devkit names an agent author by a role before the `user@machine` string ("Tech lead (Morpheus) ·
> ana@laptop"), and the importer sends it as `agent_authored`. Such a lesson keeps `recorded_by` = the importing
> member and waits in Lessons to confirm like any other agent-written lesson, so a person reads it before it reaches
> colleagues (D47, the tampering threat below); one `confirmLessons` call by author clears them. Of the developer's
> about 2,290 lessons, about 1,741 wait.

## Options considered

| Option | Trade-off | Verdict |
| --- | --- | --- |
| Step-up: a 403 problem plus `admin_until` in `getMe` (chosen) | The console asks before the dialog and recovers from the 403 the same way | **Chosen** |
| Step-up: a separate re-authentication endpoint | One more flow outside OIDC; the identity provider already does fresh logins with `max_age` | Rejected |
| Bulk confirmation by filter with an expected count (chosen) | One call for all 2,400 lessons of one author, and the count the person read is the count confirmed | **Chosen** |
| Bulk confirmation by id list only | Simple, but 2,400 ids over five calls and no protection against a selection that changed | Rejected |
| Merge counts in the merge answer only | No new operation; but the dialog must state the counts before the irreversible step | Rejected |
| D67 option B: every imported lesson needs confirmation | Stricter, but the importer would have to confirm his own 2,400 lessons by hand | Rejected by D67 |

## Threats

| Entry point | Threat | Mitigation |
| --- | --- | --- |
| `confirmLessons` | Tampering through instructions: one member spreads many agent-written lessons to everyone | Console only (trust `console`), contributors and maintainers of the project only (never viewers, auditors or agents, R29.10), the count stated and checked, one journal entry per lesson with the confirmer |
| Importer auto-confirmation | Spoofing: mapping a colleague's `user@machine` to oneself to share their lessons as one's own | Grants nothing a member cannot already do with `confirmLesson`; journaled as the importing member's confirmation; the import report counts the lessons confirmed per author |
| Importer auto-confirmation | Tampering through instructions: an agent-written lesson of the importing member spreads to colleagues unread | Agent-recorded lessons are never auto-confirmed (D338) |
| `consoleLogin?step_up=true` | Open redirect through `return_to` | `return_to` must be a console path that starts with one slash; anything else returns to the start page |
| `previewMemberMerge` | Information disclosure of a member's activity counts | Admins only |
| `getSession` with a reason, `TraceNode.restricted` | Others' history read without a trace | The reason is required and journaled (`access.member_history_read`, operation `getSession`); restricted nodes withhold label, attribution, and state |

## Consequences

- The console's six flows have every operation they need; the Frontend engineer builds them against these.
- An importing member's own lessons reach their colleagues at once, except those an agent recorded (D338); lessons
  of agents, placeholders and other authors wait in Lessons to confirm.
- ADR 0026's rule "imported lessons wait for a person's confirmation" now has one exception, the importing member's
  own lessons; ADR 0015's importer sets `recorded_by` and the confirmation for them.
