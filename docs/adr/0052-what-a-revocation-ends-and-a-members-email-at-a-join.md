# ADR 0052: What a revocation ends, the receiver's notice, and a member's email at a join

- **Status:** Accepted
- **Date:** 2026-12-22
- **Deciders:** Software architect (The Architect); approval: the tech lead (Morpheus). The Security engineer (The
  Keymaker) reviewed decisions 1 and 3 (M2004, answering M2001), and his four conditions are in decision 3. The
  Product owner settled OQ-120 as D340. Asked by the Business analyst (The Oracle) through the gaps of requirements
  version 16 (OQ-119, OQ-120, OQ-123, OQ-124)
- **Applies:** D323, D340, D341, D342, D343, R17.4, R35.5, R35.13, R35.14, R61.3, R61.6, R61.9, UC-21, UC-22, AC-376
- **Amends:** [ADR 0049](0049-organization-sign-in-through-its-own-identity-provider.md) (decisions 3, 5 and 7),
  [ADR 0029](0029-parked-claims-after-an-accepted-handoff.md) (what ends a parked claim)

## Context

Version 16 of the requirements left four questions open:

1. **OQ-119.** The claim state machine releases a granted or parked claim when "a device is lost or a token
   revoked." But a parked claim belongs to the receiving member, with no session, device or token (R35.13), and
   nothing says which revocation ends it. D323 speaks only of the claims a revoked device's sessions hold, a pending
   handoff's carried claims included. Two rules that cover one event must say the same thing.
2. **OQ-120.** When a revocation takes claims out of a pending handoff (D323), the receiver learns of it only when
   they open the handoff. The Product owner decided (D340) that the receiver gets one inbox notice that names the
   claims and the reason.
3. **OQ-123.** ADR 0049 decision 7 still says a test sign-in shows "the member it links to." D320 replaced those
   words: a test names the member that a sign-in with that identity would reach, and links nobody.
4. **OQ-124.** Email never links (ADR 0049 decision 3, AC-376): an unlinked identity whose email matches a member is
   a new person. With domain joining on, a mapped group or an invitation, that person joins as a second member
   with the same email. Invitations, mentions and the chooser's "You signed in as `lea@acme.example`" (R17.7) then
   cannot tell the two apart, and nobody tells the admins.

**Forces.**

- **Requirements:**
  - R17.4: a revoked token fails on every replica within 5 seconds. Revoking a device or a token ends its sessions
    and releases what they hold, carried claims included (D323).
  - R35.5: a carried claim stays granted to the sender until the handoff ends.
  - R35.13 and R35.14: a parked claim has no token, and the receiver's next eligible session adopts it.
  - UC-22: removing a member transfers their work to a successor.
  - R61.6: people join only by an invitation, a verified domain or a mapped group.
  - R61.9: a member is an issuer and a subject, never an email.
- **What must not change:**
  - A parked claim carries no fencing token.
  - Email never links an identity to a member.
  - Journal payloads hold no email, no issuer and subject pair, and no claim that a provider sent.
  - Text reaches agents only through baton's fixed words.
  - The lock order is the park key, then the scopes in ascending order, then the handoff row (claims.md P10).
- **Quality attributes:**
  - Every claim ends for one stated reason, which the journal records.
  - A stolen device cannot keep or regain claims after its revocation.
  - A person never has two members in one organization.
  - Nothing new lets anyone flood an inbox.

## Decision

No diagram: each decision is a rule over records that already exist, and the tables below show it more exactly than
a picture would.

### 1. A revocation ends what the revoked credential holds (D343, D323)

Revoking a device (for either reason of `device.revoked`) or one token ends the sessions that use it. In the same
transaction it revokes their tokens and releases every live claim those sessions hold, whether session-bound or
connector, and whether or not a pending handoff carries it. What belongs to the member and to no session stays.
This one rule replaces both the state machine row and D323's wording:

| Claim | Who holds it | On the revocation | What else ends it |
| --- | --- | --- | --- |
| Granted to a session of the revoked device or token | that session | `released`, `ended_reason` `device_lost` or `token_revoked` | release, lease, maximum hold, break |
| Carried by such a session in a proposed or acknowledged handoff | that session (the sender) | `released` as above; it leaves the handoff, which keeps its state, items, runs and context | accept, decline, withdraw, expiry |
| Adopted from a parked claim by such a session | that session | `released` as above | as for any granted claim |
| Parked for the receiver of an accepted handoff | the receiving member | stays | the member's removal (transferred to the successor, UC-22), the member's release, a break, the maximum hold counted from the acceptance |
| A member-bound work item lock | the member | stays | the member's removal, release, its lease, a break |
| Held by a session of another device | that session | stays | as for any granted claim |

- **Reasons.** `device_lost` covers a device revoked for either reason; `token_revoked` covers one token. Both are
  already allowed in `claims.ended_reason`. A revocation never records `session_end`, so the journal names the
  revocation as the cause.
- **An accept that races the revocation.** Both take the claims' scope locks before the handoff row, so they
  serialize on the scopes. If the accept commits first, the claims are transferred or parked: they then belong to
  the receiver, and the revocation leaves them. If the revocation commits first, the claims leave the handoff
  before the accept reads it. Either way, who holds a claim at the moment of the revocation decides its fate. This
  is the same rule from both sides.
- **The stolen device.** The device's tokens are revoked in the same transaction, so no session of that device can
  adopt a parked claim afterwards. A parked claim has no fencing token, so nobody can write with it, and its own
  lease and maximum hold still bound it. A handoff that a stolen device accepted while parking its claims leaves
  them with the person, inside the period that `token.compromise_reported` names. The person can release them.
- **The journal.** Each claim gets a `claim.released` entry with `reason`, `device` or `token`, and `handoff` for a
  carried claim. Each handoff that loses claims gets one `handoff.claims_released` entry with its `after`, whose
  `claims` no longer list them and whose `version` moves. `device.revoked` gains `claims_released`. The order of
  steps is in [claims.md](../architecture/claims.md#p13-session-end-staleness-revocation) P13.

### 2. The receiver is told once per handoff (D340)

In the revocation's transaction, each pending handoff that lost claims gives its receiver one inbox item of kind
`notice`: `ref_type` `handoff`, `ref` the handoff, and for a team one item per member under one `group_key`. Its
summary uses baton's fixed words. It names the first 5 resources through `sanitize_inline()`, then the count, and the
reason, naming the claims' device or session, never the receiver's, such as "2 claims left Ben Okafor's handoff
because Ben Okafor's device ben-xps was reported lost: `report.md` §Findings, `sales/2026-q4`." The wording varies
(requirements R17.4, from the UX designer):

- a device reported lost: "because Ben Okafor's device ben-xps was reported lost";
- a device revoked for its other reason: "because Ben Okafor's device ben-xps was revoked";
- one token: "because the token of Ana Ruiz's session on ana-mbp was revoked";
- one claim: "1 claim left Ben Okafor's handoff because …";
- past 5 resources: "and N more"

The notice's sheet has one action, Open the handoff, and the handoff's row in the receiver's Inbox counts, of the
claims the handoff carried when it was proposed, those revocations took out, with the journal's verb (D356):

- some of them: "2 of 7 claims released; the work and the context stay"
- all of them: "All 7 claims released; the work and the context stay"
- a handoff that carried one: "Its claim was released; the work and the context stay"

It has no `reason` text, since no person wrote one. The existing kind needs no contract change, and the live event
`io.firefly.baton.inbox.item_added` carries it.

### 3. A member's email never makes a second member (D342, D353)

At a sign-in through the organization's provider, take an identity that links to no member and would join by an
invitation, a verified domain or a mapped group. If its verified email equals the email of an active or deactivated
member of the organization (D353), it joins nobody. The person reads "Ask an Acme admin for a link." (`/sign-in?problem=link-required`). The
way for that person is a link (ADR 0049 decision 3), never a second member. With the Security engineer's
conditions:

- **After every check.** The refusal comes only after the signature, the common checks and the kind's checks have
  all passed, and it uses only the kind's verified email (Entra ID `email` with `xms_edov`, Google Workspace
  `email_verified` with `hd`, `oidc` `email_verified`). An unverified email never blocks and never joins.
- **Every route but a link.** It applies to the invitation, verified domain and mapped group routes alike.
  `createInvitation` answers 409 `already-member` for an email that an active or deactivated member holds, so the
  invitation route cannot reopen the double member; for a deactivated member the admin is told to reactivate them
  and link the new identity (D355).
- **The comparison.** The whole address, trimmed, NFC and case-folded. One function compares emails for invitations,
  for joins and for this check. A deactivated member's email blocks like an active member's, so a returning person
  is reactivated by an admin and linked, never doubled (D353); an erased member has no email and does not block.
- **The journal.** `sign_in.refused` with reason `email_of_member`, and `member` set to the active or deactivated
  member who holds the email. That is baton's own knowledge after every check passed. The entry holds no identity
  value: no `oid`, `sub`, issuer string or email.
- **The admins.** Every admin gets one inbox notice per member, per provider, per day, of kind `notice`. It names the
  member and the provider's kind, never the identity: "An Entra ID identity with Lea Park's email tried to join Acme.
  If it is theirs, send them a link from People." For a deactivated member it reads "An Entra ID identity with Raj
  Mehta's email tried to join Acme. Raj Mehta is deactivated: if it is theirs, reactivate them in People, then send
  them a link." (D357). The daily bound keeps a provider's admin from flooding the inbox.
- **What it reveals.** Unlike the answer "Ask an Acme admin for an invitation." this one tells the person that a
  member holds that email, but only a person that the organization's own provider verified for that address. The
  organization's admins already see members' emails.

### 4. A test names the member a sign-in would reach (D341)

ADR 0049 decision 7 now reads: a test shows what arrived, and what a sign-in with that identity would do. That means
the member it would reach (the one it is already linked to, if any), or how it would join, or that it would be
refused or join nobody, and the teams its groups map to. A test links nobody, even an identity whose email matches a
member (R61.3, R61.9, D320).

## Options considered

| Decision | Option | Trade-off | Verdict |
| --- | --- | --- | --- |
| 1 | **The revoked credential's sessions and what they hold, carried claims included; parked claims and locks stay** | One rule, keyed on who holds the claim at the moment of the revocation; matches D323 and needs no new state | **Chosen** (D343) |
| 1 | A revocation also releases the member's parked claims and member-bound locks | Stricter, but it punishes the receiver for the sender's lost laptop, frees claims no device can use, and contradicts R35.13's "belongs to the member" | Rejected |
| 1 | As chosen, plus releasing parked claims when the device is reported compromised | Covers a stolen device that accepted a handoff, but parked claims carry no token and stay bounded by their maximum hold, and the person can release them; a second rule for a rare case | Rejected |
| 2 | **One `notice` per handoff and receiver, in fixed words** | No contract change; one item however many claims left | **Chosen** (D340) |
| 2 | A new inbox kind `handoff_changed` | Clearer filtering, but it changes `InboxItem` in openapi.yaml, mcp-tools.json and the table check for one notice | Rejected |
| 3 | **Refuse the join and point to a link** | No two members per person; the link already exists for this move | **Chosen** (D342) |
| 3 | Join as a second member and tell the admins | Nobody is blocked, but invitations, mentions and the chooser cannot tell the two apart, and the admins must merge afterwards | Rejected |
| 3 | Link the identity to the member by email | No friction, but it lets any identity with a matching email take over a member: the attack R61.9 and OQ-110 rule out | Rejected |

## Threats

| Entry point | Threat | Mitigation |
| --- | --- | --- |
| `revokeDevice`, `revokeToken` | Elevation: a stolen device keeps or regains claims through a pending handoff or by adopting parked claims | Carried and adopted claims are released; the tokens are revoked in the same transaction, so no adoption follows; parked claims carry no token and keep their maximum hold |
| `revokeDevice`, `revokeToken` | Denial of service: a revocation releases a colleague's parked claims | Parked claims belong to the receiving member and stay (decision 1) |
| The receiver's notice | Tampering through instructions: resource names in a notice reach an agent | Fixed words; resource names through `sanitize_inline()`; no free text |
| `/auth/callback` join | Spoofing: an identity with a member's email joins as a second member, or links to the member | Refused after every token check; the email never links; admins told |
| `/auth/callback` join | Information disclosure: the refusal shows that an email belongs to a member | Only to a person the organization's own provider verified for that address; accepted |
| The admins' notice | Denial of service: a provider's admin floods the admins' inboxes with sign-ins | One notice per member, per provider, per day; `sign_in.refused` keeps its bound of 60 per organization per hour |
| `createInvitation` | Spoofing: an invitation to a member's email lets a new identity join as that person | 409 `already-member` |

## Consequences

- Every claim that a revocation ends names the revocation in the journal. A pending handoff keeps its state and
  shows the claims it lost, and its receiver is told once.
- A receiver's parked claims survive the sender's lost device. Only the receiver, an admin's break, the member's
  removal or the maximum hold ends them.
- A person never holds two members in one organization through a join. An admin sees each refused attempt and sends
  a link when it is the same person.
- The requirements change in four places, which the tech lead routes to the Business analyst:
  - the claim state machine row "Member removed, device lost, token revoked" splits into "granted: the holding
    session's device or token revoked → released" and "granted, parked: member removed → transferred (UC-22)";
  - UC-21 step 3 gains the receiver's notice (D340);
  - R61.6 gains the refusal of a member's email, and `createInvitation`'s refusal;
  - a new acceptance criterion and edge case cover OQ-124 with domain joining on.

## Plan of work

1. **Senior engineer (Neo):** in `contracts/openapi.yaml`, apply the `link-required` and `already-member` problem
   types, the `consoleCallback` and `createInvitation` lines, and the import changes, then run redocly lint and
   `tools/check_mcp_tools.py`. In `baton_protocol.problems`, add the three slugs (M2028).
2. **Backend engineer (Tank):** build decisions 1 and 2 against claims.md P13: the ended reasons, the lock order,
   `handoff.claims_released` and the notice. Tests: a revocation while a handoff is pending releases its carried
   claims with `device_lost` and leaves the handoff `proposed`; an accept that commits first keeps the claims parked
   after the revocation; a parked claim survives the sender's and the receiver's device revocations; one notice per
   handoff.
3. **The engineer who builds organization sign-in:** build decision 3 at the join step of `/auth/callback` and in
   `createInvitation`, with one email comparison. Tests: an identity with Lea's verified email and domain joining
   on joins nobody, reads `link-required`, journals `email_of_member` with Lea's member, and sends one notice per
   admin per day; an unverified email joins nothing under the existing rules; a deactivated member's email blocks
   the same way (D353), and an invitation to it answers `already-member` (D355).
4. **QA engineer (Mouse):** the end-to-end case of OQ-124 with Keycloak's Entra ID stand-in.
