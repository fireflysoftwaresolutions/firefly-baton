# ADR 0029: Parked claims after an accepted handoff, and which session receives them

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** the tech lead (Morpheus), D63 (Product owner's review), D65, D66; designed by the Software architect
  (The Architect); Backend engineer (Tank) and Database engineer (Dozer) informed
- **Applies:** D63, D65, D66
- **Amends:** [ADR 0005](0005-lease-model-and-grant-serialization.md), [ADR 0017](0017-sessions-lanes-and-host-sessions.md)

## Context

R35.6 gives the claims of an accepted handoff to the receiver's accepting session. The console and the chat board
(D41 to D43, the design review of 2026-12-21) let a member accept from a browser or from claude.ai at breakfast,
before any coding session is open. As designed, the claims went to that chat or console session, which cannot edit
files and whose lease ends about 70 minutes after its last call (D28): the receiver lost the claims before work
started, and the next waiter got them instead.

Forces:

- **Requirements:** the receiver keeps what was handed over until they can work on it (R35.5 to R35.7); a waiter is
  never starved past the maximum hold (claims.md property 11); others see who holds what (R6.1).
- **Must not change:** mutual exclusion and fencing (NFR-7, R4.7, R4.8), the scope lock and the lock order
  (ADR 0005), database time, the hook budget of a session start.
- **Quality attributes:** one more lease class must not slow the hot paths (the check, the grant, the heartbeat).

## Decision

1. **Which session (D63, D66).** `HandoffAccept.session` may name any live session of the accepting member in the
   handoff's project, other than the sending session. Without it the claims go to the calling session when it is an
   active or idle **coding session** (Claude Code, Codex, an SDK runner), else to the member's latest active or idle
   coding session in that project. A named session that is not eligible answers 409 `session-not-eligible`, the
   same answer for every reason, so the answer reveals nothing about another member's sessions.
2. **Parked claims (D65).** When no such coding session exists, each carried session-bound claim ends transferred
   and a successor is granted with the new lease class `parked`: held by the receiver member, no session and no
   lane, a new fencing token, `lease_end` = accept time + the policy's maximum hold. It stays `granted`, so every
   conflict test, check and candidate query sees it unchanged and it blocks everyone, the receiver's own chat and
   console sessions included. Work item locks go to the member as before.
3. **Adoption.** The receiver's next coding session in the project adopts the parked claims (of its source, plus
   every document, named and activity claim) **inside its session start transaction**, with new tokens and a fresh
   maximum hold, and lists them in its briefing; a coding session that returns from stale does the same in its own
   transaction after the heartbeat. A start adopts at most 50 scopes in the start transaction and the rest right
   after it, in batches of 50.
4. **Serialization.** An accept and a coding session start of the same member in the same project take a **park
   key** (`hashtextextended('baton:park:' || org || ':' || member || ':' || project, 0)`) before any scope lock, so
   one always sees the other's commit and no claim is parked while an eligible session is committed.
5. **Lapse.** A parked claim not adopted by its `lease_end` expires with `ended_reason: handoff_window` in the
   sweeper (partial index `claims_parked_due_ix`), and the next waiter is granted (claims.md P8). The receiver gets
   an inbox item when claims park and when they lapse.
6. **Visibility.** Others see a parked claim as reserved for the receiver after an accepted handoff, with its lapse
   time; the handoff it came from is named only to its sender, its receiver, and admins.

The procedures are claims.md P10 and P16, the schema is data-model.md (`claims.lease_class`,
`claims.parked_from_handoff_id`, `handoffs.claims_parked_until`, the checks and two partial indexes), and the
journal entries are `claim.parked`, `claim.granted` with `via: adoption`, `claim.transferred.reason` and
`handoff.claims_adopted` (events.md).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../architecture/diagrams/handoff-claim-destination-dark.svg">
  <img src="../architecture/diagrams/handoff-claim-destination-light.svg" alt="A claim carried by a handoff goes, on acceptance, to a live session of the receiver that can hold it, with a new token: documents, datasets, folder paths and questions to a chat, Cowork or coding session, files of a git repository to a coding session only. With no such session it parks, reserved for the receiver, until their next session there that can hold it adopts it with a new token, or it lapses after the maximum hold and the next waiter is granted." width="100%">
</picture>

## Options considered

| Option | Trade-off | Verdict |
| --- | --- | --- |
| A. A `parked` lease class on a granted claim (chosen) | Every live query and index works unchanged; two partial indexes and one advisory key added; the receiver's own non-coding sessions are blocked by their parked claims | **Chosen** |
| B. A new claim state `parked` | Clear in the state machine, but every `state = 'granted'` test, the candidate index and the live-pattern trigger would miss it, so a parked claim would block nobody unless all of them change | Rejected: breaks mutual exclusion by default |
| C. Keep the claims carried by the handoff after acceptance, extending its window | No new class; but the handoff would be accepted while the sender still holds the tokens, against R35.6 and R4.8 | Rejected |
| D. A placeholder session for the receiver that holds the claims | No new class; but a session with no device or heartbeat pollutes presence, accounting and the board, and the sweeper would end it as stale | Rejected |
| E. Accept needs a live coding session (D65 option B) | Simplest; but the member cannot accept from the chat at breakfast, which is the flow D63 asks for | Rejected by D65 |
| F. Give the claims to the accepting chat session, with the lapse stated (D63 option B) | No new mechanism; the claims usually lapse before work starts | Rejected by D63 |

## Threats

Reviewed with the threat model's method (STRIDE plus abuse cases); the Security engineer (The Keymaker) reviews at
the next security pass.

| Entry point | Threat | Mitigation |
| --- | --- | --- |
| `acceptHandoff` with `session` | Elevation: put claims into another member's session; information disclosure: probe which sessions exist | Only an eligible session of the accepting member in the project; one 409 answer for every failure |
| `acceptHandoff` without a coding session | Denial of service: park claims to block colleagues with nobody working | Bounded by the maximum hold of the project's policy; visible as reserved with the lapse time; breakable by a lead (P9) |
| Session start and return from stale | Spoofing: a stolen device token starts a session that adopts the claims | The same device and session token checks as any start; adoption is journaled with the session, and revocation ends the session and releases what it adopted |
| Concurrent accept and start | Tampering with the lease state: two sessions adopt, or claims stay parked while a session is live | The park key serializes them; the adoption update is conditional on `state = 'granted' AND lease_class = 'parked'`; properties 15 to 17 of claims.md |
| Claim reads, the claims map, the live stream | Information disclosure: the handoff's context leaks to others through a parked claim | Others get the claim and the receiver's name only; the handoff id only to its sender, receiver, and admins |

## Consequences

- A receiver who accepts from a chat or the console finds the claims in their next coding session's briefing; the
  sender's tokens stop working at the accept, as before.
- A waiter can wait up to one more maximum hold behind a parked claim; the queue answer shows the lapse time.
- Every coding session start reads one partial index (usually no row) and takes one more advisory lock.
- The receiver's chat or console session conflicts with their own parked claims; it cannot edit files, so the
  answer explains rather than blocks real work.
- ADR 0005's lease table gains a fourth class; ADR 0017's session start adopts parked claims.

> **Amended by [ADR 0040](0040-non-file-claims-in-chat-sessions.md)** (2026-12-21): chat and Cowork sessions receive and adopt accepted claims that are not git paths (D93), a console sign-in is never eligible (D99), and adoption keeps `hold_until` at the parked claim's `lease_end` (D68), which corrects decision 3's fresh maximum hold.
>
> **Amended by [ADR 0052](0052-what-a-revocation-ends-and-a-members-email-at-a-join.md)** (2026-12-22, D343): a parked claim belongs to the receiving member, so revoking a device or a token, the sender's or the receiver's, leaves it; it ends by the member's removal (transferred to the successor), the member's release, a break or its maximum hold. A claim that a session of the revoked device adopted is that session's and is released with `device_lost` or `token_revoked`.
>
> **Amended 2026-12-25 (D1127): counts of handoffs.** A count of handoffs counts only the handoffs named to its
> reader by decision 6, as the standup lists them (R31.2): those the reader sent, received, or decided, and every one
> for an admin in the console. The project report's `handoffs` (R31.3, AC-114) is such a count, so a lead who is no
> party to a handoff does not find it there, and two readers of one report can read different counts. A count of
> others' handoffs names them by difference: two windows, or two `as_of` reads, a day apart differ by one handoff
> between two other people, and a declined or withdrawn one tells that someone refused work or took it back. A count
> of every handoff of a project (rejected for v1) would first need: a new decision that a handoff's existence is
> shown beyond its parties and admins, and to whom (the project's leads, ADR 0045), with the Product owner's reading
> of AC-114; only accepted handoffs in it, whose parked claims others already see reserved for the receiver, never
> proposed, declined, withdrawn, or expired ones; the Security engineer's threat entry for differences of windows and
> `as_of` reads, with its mitigation (a coarser window or a minimum count); and a contract field of its own beside
> `handoffs`, so no client mistakes one count for the other.
