# ADR 0055: Request digests in full RFC 8785, estimates per item without differencing, mentions that link to their comment, and kinds that need no claim

- **Status:** Accepted
- **Date:** 2026-12-24
- **Deciders:** Software architect (The Architect); approval: the tech lead (Morpheus). The Security engineer (The
  Keymaker) is consulted on the threats; the Backend engineer (Tank) and the Senior engineer (Neo) build it
- **Applies:** R50.4 and AC-509; R36.2, R36.3 and AC-507; R25.4, R37.4 and AC-99; R8.5 and AC-33
- **Amends:** [ADR 0035](0035-determinism-and-state-verification.md) decision 3, for request bodies

## Context

Four acceptance criteria could not be built or proved because the contract had no form for them.

1. **AC-509: hashed JSON is canonical.** Two clients send one result body, one as `{"b": 2, "a": 1.0}` and one as
   `{"a": 1, "b": 2}`; both must hash to the SHA-256 of their RFC 8785 form. ADR 0035 decision 3 named one canonical
   form for every hash: RFC 8785 over the journal's restricted domain (ASCII snake_case keys, integers in the safe
   range, NFC strings, no floats). Request bodies are not journal entries. The person confirmation's body digest
   used that restricted form, so any body with a float or a key such as `$ref` was not confirmable. The
   idempotency digest re-encoded the body with Python's `json.dumps`, which writes `1.0` as `1.0` and sorts keys by
   code point, so the two bodies of AC-509 were two bodies. The registry already had a full RFC 8785 encoder of its
   own (`registry/domain/canonical.py`), so the server held two encoders for one standard.
2. **AC-507: estimates per item.** The estimates report had rows per step, per run and per kind of work, but none
   per work item, so "1.2 for T-1" could not be read anywhere. The Security engineer found that adding enclosing
   rows makes a second leak possible. Each row passed the minimum of 3 people (R36.2), but subtracting the rows
   inside a row from that row can give the time of one person.
3. **AC-99: a mention links to the comment.** `InboxItem.ref` named only the item (`T-1`) for a mention in a
   comment. Because the open mention was looked up by that ref, a second comment that mentioned the same person
   while the first mention was open told her nothing.
4. **AC-33: a kind that needs no claim.** A check of a document, in a project whose policy leaves `doc` out of
   `kinds_needing_claims`, answered `ok`. The check never read `kinds_needing_claims`, and `CheckResult.status` had
   no value that says no claim is required.

### Forces

- **What must not change:** the journal's canonical content and hash (events.md), checkpoint digests, and the
  digests of the registry documents already published. Clients compute no request digest, so the server is the
  only place that computes one.
- A digest that a person's confirmation binds must never be shared by two bodies that the server would act on
  differently.
- No row of one report, alone or by difference from another row, shows the time of fewer than 3 people other than
  the reader.
- Every change is backward compatible: a new enum value of a response, new row refs in an existing array, a ref
  whose part before `#` is what it was.
- `baton_protocol` stays standard library only, for Python 3.11 and later.

### Research

| Claim | Version | Source | Checked | Kind |
| --- | --- | --- | --- | --- |
| The existing full encoder writes the numbers of RFC 8785 Appendix B as ECMAScript does (24 of 24 vectors, 5e-324, 1e+21, 1e+23 and 333333333.3333333 among them) | `baton_server.registry.domain.canonical` at HEAD, Python 3.13.18 | spike `scratchpad/architect-contract-v1-gaps/spike_numbers.py`, vectors from <https://www.rfc-editor.org/rfc/rfc8785#appendix-B> | 2026-12-24 | primary (spike) |
| `{"b":2,"a":1.0}` and `{"a":1,"b":2}` have the same full RFC 8785 bytes, `{"a":1,"b":2}`; Python's sorted `json.dumps` writes `{"a":1.0,"b":2}` | Python 3.13.18 | same spike | 2026-12-24 | primary (spike) |
| The restricted encoder refuses `1.0` (`float is not a canonical value`) | `baton_protocol.canonical` at HEAD | same spike | 2026-12-24 | primary (spike) |
| `json.loads` keeps the last of duplicate member names, returns `inf` for `1e400`, and keeps integers beyond 2^53 exact | Python 3.13.18 | same spike; the Security engineer's check | 2026-12-24 | primary (spike) |
| Members sort by UTF-16 code units: U+1F600 (high surrogate D83D) before U+FF61, the reverse of code point order | Python 3.13.18 | same spike | 2026-12-24 | primary (spike) |
| No built-in registry document holds an integer outside the safe range (53 documents) | `contracts/schemas/**`, `contracts/playbooks/**` at HEAD | a scan in this session | 2026-12-24 | primary |

Could not verify: the text of RFC 8785 Appendix B was not reread in this session. The vectors come from memory, and
the spike's agreement with an encoder written independently is the evidence for them.

## Decision

1. **One full RFC 8785 encoder, in `baton_protocol.canonical`.** `jcs(value) -> bytes` writes RFC 8785 over the
   I-JSON domain. Members are sorted by the UTF-16 code units of their names. Strings use JSON's minimal escapes and
   must be valid Unicode (no lone surrogates). Numbers are written as ECMAScript writes the double, so `1.0` and
   `1` are both `1`. Integers must lie in -(2^53-1) to 2^53-1, numbers must be finite, and nesting is at most 64
   containers deep. Anything else raises `CanonicalValueError`. `jcs_loads(data) -> object` parses JSON for it,
   with the same limits, and also refuses duplicate member names at any depth and the `NaN` and `Infinity`
   literals. The registry's digest uses `jcs`, so the server has one full encoder; the digests of published
   documents do not change. `canonical_json`, the restricted form, stays as it is for the journal, checkpoints and
   state verification. On its domain the two forms give the same bytes, and a property test holds them to it.
2. **Request digests use the full form (amends ADR 0035 decision 3).** The idempotency body digest and the person
   confirmation's body digest are the SHA-256 of `jcs(jcs_loads(body))`. When a body has no full form (it is not
   JSON, has a duplicate member name, a number that is not finite including `1e400`, an integer outside the safe
   range, text that is not Unicode, or nesting deeper than 64), the idempotency digest is the SHA-256 of the bytes
   as sent, and the person confirmation does not apply: the request is not confirmable and answers 403
   `person-required`. A body that has no form never answers 500. MCP tool arguments hash the same way. Arguments
   that have no form answer 422 `validation`, because MCP has no bytes to fall back on. The digest covers the body
   as sent, unknown members included. Nobody strips members before hashing: a confirmed body plus an ignored
   member gets another digest, which refuses it, and that is the safe direction. For the same reason, `"1"` and
   `1` for an integer field get two digests.
3. **Estimates per item, decided from the innermost row out.** The estimates report gains one row per work item
   that has a run row in the report, with ref `item:<item id>`, placed after the run rows and before the kinds of
   work. Its estimate is the sum of its runs' estimates (null when none has one) and its actual time is their
   steps' time. The work item keeps its own `estimate_minutes` and `spent_minutes`. A row carries a number only
   when its time is the reader's alone or covers at least 3 people. When other rows of the report are inside it,
   the part of its time outside every row inside it that carries a number must also be the reader's alone or cover
   at least 3 people. A run contains its steps, an item its runs and their steps, and a kind of work the steps and
   runs it counts. Rows are decided in the order steps, runs, items, kinds of work. A suppressed row shows the
   reader's own share, as today. This complementary suppression applies to every row, including the step and run
   rows that existed before.
4. **A mention in a comment names its comment.** Its `InboxItem.ref` is `<item id>#<cmt_ id>`. The part before
   `#` is the item, so a client that opens only the item keeps working. The console's mention link already reads
   this form. The open-mention lookup goes by that ref, so each comment that mentions a member gives her its own
   mention, while an edit of that comment adds none. A mention in an item's description keeps `<item id>`.
5. **`no_claim_required` for a kind the policy does not coordinate.** `CheckResult.results[].status` gains
   `no_claim_required`. The check tests the kind first: a path, when the policy leaves `path` out of
   `kinds_needing_claims`, or a resource whose kind it leaves out, answers `no_claim_required` without reading
   claims. The answer never conflicts, counts as `allow`, and `auto_claim` claims nothing for it. `createClaim`
   still claims such a resource explicitly (R8.5). The other statuses gain their descriptions, `not_coordinated`
   among them: a source bound to no project (R2.4).

## Options considered

### Request digests

| Option | Gains | Costs |
| --- | --- | --- |
| **A. Full RFC 8785 in `baton_protocol`, with a bytes fallback (chosen)** | AC-509 holds; one encoder for registry documents and requests; journal untouched | Two named forms to keep apart; stored idempotency records from before the change no longer match a float body (v1 is not released, so none survive) |
| B. Widen the restricted form to floats and any keys | One form | Changes what the journal accepts and must refuse; floats in entries would break ADR 0004's rule that entries hold integers only |
| C. Keep the restricted form for confirmations and fix only idempotency | Smallest change | A body with `0.5` or `$ref` stays unconfirmable, and the two digests of one request would disagree |
| D. Hash the bytes as sent | Trivial | Fails AC-509 and R50.4: key order and number spelling make two bodies |

### Estimates per item

| Option | Gains | Costs |
| --- | --- | --- |
| **A. Item rows over the report's runs, with complementary suppression (chosen)** | AC-507 holds; one rule closes differencing for every row | More rows suppressed in small teams |
| B. Item rows with only the per-row minimum | Simplest | Subtracting rows shows one person's time (the Security engineer's case: three people on item A, one alone on item B, inside one kind of work) |
| C. An `item` field on run rows instead of item rows | No new rows | An item with two runs has no figure, and R36.3 asks for one per item |
| D. Item rows from the item's own estimate and all its time | Matches `WorkItem` | Duplicates `estimate_minutes` and `spent_minutes`, and mixes time outside the report's period into a period report |

### Mention ref

| Option | Gains | Costs |
| --- | --- | --- |
| **A. `<item id>#<cmt_ id>` (chosen)** | The item stays first; the console already reads it; one mention per comment | Clients that compare refs for equality see a new value |
| B. `comment:<cmt_ id>` | Uniform `<kind>:<id>` | No read of one comment exists, so a client could not find the item |
| C. A new `comment` field beside `ref` | ref unchanged | Two fields to say one place, and the open-mention lookup would still merge comments |

### No claim required

| Option | Gains | Costs |
| --- | --- | --- |
| **A. A new status `no_claim_required` (chosen)** | The words of R8.5; distinct from `exempt` (a path of the policy's list) and `not_coordinated` (no project) | A new enum value; clients that switch on status need a branch (the SDK and console are regenerated) |
| B. Answer `exempt` | No enum change | Exempt paths keep a conflict with exact exempt claims, which a kind that needs no claim does not have; two meanings in one value |
| C. Reword AC-33 to `ok` | No change | R8.5 says such a kind is never checked; `ok` says it was checked and found free |

## Threats

The Security engineer reviewed this table (M6413, M6417).

| Entry point | Threat | Mitigation in the contract |
| --- | --- | --- |
| Every mutating request body, `X-Baton-Confirmation` | Two bodies the server acts on differently share one digest, so a person's confirmation of one authorizes the other: integers beyond 2^53, duplicate names, lone surrogates | Such bodies have no full form: not confirmable, idempotency by bytes. Floats bind by value, because the server parses `1.0` and `1` to one value |
| The same | A body past the parse or encode depth answers 500 | Nesting deeper than 64 has no full form; `RecursionError` and `ValueError` are caught as no form |
| The same | Someone "fixes" a refused confirmation by stripping unknown members before hashing | The digest covers the body as sent; this ADR records why |
| `listInbox` | A comment id reaches someone who may not see it | Only members the mention already tells, who may see the item; unchanged |
| `checkPaths`, `baton_who` | `no_claim_required` reveals the project's policy | Every caller that may check (read scope, any member who may see the project, viewers included) may read `getPolicy` too |
| `accountingEstimates` | Differencing an enclosing row with the rows inside it shows one person's time | Complementary suppression, decided from the innermost row out |

## Consequences

- AC-509, AC-507, AC-99 and AC-33 can be built and proved whole.
- `baton_protocol.canonical` exports `jcs` and `jcs_loads`. The registry's own encoder becomes a call to them.
- A retry, sent after the change with the key of a request made before it, whose body holds a float or a key
  outside snake_case answers 422 `idempotency-key-reuse` instead of a replay, for 24 hours. Accepted: v1 is not
  released.
- Small teams see more suppressed estimate rows. Cross-report differencing (two periods) is not covered. It needs a
  minimum per period that the next release may add.
- The console's search links for comment hits expect `<item id>#<cmt_ id>`, but `searchAll` answers a `cmt_` id.
  That is a separate gap, which this ADR does not change.
