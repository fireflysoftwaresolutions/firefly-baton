# ADR 0051: Refused sign-ins in the journal, emulated issuers over http, the window when a provider becomes required, lock changes in the journal, and the session-start text

- **Status:** Accepted
- **Date:** 2026-12-22
- **Deciders:** Software architect (The Architect); approval: the tech lead (Morpheus). Asked by the QA engineer
  (Mouse, AC-385), the Security engineer (The Keymaker, the issuer pattern and the window), the Database engineer
  (Dozer, the backfill of `member_identities`), the Code reviewer (Seraph, finding 1 of the review of state
  verification) and the Performance analyst (The Merovingian, the session-start text on the NFR-6 data set)
- **Applies:** D307, D325 to D330, D376, R6.2, R24.3, R29.4, R29.6, R50.8, R61.1, R61.8, R61.10, AC-56, AC-381, AC-385
- **Amends:** [ADR 0049](0049-organization-sign-in-through-its-own-identity-provider.md) (decisions 2, 10 and 15),
  [ADR 0035](0035-determinism-and-state-verification.md) (decision 7)

## Context

The first builds of organization sign-in and state verification met six places where a contract says too little or
something that does not hold:

1. **A refused sign-in leaves no record (AC-385).** AC-385 says the organization's journal records each refused
   sign-in with its reason and without the token. [events.md](../../contracts/events.md) has no entry type for it,
   so the QA engineer's scenario `e2e/org_sign_in/test_token_checks.py` waits for one.
2. **The emulated `oidc` provider cannot be created (D307).** `IdentityProviderCreate.issuer` and
   `IdentityProviderUpdate.issuer` have the pattern `^https://`. The `acme-oidc` realm of the emulation (ADR 0049
   decision 15) is served over plain http, so the API refuses it before the server's own rule
   (`baton.identity.emulation.insecure-issuers`, dev and test profiles only) can accept it.
3. **Requiring the provider suspends members at once.** ADR 0049 decision 10 counts a sign-in through the
   deployment provider as accepted only while the organization does not require its own. The moment an admin
   requires it, the deployment provider sign-ins every member made last week stop counting, and a member whose last
   sign-in through the organization's provider is older than the window is suspended at once, with no notice 2 days
   before (`identity/domain/sign_in_policy.py`, `suspension()`).
4. **The catalog names a writer that writes nothing.** `member.identity_linked` lists "the migration's backfill" as
   a writer and `backfill` as a `via`; the backfill of `member_identities` (revision 0047) writes no journal entry,
   as the data revisions 0035 and 0038 do not: the row's `linked_via = 'backfill'` and the revision are the record.
5. **A lock that ends while the item is not in progress is not in the item's journal (finding 1, High).** The
   `work_items` family verifies `lock_claim`, which the state side reads from the item's granted `item:` claim. When
   the lock expires, is broken or released, or moves to another claim, while the item is ready, in review or
   blocked, no entry of the item carries `after`, so the fold keeps the old claim id and `verifyState` reports a
   difference that is not real (reproduced on PostgreSQL 17: expire the lock of a blocked item through
   `sweep_scope`, then verify).
6. **Two limits for one text.** The session-start hook answer's context is the briefing plus the session handle and
   one line on what is checked. On the NFR-6 data set it is about 1,290 characters: over the hook answer limit of
   1,200 ([overview](../architecture/overview.md#performance-budgets)) and under the briefing's 2,000 (R29.4). The
   server builds the briefing to 2,000 and then cuts the whole text to 2,000 from the end
   (`integration/hooks/commands.py`), so a full briefing loses the session handle and the line on what is checked.

**Forces.**

- **Requirements:** R61.1 and AC-385 (a refusal journaled with its reason, without the token); R61.10 and AC-381 (a
  notice 2 days before the tokens stop); R61.8 (requiring the provider is a hardening step); R24.3 and R50.8 (state
  verification agrees on normal use); R29.4, R6.2 and AC-56 (the briefing's order and its 2,000 characters).
- **What must not change:** no personal data and no provider text in a payload (AGENTS.md, ADR 0049 decision 7);
  every state change journals in its own transaction; the canonical content of version 1 entries; the prod profile
  refuses every `baton.identity.emulation.*` setting; a lock decision uses database time only; the hook start path.
- **Quality attributes:** the journal of an organization cannot be flooded from outside it; a hardening step never
  revives a suspended member; the nightly verification fails only on a real difference; the agent always learns its
  session handle and what baton does not check.
- **Constraints:** the e2e scenario finds the refusal type by a name holding `sign_in` and `refused` and checks that
  the payload names `audience` and no email; the `work_items` fold keeps the `after` of a subject's latest entry
  (ADR 0035 decision 8); `openapi.yaml`, `mcp-tools.json` and `data-model.md` belong to other lanes right now, so
  their lines go to their owners.

## Decision

### 1. `sign_in.refused` records a refused sign-in (D326, AC-385)

A **refused sign-in** is a callback of `/auth/callback` whose `state` names a live login attempt and that opens no
console session. It is journaled as `sign_in.refused` on the organization chain of the organization the attempt is
bound to, in its own transaction after the refusal:

- **Subject:** the `identity_provider` when the attempt went to the organization's provider; the `org` when it went
  to the deployment provider. A deployment provider refusal is journaled in each organization whose rule refused it
  (`provider_required`, `second_factor_required`); an attempt bound to no organization (no hint, no link, no step-up
  session) is journaled nowhere, and only its attempt id reaches the log.
- **Payload:** `attempt: uuid` (the login attempt, which the request log also names), `purpose: sign_in|step_up|link|broker`
  (a test's outcome stays `identity_provider.tested`), `provider?: uuid` (null for the deployment provider),
  `reason` (below), and `member?: uuid`. `member` is baton's own knowledge only: the member the attempt is bound to
  (step-up, link), or the member an ID token links to after every check passed: the signature, the checks common to
  every kind and the kind's own (ADR 0049 decision 2). A token that failed any of them, another `tid` or a guest
  included, names nobody, since none of its claims is trusted.
- **The reason** is one of baton's fixed words: `provider_error` (the provider answered the authorization request
  with an error), `token_request` (the code exchange failed), `iss_parameter` (RFC 9207), `signature` (an algorithm
  other than RS256, PS256 or ES256, a `kid` outside that provider's key set, or a signature that does not verify),
  `issuer`, `audience` (`aud` or `azp`), `expired`, `not_yet_valid` (`nbf` or `iat` beyond the leeway), `nonce`,
  `auth_time`, `tenant`, `token_version`, `guest`, `hosted_domain`, `secret_ended`, `provider_required`,
  `second_factor_required`, `not_a_member`, `member_inactive`, `identity_linked_elsewhere` and `subject` (an ID
  token that names no subject: `sub`, or for Entra ID `oid`; D376). The provider's error
  code, its `error_description` and every claim that arrived stay out, as ADR 0049 decision 7 says for provider text.
  No email, `login_hint`, client address, user agent, `state`, authorization code or the provider's `error`
  parameter is in the payload; the attempt id is a record id, not a secret.
- **Who reads it:** the organization chain's readers: admins and auditors through `listJournalEntries` and the live
  stream, and the member it names on the live stream (`member=me`).
- **Flood bound:** at most 60 `sign_in.refused` entries per organization per hour of database time. Beyond them the
  refusals of that hour are counted, and the hourly job journals one `sign_in.refusals_counted` (subject `org`,
  `from: time`, `until: time`, `counts: {reason: int}`, `providers: [uuid]`). A callback whose `state` names no live
  attempt journals nothing, and each attempt is refused at most once, because the callback consumes it.

> **Amended by [ADR 0052](0052-what-a-revocation-ends-and-a-members-email-at-a-join.md)** (2026-12-22, D342): the
> reasons gain `email_of_member`, an identity that links to no member and would join with a verified email an active
> member holds; its `member` is that member.

### 2. An http issuer only for the emulation's hosts (D307, D327)

The schemas of `IdentityProviderCreate.issuer` and `IdentityProviderUpdate.issuer` accept `^https?://`. The server
then answers 422 `validation` at `/issuer` for an http issuer unless its host, lowercased and without the port, is
listed in `baton.identity.emulation.insecure-issuers`. Only the dev and test profiles may set that setting; the prod
profile refuses to start with any `baton.identity.emulation.*` set, so in production every http issuer answers 422
exactly as before. The same check runs on staged settings and at every fetch (`adapters/oidc/fetcher.py`,
`checked_url`), so a setting removed later fails the provider's next test instead of reaching an http host.

### 3. Requiring the provider never moves a deadline (D328, R61.10)

`organizations.sign_in_required_since` records when the organization last started requiring its provider (null
while it does not). While the provider is on, a member with an identity at it stops working at

```text
deadline = max(L_provider, L_deployment_counted, turned_on_at) + window
L_deployment_counted = L_deployment                                while the organization does not require its provider
                     = least(L_deployment, sign_in_required_since) while it does
```

where `L_provider` is the latest `last_sign_in_at` of the member's identities at the organization's provider (their
`linked_at` when they have none), `L_deployment` the `last_sign_in_at` of their deployment provider identity in this
organization, and `turned_on_at` the provider's latest turn-on. In words: a deployment provider sign-in accepted
before the requirement keeps counting, none after it does, and the window never starts before the provider was
turned on. The notice goes 2 days before the deadline, or at once when less than 2 days remain when the deadline is
set. `org.sign_in_policy_changed` carries `required_since`.

Requiring the provider therefore changes no member's deadline and suspends nobody at once, and it revives nobody:
a member suspended before the requirement keeps an `L_deployment` older than the window, so `least` leaves it old.
An MCP access token's `auth_time` is baton's record of the sign-in it came from (D308) and is compared the same way.

> **Amended** (2026-12-22, D347, OQ-122): before an admin saves a shorter window, the Sign-in page reads
> `previewSignInPolicy` (`GET /v1/organization/sign-in/policy:preview?suspend_after_days=`), which counts by this
> decision's rule the members the window would stop at once (deadline already past) and warn at once (deadline within
> 2 days), and names up to 20 of those stopped; zeros while the provider is off.

### 4. Data migrations write no journal entries (D325)

`member.identity_linked` is written by `/auth/callback` and the link's callback only; its `via` loses `backfill`.
The backfill of revision 0047 writes rows with `linked_via = 'backfill'`, and that column with the revision is the
record, as for the data revisions 0035 and 0038.

### 5. `item.lock_changed` journals the item's `after` when its lock ends or moves (D329, R24.3, R50.8)

Every transaction that changes an item's `lock_claim` journals that item's `after`. When the transaction journals no
other entry of the item with `after` (an `item.transitioned` of `lock_expired`, a release by `transitionItem`, an
`item.assigned` of a handoff), it writes `item.lock_changed` on the item's chain, in the same transaction as the
claim's own entry:

- **Payload:** `cause: expired|broken|released|transferred`, `claim: uuid` (the lock claim that ended),
  `successor?: uuid` (with `transferred`: the claim that holds the lock now; a lock moves to a new claim on a
  handoff's acceptance, on a member's removal, and when a handoff that carried it gives it back, R35.7, from a
  decline, a withdrawal, the handoff's expiry or the window's end met in any scope operation), `lock_holder?: uuid` (the member who
  held it), and `after`.
- **Version:** the item's `version` does not move: `lock_claim` is coordination's, read from the claim, not a field
  of the item's row, and a lock that runs out must not make a person's next edit of the item answer 412. `after`
  carries the version the item has. ADR 0035 decision 7 still holds: a version moves only in a transaction that
  journals the subject's `after`; this is the other direction, an `after` without a version change.
- **Attribution and trust:** those of the claim's end: `system` for an expiry, the breaker for a break, the caller
  for a release or a transfer.

The work context writes it in the unit where coordination ends the claim, through `WorkService._record`, from one
fact coordination raises for every end or move of an `item:` claim (today only `ItemLockExpired` exists).

### 6. The session-start text has one limit, 2,000 characters, and a fixed cut order (D330, R29.4)

The text of a `session.start` answer is the briefing: at most 2,000 characters as a whole, the session handle and
the line on what is checked included. Every other hook answer keeps 1,200 (600 for the conflict part, R6.2). The
1,290 characters of the NFR-6 data set are within the limit. When the text is over, it is cut in this order, each
step only while it is still over:

1. The fixed lines are never cut: the header, `baton session: ses_…`, the line on what is checked (or the hook-less
   host's line, or the uncoordinated line), and each section's title with its count. The briefing's sections get
   2,000 minus these lines.
2. Framed texts shrink, by halves, down to 40 characters each.
3. Each list shows one entry fewer at a time, every list together, down to one entry, followed by `and N more`.
4. Whole sections collapse to their title and count (`Other live sessions: 4, not shown`), in this order: other live
   sessions, the member's Now items, recorded decisions (R29.5), the note's current state, the lessons, the items
   locked by others. Pending handoffs for this member and claims by others overlapping the session's place never
   collapse: they are what keeps the agent from losing work or colliding.
5. Last, whole lines drop from the end of the sections, never from the fixed lines, and a line is never cut inside,
   so no frame loses its closing mark.

The display order stays R29.4's. A lesson that collapsed out of the text is not in the answer's `lessons` and
writes no `lesson.recalled`, since the agent did not see it; it may come at the next hook answer.

## Options considered

| Question | Option | Trade-off | Verdict |
| --- | --- | --- | --- |
| Refused sign-ins (D326) | A. `sign_in.refused` on the organization chain, fixed reasons, `member` only from baton's own knowledge, 60 per hour then counted | Admins see attacks and broken settings in the journal; nothing from an untrusted token or the provider enters it; outsiders cannot flood the chain | **Chosen** |
| | B. `identity_provider.sign_in_refused` for organization providers only, without a bound | Fewer rules, but `provider_required` and second factor refusals of break-glass (R61.8) stay out, and two requests per entry fill a chain | Rejected |
| | C. `access.refused` with a new reason | No new type, but its subject is a target and its reasons are authorization outcomes; a sign-in has neither | Rejected |
| http issuers (D327) | A. `^https?://` in the schema; the server allows http only for `insecure-issuers` hosts, which production cannot set | The e2e suite creates the provider through the real API; production keeps https only, enforced by the profile | **Chosen** |
| | B. Keep `^https://` and seed the e2e provider through SQL | No contract change, but the create path of AC-385's provider goes untested | Rejected |
| | C. TLS on the e2e Keycloak with a test CA | The most realistic, but a CA, a trust setting and certificate renewal in the harness for no gain in what is proven; D307 already chose the setting | Rejected |
| The window when required (D328) | A. `sign_in_required_since`; deployment sign-ins count up to it; never before `turned_on_at` | Requiring moves no deadline, suspends nobody at once and revives nobody; one column | **Chosen** |
| | B. Every linked member's window restarts at `sign_in_required_since` | Simplest, but a member already suspended (perhaps someone who left) works again for a whole window after a hardening step | Rejected |
| | C. A per-member notice time that gates suspension | Covers every cause, but a token check then depends on when a job ran, and it adds a per-member read to every check | Rejected |
| The backfill (D325) | A. No entries from data migrations; the row and the revision are the record | One rule for every data revision; no burst of entries at upgrade | **Chosen** |
| | B. One `member.identity_linked` per backfilled row | An entry per member, but the revision would write the journal outside the service that owns it, and 0035 and 0038 do not | Rejected |
| Lock changes (D329) | A. `item.lock_changed` with `after`, version unchanged, only when nothing else journals the item | The fold agrees on normal use; the item's journal says what happened to its lock; no 412 on a person's next edit | **Chosen** |
| | B. The fold derives `lock_claim` from the claims family | No new type, but the fold re-implements the state's derivation, so a bug in both agrees with itself | Rejected |
| | C. Drop `lock_claim` from the verified fields | Nothing to build, but the link between an item and its lock is no longer verified | Rejected |
| Session-start text (D330) | A. 2,000 for the whole text, fixed lines kept, sections collapse in a fixed order | The agent always gets its handle, what is unchecked, its handoffs and the overlapping claims; one deterministic rule (ADR 0035 decision 5) | **Chosen** |
| | B. 1,200 for every hook answer | One number, but the briefing of R29.4 does not fit on the NFR-6 data set | Rejected |
| | C. 2,000, cut from the end as now | Nothing to build, but a full briefing loses the session handle and the safety line | Rejected |

## Threats

Modeled with the Security engineer's rules of ADR 0049 and reviewed by him (M1938, answered in M1947): he approved
the rows, and his three additions are in them (what never enters a refusal entry, which member a refusal names, and
the off and on residual). The [threat model](../security/threat-model.md) is his to update.

| Entry point | Threat (STRIDE) | Mitigation the contract carries |
| --- | --- | --- |
| EP-3 `/auth/callback`, refused sign-ins | Information disclosure: the refusal entry carries an email, a provider's text or a token's claims into a hashed, exported journal | Fixed reason words only; no email, `login_hint`, client address, user agent, provider code or claim; the attempt's `state`, the authorization code and the provider's `error` parameter are never in the entry, and the attempt id is a record id; `member` only from baton's own knowledge: the attempt's bound member, or the member an ID token links to after the signature, the common checks and the kind's checks all passed (another `tid` or a guest names nobody) |
| EP-3 `/auth/callback`, refused sign-ins | Denial of service: an outsider fills an organization's chain with refusals: anyone may start `/auth/login?organization=<slug>` and spend the attempt on a bad callback, so entries are attacker-triggerable | Only a callback whose `state` names a live attempt bound to an organization is journaled; each attempt once; at most 60 entries per organization per hour, the rest counted in one hourly `sign_in.refusals_counted` by reason and provider, so a flood cannot hide that real refusals happened, only their order (accepted residual, Low); `/auth/login` stays rate limited |
| EP-3 `/auth/callback`, refused sign-ins | Repudiation: an admin cannot tell an attack from a broken setting | The reason and the provider in every entry; the attempt id joins it to the request log |
| EP-27 provider settings, EP-28 fetches | Elevation, tampering: an http issuer in production lets a network attacker speak for a provider | http only for hosts in `baton.identity.emulation.insecure-issuers`; the prod profile refuses to start with it set; checked at write, on staged settings and at every fetch |
| EP-1, EP-10 tokens while the provider becomes required | Denial of service: requiring suspends members at once without the notice | A deployment provider sign-in counts up to `sign_in_required_since`; the window never starts before `turned_on_at`; the notice at once when less than 2 days remain |
| EP-1, EP-10 tokens while the provider becomes required | Elevation: requiring revives a member who was suspended, such as someone who left | `least(L_deployment, sign_in_required_since)` keeps an old sign-in old; the rule never adds time to a suspended member |
| EP-27 turning the provider off and on | Elevation: turning the provider off and on again restarts every member's window at `turned_on_at`, so a suspended member (someone who left) works again for one window | Turning off already lifts the window (D303); both writes need a fresh sign-in and a reason and are journaled; turning off is refused while the provider is required (accepted residual, Low) |
| `verifyState` | Repudiation: a real difference hidden among false ones that teams learn to ignore | `item.lock_changed` makes the fold agree on normal use, so a difference is a real one |
| EP-2 hook answers | Tampering: a long briefing pushes out the line that says what baton does not check | The fixed lines are never cut; sections collapse first |

## Research

| Claim | Version | Source | Checked | Kind |
| --- | --- | --- | --- | --- |
| `suspension()` counts a deployment provider sign-in only while the organization does not require its provider | the working tree of `feat/platform-foundation` | `packages/server/src/baton_server/identity/domain/sign_in_policy.py` | 2026-12-22 | primary (code) |
| The fetcher allows http only for hosts in the insecure issuers, compared lowercased without the port | same | `packages/server/src/baton_server/identity/adapters/oidc/fetcher.py`, `checked_url` | 2026-12-22 | primary (code) |
| `Item.lock_expired` returns no event unless the item is in progress, and the state side reads `lock_claim` from granted `item:` claims | same | `work/domain/items.py`, `journal/adapters/persistence/state.py` | 2026-12-22 | primary (code) |
| The session-start answer cuts the briefing plus the handle and the check line to 2,000 from the end | same | `integration/hooks/commands.py`, `knowledge/domain/briefing.py` | 2026-12-22 | primary (code) |
| A blocked item's expired lock makes `verifyState` report `lock_claim` | PostgreSQL 17 | the Code reviewer's probe `test_probe_lock_expiry.py` and `probe1.log` | 2026-12-22 | primary (run) |

Could not verify:

- How many characters Claude Code 2.1.353 and Codex 0.177.4 keep of a hook's `additionalContext`: the recorded host
  fixtures hold shorter texts. Both limits here are far below what the hosts are known to pass through, and the
  fixture tests of [hooks.md](../../contracts/hooks.md) would show a cut.

## Consequences

- Admins and auditors see every refused sign-in of their organization with its reason; AC-385's scenario finds one
  type, `sign_in.refused`, whose payload names `audience`.
- The emulated `acme-oidc` provider is created through the real API; production behaves as before.
- Requiring a provider is safe to do on any day: nobody is suspended by it, and nobody comes back by it. Shortening
  the window can still suspend members at once; the admin does it with a fresh sign-in and a reason, and the console
  should say how many members it stops (a follow-up for the tech lead).
- The `work_items` family agrees after expiries, breaks, releases and transfers of locks; the nightly check fails
  only on a real difference.
- The session-start text always carries the handle, the check line, the handoffs and the overlapping claims.

## Plan of work

| Owner | Work | Contract |
| --- | --- | --- |
| Security engineer (The Keymaker) | Review the threat rows; in `identity`: `sign_in.refused` at every refusal of `/auth/callback` with the reasons above, the hourly bound and `sign_in.refusals_counted`; the 422 for an http issuer at create, update and staging; `suspension()` with `required_since` and `turned_on_at`, and `putSignInPolicy` setting and clearing `sign_in_required_since` | events.md, this record |
| Senior engineer (Neo) | Apply the `openapi.yaml` lines (the two issuer patterns and descriptions, `createIdentityProvider`'s description, `SignInPolicy.required_since`); in `work`: `item.lock_changed` from coordination's fact through `WorkService._record`; in `knowledge`: the briefing's cut order with the reserve for the fixed lines | openapi.yaml, events.md, hooks.md |
| Backend engineer (Tank) | In `coordination`: one fact for every end or move of an `item:` claim (expiry, break, release, transfer) with its cause and successor; in `integration/hooks`: the session-start text built within 2,000 with the fixed lines reserved, never cut from the end | events.md, hooks.md |
| Database engineer (Dozer) | `organizations.sign_in_required_since` in data-model.md and its migration; the integration test that expires, breaks and releases the lock of a blocked item through `WorkService` and then runs `verifyState` | data-model.md |
| QA engineer (Mouse) | AC-385's journal scenario against `sign_in.refused`; the `acme-oidc` provider through `createIdentityProvider`; an e2e check that requiring the provider suspends nobody at once | this record |
| Performance analyst (The Merovingian) | Measure the session-start text again on the NFR-6 data set against 2,000, with the fixed lines | hooks.md |
| Code reviewer (Seraph) | Re-review finding 1 once the lock change and its test land | this record |
