# ADR 0046: Fields the console reads, parking any claim on accept, and the connector cleanup's roles

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** Software architect (The Architect); approval: the tech lead (Morpheus). Asked by the Frontend
  engineer (Trinity), the Security engineer (The Keymaker) and the tech lead (M843, M856)
- **Applies:** D65, D93, D96, D153, D154, D160, R4, R7.4, R9, R16, R21.5, R26.3, R26.6, R28.7, R29, R34, R35.12 to
  R35.14
- **Amends:** [ADR 0029](0029-parked-claims-after-an-accepted-handoff.md) (a receiver may park on purpose),
  [ADR 0009](0009-identity-tokens-and-authentication.md) (the admin client's roles)

## Context

Building the console, the Frontend engineer found records whose answers lack what the screens show: a claim has no
time it was asked for; a decision no due date; a trace node no journal entry; the claims map no paging and no "who
touched it"; a note section no reason for its last change; a project no archived by or at; a plan no drift flag or
approval time; a lesson no recording time, agent, device or import date, and its list few filters; a device
approval no used time and no lockout signal; withdrawing a claim, a handoff or a request takes no reason; and
`HandoffAccept` cannot park non-git claims while the receiver has a live chat or Cowork session, though a receiver
may want them reserved for a later session. The Security engineer's threat model records D153 (the three roles of
`baton-resource`) and D154 (three `operation.reported` kinds for the connector cleanup), which mcp-auth.md and
events.md do not state yet.

**Forces.** v1 additive: optional response fields, optional request bodies and parameters, enum values. Personal
data stays out of hashed content (ADR 0025): a "who touched" is an attribution resolved at read time, never a copy
in a record. Free text lives in `texts`. A field must answer a fact baton already records; nothing new is measured.

## Decision

1. **Claims:** `Claim.requested_at`, the time the claim was asked for (equal to `granted_at` for a claim granted at
   once; the queue entry's time for one that waited).
2. **Decisions:** no due date. A decision waits until it is taken or withdrawn (R28.7); a due time that changes
   nothing would mislead. The inbox and the console show its age from `created_at`.
3. **Trace:** `TraceNode.entry`, the journal entry (`jre_`) that recorded the node's fact, when the reader may read
   that entry; `null` otherwise.
4. **Claims map:** `getClaimsMap` takes the shared `limit` (default 50, at most 500 nodes, D189, amended
   2026-12-21) and `cursor`, and answers `next_cursor`, in path order; `ClaimsMap.root_claims` lists the claims
   whose pattern covers or overlaps the root the reader drilled into, which no node under it shows (D188); `ClaimsMapNode.recently_touched_by` is the attribution of the latest journaled edit
   under the node within the last 24 hours, beside `recently_touched_at`.
5. **Note sections:** `NoteSection.reason`, the reason of the latest change (`AuthoredText`, `null` for a change
   that needed none).
6. **Projects:** `Project.archived` (`at`, `by`, `reason`), set while the project is archived (ADR 0045).
7. **Plans:** `Plan.approved_at`; `Plan.body_drift` (`detected_at`, `received_sha256`) while the last
   `verifyPlanBody` found a body changed without a revision (R26.6), cleared by the next revision.
8. **Lessons:** `Lesson.recorded` (the full attribution: member, agent, device, session, surface), `recorded_at`,
   and `imported_at` for an imported lesson; `listLessons` takes `kind`, `severity`, `agent`, `imported`, `from` and
   `to` (on `recorded_at`).
9. **Device approvals:** `DeviceApprovalView.state` (pending, approved, denied, expired, used), `used_at` (when the
   device took its token) and `locked` (true once the code was entered wrong too often and the flow must restart;
   the count itself stays on the server).
10. **Withdrawals:** `withdrawClaim`, `withdrawHandoff` and `withdrawRequest` take an optional `WithdrawNote` with a
    reason of up to 500 characters, kept in `texts` and shown to the other party; `withdrawDecision` keeps its
    required reason.
11. **Parking on purpose:** `HandoffAccept.park` (`true`) parks every session-bound claim of the handoff for the
    accepting member, whatever sessions they have, until a session adopts it or it lapses (ADR 0029, claims.md P10
    and P16); git path claims are adopted by the member's next coding session in the project, other claims by their
    next agent session there, a chat or Cowork included. `park` and `session` exclude each other (422).
12. **The connector cleanup (D153, D154).** mcp-auth.md names the three realm roles of `baton-resource`:
    `view-clients`, `manage-users` and `manage-clients`, on the baton realm only; deactivating a member sets the
    watermark of each OAuth client of that member; the cleanup's "unused" means no active connector device and no
    session for 24 hours. events.md adds the `operation.reported` kinds `connector_sessions_revoked`,
    `connector_sessions_not_revoked` and `registered_client_deleted`, with the client id as `target`, attributed to
    `system`.
13. **Choosing an organization at sign-in (D160).** A deployment may hold several organizations, and a person may
    belong to more than one. `consoleCallback` signs in directly when the person has an active membership in one; with
    several (and no `organization` named to `consoleLogin`), it sets the pending sign-in cookie
    `__Host-baton_signin` (5 minutes, no organization; security scheme `consoleSignIn`) and redirects to
    `/choose-organization`, where `listSignInOrganizations` (`GET /auth/organizations`) lists them and
    `chooseSignInOrganization` (`POST /auth/organizations/{slug}:choose`, with the CSRF header) creates the console
    session in the chosen one. A person with no active membership is refused as before (`membership-inactive`).
    Tokens and console sessions stay bound to one organization.

## Options considered

| Decision | Option | Trade-off | Verdict |
| --- | --- | --- | --- |
| A decision's due date | A. None; age from `created_at` | Matches R28.7; nothing to enforce | **Chosen** |
| | B. A due time that only displays | A deadline nobody enforces | Rejected |
| Who touched a path | A. The latest journaled edit's attribution, resolved at read time | No personal data stored again; today's visibility applies | **Chosen** |
| | B. A copy on the claims map rows | A second record of who edited, outside erasure's reach | Rejected |
| Parking on purpose | A. `HandoffAccept.park` | One flag; the existing park and adoption rules | **Chosen** |
| | B. A separate "reserve" operation | A second path to the same state | Rejected |
| Withdrawal reasons | A. An optional `WithdrawNote` on the three operations | Additive; old clients send nothing | **Chosen** |
| | B. Required reasons | Breaks v1 clients | Rejected |
| Several organizations (D160) | A. A pending sign-in cookie and a chooser page | One sign-in at the provider; the console session stays bound to one organization | **Chosen** |
| | B. One sign-in per organization's own address | No chooser, but a person in two organizations signs in twice and needs two links | Rejected |
| | C. Refuse when the person belongs to several | Simple, but D160 asks for the chooser | Rejected by D160 |

## Threats

| Entry point | Threat (STRIDE) | Mitigation |
| --- | --- | --- |
| `ClaimsMapNode.recently_touched_by`, `TraceNode.entry` | Information disclosure about others' edits | Only what the reader may read now; attribution resolved at read time; nothing for erased members but `former member` |
| `DeviceApprovalView.locked` | Brute force of user codes | The lockout itself stays on the server; the view says only that the flow must restart |
| `HandoffAccept.park` | Denial of service: a receiver parks claims to hold them | Parked claims lapse after the policy's maximum hold and the next waiter is granted (P7, P8) |
| `WithdrawNote.reason` | Text that reaches agents | In `texts`, framed with `frame()` |
| `listSignInOrganizations`, `chooseSignInOrganization` | Spoofing: choosing an organization the person does not belong to | Only organizations where the pending sign-in's identity has an active membership (403 `membership-inactive`); the pending cookie lasts 5 minutes, names no organization and reaches only these two operations; the CSRF header on the choice |
| The connector cleanup | Elevation through `baton-resource`'s secret | Three roles on the baton realm only; no `manage-realm` or impersonation (threat model) |

## Consequences

- The console's claim, decision, trace, map, note, project, plan, lesson and device screens show what they need.
- The server fills the new fields from records it already keeps; the claims map's "who touched" reads
  `journal_paths` within the last 24 hours, by the index it already has.
- A receiver chooses to park, so a chat session no longer takes claims its member wanted for a coding session.

## Plan of work

| Owner | Work | Contract |
| --- | --- | --- |
| Backend engineer (Tank) | `listSignInOrganizations`, `chooseSignInOrganization`, the pending sign-in cookie and `consoleLogin`'s `organization` (D160); `Claim.requested_at`, `TraceNode.entry`, the claims map's paging and `recently_touched_by`, `HandoffAccept.park`, the withdraw notes of claims and handoffs, `DeviceApprovalView.state`, `used_at`, `locked` | openapi.yaml |
| Senior engineer (Neo) | `NoteSection.reason`, `Plan.approved_at` and `body_drift`, `Lesson.recorded`, `recorded_at`, `imported_at` and the lesson filters, the withdraw note of requests | openapi.yaml |
| Security engineer (The Keymaker) | The cleanup's roles and watermark as mcp-auth.md states them; the three `operation.reported` kinds | mcp-auth.md, events.md |
| Frontend engineer (Trinity) | The screens that read them | openapi.yaml |

> **Amended by [ADR 0049](0049-organization-sign-in-through-its-own-identity-provider.md)** (2026-12-22): the chooser
> of decision 13 serves deployment provider sign-ins only; a sign-in through an organization's provider opens that
> organization alone.
