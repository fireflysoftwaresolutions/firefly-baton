# Claims: the lock algorithm

This is the complete specification of how baton grants, queues, renews, releases, expires, transfers and breaks
claims. It is normative: the coordination module (Backend engineer), the pattern package `baton_protocol.paths`
(shared with the CLI), the persistence adapters (Database engineer) and the property-based tests (QA engineer)
implement exactly this. Decisions behind it: [ADR 0005](../adr/0005-lease-model-and-grant-serialization.md),
[ADR 0006](../adr/0006-claim-pattern-language-and-overlap.md), [ADR 0022](../adr/0022-client-platforms.md),
[ADR 0029](../adr/0029-parked-claims-after-an-accepted-handoff.md),
[ADR 0031](../adr/0031-sources-resources-and-part-claims.md) (documents, parts and datasets),
[ADR 0040](../adr/0040-non-file-claims-in-chat-sessions.md) (non-file claims in chat sessions).
Tables: [data-model.md](data-model.md#coordination).

## Contents

- [Resource kinds and the key grammar](#resource-kinds-and-the-key-grammar)
- [Paths on every platform](#paths-on-every-platform)
- [The pattern language](#the-pattern-language)
- [Overlap decision procedure](#overlap-decision-procedure)
- [Worked examples](#worked-examples)
- [Branch scopes, documents, named resources, items](#branch-scopes-documents-named-resources-items)
- [Documents, parts and datasets](#documents-parts-and-datasets)
- [Modes and compatibility](#modes-and-compatibility)
- [Exempt and shared-by-default paths](#exempt-and-shared-by-default-paths)
- [Scopes and lock keys](#scopes-and-lock-keys)
- [Leases and effective expiry](#leases-and-effective-expiry)
- [Procedures](#procedures)
- [Fencing](#fencing)
- [Conflict answers](#conflict-answers)
- [Limits](#limits)
- [Properties to test](#properties-to-test)
- [Changelog](#changelog)

## Resource kinds and the key grammar

A resource is given on the wire as a structured object ([openapi.yaml](../../contracts/openapi.yaml),
`ResourceRef`). Its text key, used in the journal subject, the CLI and logs, follows this grammar (ABNF, RFC 5234):

```abnf
resource-key   = item-key / activity-key / path-key / doc-key / doc-part-key / dataset-key / named-key
item-key       = "item:" item-id                         ; item:T-ihu5cyodam75
activity-key   = "activity:" typeid                      ; activity:act_01jf...
path-key       = "path:" source-id "@" branch-scope ":" pattern
                                                        ; path:src_01jf...@**:src/api/**
doc-key        = "doc:" (normalized-uri / provider-id)    ; doc:https://acme.sharepoint.com/sites/pay/specs/
provider-id    = ("sharepoint" / "onedrive" / "gdrive" / "confluence" / "notion") ":" 1*300(%x21-7E)
                                                        ; doc:gdrive:1AbCdEf…, doc:sharepoint:b!x2Fq…!01ABCDEF
doc-part-key   = doc-key "#" scheme ":" part-value       ; doc:gdrive:1AbC…#heading:id=h.7x2k
                                                        ; doc:https://…/plan.xlsx#range:Summary!B2:D40
scheme         = "heading" / "content_control" / "bookmark" / "sheet" / "range" / "named_range" / "slide" / "page"
               / "block" / "text_quote"
part-value     = 1*600(%x21-7E / %x80-10FFFF)            ; the canonical form of the PartSelector, below
dataset-key    = "dataset:" namespace "/" name *(";" pkey "=" pvalue)
                                                        ; dataset:postgres://db.acme.example:5432/sales.public.orders;region=eu
named-key      = "named:" kind ":" name                  ; named:environment:staging
item-id        = 1*3(%x41-5A) "-" 12*13(%x30-39 / %x61-7A)  ; the type's prefix (ADR 0033): T, RS, DOC, …
typeid         = prefix "_" 26(crockford-lower)
source-id      = "src_" 26(crockford-lower)
branch-scope   = pattern                                ; "**" means every branch (the default, D5)
pattern        = segment *("/" segment)
segment        = "**" / glob
glob           = 1*255(gchar / "*")                      ; at least one character; not "." or ".."
gchar          = %x20-29 / %x2B-2E / %x30-5A / %x5D-7E / %x80-10FFFF
                                                        ; any character except "/", "*", "\", "?", "[", "]", "{", "}", control characters
kind           = 1*40(%x61-7A / %x30-39 / "-")           ; lowercase: environment, release, migration-slot, push, branch, custom
name           = 1*159(%x21-7E / %x80-10FFFF)            ; total "kind:name" 1 to 200 characters, compared exactly
```

`gchar` excludes `?`, `[`, `]`, `{`, `}` and `\` (refused with 422 `invalid-pattern` and the allowed syntax, OQ-20).
A leading `!` is a literal character and has no negation meaning; the CLI warns when a pattern starts with `!`.

## Paths on every platform

The client turns every path into the wire form before it sends it; the server validates and never repairs:

1. Resolve the repository root (`git rev-parse --show-toplevel`) and the absolute path the tool named.
2. Make the path relative to the root. On Windows and macOS compare the root prefix case-insensitively; on Windows
   strip the drive letter or UNC prefix of both first. A path outside the root is not sent (R3.2) and is reported to
   the agent with the text `outside the repository: not coordinated`.
3. Replace `\` with `/` (Windows), remove a leading `./`, collapse repeated `/`, drop `.` segments. A `..` segment
   left after resolution means outside the repository.
4. Normalize to Unicode NFC (macOS file systems hand out NFD names).
5. Never follow symbolic links: the path the tool named is the path checked (EC-25).

The server refuses with 422 `invalid-path` a wire path that is empty, starts with `/`, contains `\`, a NUL or control
character, an empty, `.` or `..` segment, has a first segment matching `^[A-Za-z]:` or is not NFC. Maximum 4,096
characters, 128 segments, 255 characters per segment.

## The pattern language

### Syntax and meaning

A pattern is a sequence of segments separated by `/`. A segment is either:

- `**`: matches zero or more whole segments;
- a **glob**: literal characters and `*`, where `*` matches zero or more characters other than `/`. A glob that is
  exactly `*` matches any one segment. `**` inside a longer segment (`a**b`) is two `*`, not a segment wildcard.

**Coverage.** A pattern covers every path it matches **and every path under such a path**. Formally, with `L(p)`
the set of paths `p` matches, `cover(p) = L(p) ∪ { x/y : x ∈ L(p) }`. Because `**` matches zero segments, this is
`L(norm(p))` where `norm(p)` appends a `**` segment unless the last segment already is `**`. Therefore `src/api`,
`src/api/` and `src/api/**` all cover the same set; `src/api/users.py` covers itself and nothing else that exists
(a file has no children; if it is a directory on another branch, its contents are covered, which is safe).

### Normal form and keys

For each pattern the server stores:

| Field | Definition | Example for `Src/API/*.py` |
| --- | --- | --- |
| `pattern` | As written after validation (NFC, `/`, no empty or `.` segments, consecutive `**` collapsed to one) | `Src/API/*.py` |
| `pattern_key` | `casefold(pattern)` when the project's `path_case` is `insensitive` (default), else `pattern`; then `norm` | `src/api/*.py/**` |
| `prefix_key` | The leading segments of `pattern_key` that contain no `*`, joined by `/`; empty string when the first segment has a `*` | `src/api` |
| `is_literal` | No segment contains `*` (before `norm`) | false |
| `root_like` | `prefix_key` is empty | false |

`casefold` is Python's `str.casefold()` applied after NFC; it can change length (`ß` → `ss`), which is why keys, not
raw patterns, are compared. Branch patterns use the same validation and casefold rules but **no** `norm`
(`feat/x` does not cover `feat/x/y`).

## Overlap decision procedure

Two normalized keys `a` and `b` (lists of segments, each ending with `**`) overlap when some path is matched by both.
The procedure is two nested memoized dynamic programs. Time `O(|a|·|b|)` segment steps, each `O(|s|·|t|)` character
steps; at the limits (128 segments of 255 characters) it is bounded, and real patterns are a few segments long.

```python
from functools import cache


def keys_overlap(a: tuple[str, ...], b: tuple[str, ...]) -> bool:
    """True when some path matches both segment patterns a and b ('**' = any number of segments)."""

    @cache
    def ov(i: int, j: int) -> bool:
        if i == len(a) and j == len(b):
            return True
        if i < len(a) and a[i] == "**":
            # '**' matches nothing here, or absorbs b's next segment (whatever it is)
            if ov(i + 1, j) or (j < len(b) and ov(i, j + 1)):
                return True
        if j < len(b) and b[j] == "**":
            if ov(i, j + 1) or (i < len(a) and ov(i + 1, j)):
                return True
        if i < len(a) and j < len(b) and a[i] != "**" and b[j] != "**":
            return globs_overlap(a[i], b[j]) and ov(i + 1, j + 1)
        return False

    return ov(0, 0)


def globs_overlap(s: str, t: str) -> bool:
    """True when some non-empty segment string matches both globs ('*' = any run of characters)."""

    @cache
    def g(i: int, j: int) -> bool:
        if i == len(s) and j == len(t):
            return True
        if i < len(s) and s[i] == "*":
            if g(i + 1, j) or (j < len(t) and g(i, j + 1)):
                return True
        if j < len(t) and t[j] == "*":
            if g(i, j + 1) or (i < len(s) and g(i + 1, j)):
                return True
        if i < len(s) and j < len(t) and s[i] != "*" and t[j] != "*":
            return s[i] == t[j] and g(i + 1, j + 1)
        return False

    return g(0, 0)
```

Why it is complete: when both sides start with a wildcard, any common word can be split so that one wildcard absorbs
no more than the other; dropping the side that absorbs less (its wildcard matches the empty string here, and the rest
of its absorption is replayed by the other side) gives a common word of the remaining problem, which one of the two
"skip" branches explores. When one side is a wildcard and the other a literal, the wildcard either stops (skip it)
or absorbs the literal (advance the other side). When both are literals they must be equal. The segment level is the
same argument with `**` and whole segments, where a `**` may absorb a glob of the other side and two globs must
overlap as strings. Segments are never empty (validation), so `globs_overlap` needs no special empty case.

The procedure was checked against a brute-force oracle while writing this document: 31,125 pattern pairs over the
segment alphabet `{a, b, *, a*, *b, *.py, **, x.py, ab, *a*}` up to 3 segments showed no missed overlap, and 7,140
of them checked for false overlaps against paths of up to 6 segments showed none. The property suite repeats this in
CI.

Path versus pattern (a check of a concrete path) is the same call with the path's key as `a` (all literal
segments, plus the appended `**`, so a check of a directory path finds claims inside it).

The implementation lives in `baton_protocol.paths.overlap` with two public functions, `keys_overlap(a, b)` and
`covers(pattern_key, path_key)`; the server and the CLI import the same code.

## Worked examples

Keys after casefold and `norm` (`/**` appended when absent). "Overlap" is the answer of `keys_overlap`.

| # | Claim A | Claim B | Overlap | Why |
| --- | --- | --- | --- | --- |
| 1 | `src/api/**` | `src/api/users.py` | yes | `**` absorbs `users.py`; R5.3 example |
| 2 | `src/api/*.py` | `src/api/v2/x.py` | no | `*.py` must match `v2`, and `v2` does not end in `.py` (glossary example) |
| 3 | `src/api` | `src/api/v2/x.py` | yes | a literal directory covers everything under it |
| 4 | `Src/API/Users.py` | `src/api/users.py` | yes (insensitive) / no (sensitive) | casefolded keys are equal (OQ-15) |
| 5 | `**/*.sql` | `db/migrations/0001.sql` | yes | leading `**` absorbs `db/migrations` |
| 6 | `**/*.sql` | `docs/**` | yes | `docs/a.sql` matches both |
| 7 | `src/*/handlers/**` | `src/payments/*.py` | no | the third segment must be `handlers` for A and end in `.py` for B |
| 8 | `src/*/handlers/**` | `src/payments/**` | yes | `src/payments/handlers/a.py` |
| 9 | `a*b/**` | `*c*/**` | yes | `acb` matches both globs |
| 10 | `a*b/**` | `*c/**` | no | a segment cannot end with both `b` and `c` |
| 11 | `**` | `uv.lock` (exact, exempt) | no conflict | exact exempt claims conflict only with exact claims on the same key |
| 12 | `docs/**` with branch scope `main` | `docs/guide.md` with branch scope `feat/*` | no | branch scopes `main` and `feat/*` do not overlap |
| 13 | `docs/**` (every branch) | `docs/guide.md` on `feat/x` | yes | `**` branch scope covers `feat/x` (D5) |

Row 7 shows the procedure's discipline: overlap needs one concrete path in both sets, not two patterns that look
alike.

## Branch scopes, documents, named resources, items

- **Branch scopes.** A path claim's `branches` is a branch pattern; the default `**` means every branch (D5). Two
  path claims of one source overlap when `keys_overlap(branch_a, branch_b)` (without `norm`) and their path keys
  overlap. A check names one concrete branch (the session's current branch), which must be covered by the claim's
  branch pattern.
- **Documents.** Normalized URIs are compared as strings: an exact URI overlaps itself; a folder URI (ending in `/`)
  overlaps every URI that starts with it, and two folders overlap when one is a prefix of the other (OQ-17).
  Normalization: lowercase scheme and host, remove the default port, uppercase percent-encoding hex, decode
  percent-encoded unreserved characters, remove the fragment, keep the query, NFC. Case of the path part is kept
  (URIs are case-sensitive).
- **Named resources.** `kind:name` overlaps only itself, compared exactly.
- **The project of a claim no binding places.** A named, dataset or unbound document claim takes the project of the
  session that holds it, so per-project reads find it; a claim of a session in no project stays in none (D468).
- **Work items and activities.** A key overlaps only itself. A work item lock is an exclusive member-bound claim on
  `item:<id>`.

## Documents, parts and datasets

![A synced folder path, a document URI and a provider id resolve to one document in one claim scope, where part claims are compared by scheme; a dataset partition is compared in its namespace's scope](diagrams/resource-identity-light.svg#gh-light-mode-only)
![A synced folder path, a document URI and a provider id resolve to one document in one claim scope, where part claims are compared by scheme; a dataset partition is compared in its namespace's scope](diagrams/resource-identity-dark.svg#gh-dark-mode-only)

The resource kinds of multipurpose work ([ADR 0031](../adr/0031-sources-resources-and-part-claims.md)). Overlap is
decided from addresses only, never from contents (R43.6). Every claim below is **advisory** (D90): it is granted,
queued, fenced, handed off and broken like a path claim, but no hook can stop an edit made outside baton, so its
answer carries `enforcement: advisory`, and project enforcement `enforce` does not turn its warnings into denials.

**Document identity.** A document is named by its provider id (`gdrive:<file id>`, `sharepoint:<drive id>!<item
id>`, `onedrive:…`, `confluence:<cloud id>/<page id>`, `notion:<page id>`) or by its normalized URI. Inside a
registered documents source, a URI is resolved through `document_aliases` before the overlap test: when the source
knows the URI's provider id, the claim is stored and compared under the provider id. SharePoint and OneDrive URIs
compare their path casefolded (`path_case` insensitive); other URIs keep the path's case.

**Part selectors.** A `doc_part` names one part of one document with a `PartSelector`. Its canonical value, used in
the key and in comparisons, is per scheme:

| Scheme | Fields | Canonical value | Same-scheme overlap |
| --- | --- | --- | --- |
| `heading` | `id` (Docs `headingId`, ADF `localId`) or `path` (heading texts from the top) | `id=<id>` or `path=<t1>/<t2>/…` with each text NFC, white space collapsed, `/` escaped as `%2F` | ids equal; or one path is a prefix (by whole segments) of the other |
| `content_control`, `bookmark`, `slide`, `block`, `named_range` | `id` (`w:sdt` id or tag, bookmark name, `sldId` or Slides `objectId`, Notion block id, defined name or `namedRangeId`) | `id=<id>` | ids equal |
| `sheet` | `sheet` (name) or `id` (`sheetId`) | `sheet=<name>` or `id=<id>` | equal |
| `range` | `sheet` and `range` (A1) | `<sheet>!<A1 range, uppercase, $ removed>` | same sheet and the rectangles share a cell |
| `page` | `pages` (`n` or `n-m`) | `pages=<n>-<m>` | the page ranges intersect |
| `text_quote` | `quote` (TextQuoteSelector) | `quote=<SHA-256 of quote-normalization-v1 of prefix, exact and suffix joined by U+001F>` | equal |

Rules between claims on one document:

1. A claim on the whole document (`doc`) overlaps every part claim of that document.
2. A `sheet` claim overlaps every `range` of that sheet.
3. Two parts of the same scheme overlap by the table.
4. Two parts of different schemes (other than rule 2), and a `heading` named by `id` against one named by `path`
   (unless both carry both forms), are a **possible overlap**: listed to both holders with `overlap: possible`, like an
   intent claim, never a conflict (ADR 0031 decision 4).

**Datasets.** A `dataset` names an OpenLineage `{namespace, name}` and an optional partition, an ordered list of
`key=value` pairs (keys are compared exactly; the canonical form sorts the pairs by key). Rules:

1. A claim without a partition overlaps every claim on the same `{namespace, name}`.
2. Two partitions of one dataset overlap when they agree on every key they share (`region=eu` overlaps
   `region=eu;date=2026-12-01` and `date=2026-12-01`; it does not overlap `region=us`).
3. A name ending in `/` (an object storage prefix) overlaps every name in the same namespace that starts with it, and
   two prefixes overlap when one starts with the other.

**Folder sources.** Paths in a folder source use the `path` kind and the pattern language, with branch scope `**`
always. A folder source that syncs a base URI (D75) is compared in that library's document key space: a path
pattern `p` stands for the document URIs `base_uri + p` (the URI-prefix rule for `**` patterns and literal equality
otherwise, under the library's `path_case`), so a claim on `reports/q4.docx` in the folder and a part claim on the
document it syncs collide (R43.5).

**Questions, topics, deliverables.** Named resources `question:<name>`, `topic:<name>` and `deliverable:<name>`
(R43.4), compared exactly like every named resource; a deliverable is also claimable as its work item's lock.

## Modes and compatibility

![Claim states: granted, queued or denied; granted ends released, expired, transferred or broken](diagrams/claim-states-light.svg#gh-light-mode-only)
![Claim states: granted, queued or denied; granted ends released, expired, transferred or broken](diagrams/claim-states-dark.svg#gh-dark-mode-only)

| Requested \ Held by another holder | exclusive | shared | intent |
| --- | --- | --- | --- |
| **exclusive** | conflict | conflict | compatible (listed) |
| **shared** | conflict | compatible | compatible (listed) |
| **intent** | compatible (listed) | compatible (listed) | compatible (listed) |

"Another holder":

- Claims of the **same session** never conflict (R5.2), lanes included (OQ-12).
- Claims of **another session of the same member** do conflict, and the answer names it "your other session"
  (R5.2, R6.4).
- A **member-bound** lock is held by the member, so every session of that member acts under it; any other member
  conflicts with it.
- A **handoff-carried** claim keeps its holder (the sender) until acceptance.
- A **parked** claim is held by no session: it conflicts with every session, the receiver's own included, and the
  answer names it "parked for Ben Okafor's next session in Payments, until 18:40" (D413). The words use no pronoun,
  which baton does not know; the receiver and admins also read the handoff it came from. Only adoption (P16) moves it
  into a session; the receiver's chat, console and direct sessions never adopt it and cannot claim over it.

"Listed" means the answer to both holders shows the other (R5.8), but nothing waits.

## Exempt and shared-by-default paths

- **Exempt patterns** (policy `exempt_paths`, default list of R8.6) are evaluated on the checked path's key:
  - a check of an exempt path answers `exempt` and never conflicts, **unless** another holder has an **exact exempt
    claim**: an explicit claim whose pattern `is_literal` and whose key equals the path's key;
  - an automatic claim is never made for an exempt path;
  - a pattern claim never covers an exempt path when checking a concrete path (the exempt test runs before the
    overlap test);
  - between two claims: if either is an exact exempt claim, they conflict only when both are exact claims on the
    same key; otherwise pattern overlap ignores exemptions (conservative, [ADR 0006](../adr/0006-claim-pattern-language-and-overlap.md)).
- **Git-ignored paths** are filtered by the client and never sent (R8.8).
- **Shared-by-default patterns** (policy `shared_paths`) make the automatic claim on a matching path `shared`
  instead of the policy's automatic mode (R8.7).

## Scopes and lock keys

| Resource kind | Scope string | Notes |
| --- | --- | --- |
| path | `path:<source uuid>` | One scope per repository, every branch and every binding prefix |
| doc, doc_part | `doc:<source uuid>` inside a registered documents source; `doc:<scheme>://<host>` or `doc:<provider>` outside one | One per library, so alias resolution never crosses scopes (ADR 0031) |
| path in a folder source that syncs a base URI | the scope of the library it syncs | A file and the document it syncs therefore collide (D75) |
| dataset | `dataset:<namespace>` | Prefixes of one namespace compare in one scope |
| named | `named:<kind>:<name>` | One per name |
| item | `item:<item uuid>` | — |
| activity | `activity:<activity uuid>` | — |

`scope_lock_key = hashtextextended('baton:claim-scope:' || org_id::text || ':' || scope, 0)` (a signed `bigint`).
Collisions only serialize unrelated scopes, never break correctness. Several scopes in one transaction are locked in
ascending key order. Every procedure below that changes a granted or waiting row runs **inside** this lock.

## Leases and effective expiry

```text
effective_end(claim) =
    session-bound, not carried : LEAST(sessions.lease_end, claim.hold_until)
    connector, not carried     : LEAST(claim.lease_end, claim.hold_until)   -- non-file claim of a connector session (ADR 0040)
    member-bound               : claim.lease_end
    parked                     : claim.lease_end      -- accepted_at + policy.max_hold (P10, ADR 0029)
    carried by a handoff       : handoffs.expires_at
live(claim)  = claim.state = 'granted' AND effective_end(claim) > now()
```

A **parked** claim (lease class `parked`) is a session-bound claim whose handoff was accepted while its receiver had
no active or idle coding session in the handoff's project (P10). It is held by the receiver member with no session,
reserved for the receiver's next coding session in that project, which adopts it with a new token (P16), or it
lapses at `lease_end` (P7, `ended_reason: handoff_window`). It is `granted` and live like any other claim, so every
conflict test, check and candidate query sees it without a change.

- `sessions.lease_end` is set to `GREATEST(sessions.lease_end, now() + policy.lease_time)` by every heartbeat and
  every call of the session, and capped at `now()` when the session ends.
- `claim.hold_until = granted_at + policy.max_hold` for session-bound claims (D8); null for member-bound ones.
- A claim that reaches its effective end while `state = 'granted'` is **due**; it is moved to `expired` lazily (by
  the next grant in its scope) or by the sweeper, whichever is first. Every read and every conflict evaluation uses
  `live(claim)`, so a due claim never blocks anyone, before or after the sweeper runs.
- The maximum-hold warning fires once, 10 minutes before `hold_until`, as a session notice and a live event.
- A parked claim has no session to warn: the receiver gets an inbox item when the claims park (with the lapse time)
  and another when they lapse.
- A **connector** claim (lease class `connector`, [ADR 0040](../adr/0040-non-file-claims-in-chat-sessions.md)) is a
  non-file claim (anything but a path in a git source) held by a connector session: claude.ai, Claude Desktop chat,
  Cowork through the connector, ChatGPT. It is granted with `lease_end = t + policy.connector_claim_lease` (default 60
  minutes, 10 to 240) and renewed by a call that renews its session (at most one every 15 seconds on a replica,
  [mcp.md](../../contracts/mcp.md)) to `GREATEST(lease_end, t + connector_claim_lease)` when less than half is left
  (journal `claim.renewed`, `via: connector_call`). The session's staleness does not end it;
  the session's end releases it. A connector session's stale timeout counts from the later of its last call and the
  latest `lease_end` of its connector claims. Git path claims of a connector session stay `session`.

## Procedures

All procedures run in one READ COMMITTED transaction with `baton.org_id` set (`set_config(…, true)`),
`lock_timeout = '2s'`, `statement_timeout = '5s'`, following the lock order of the
[overview](overview.md#cross-cutting-rules): every scope lock before any row lock. "Now" in a procedure is its
**decision time**: `clock_timestamp()` read once, right after the scope locks are held, and used for every `live(…)`
test and every time the procedure stores (`granted_at`, `hold_until`, `lease_end`, `ended_at`). `now()` is the
transaction's start, before any lock wait, so a grant dated with it could precede the release it waited for
([data-model.md](data-model.md#transactions-per-command)). "Journal" means appending the named entry
([events.md](../../contracts/events.md)); "notice" means a session notice and a live event to the affected holder.

### P1 Request (grant, renew, queue or deny)

Input: holder (session; or member for a lock), resource, mode, patterns (1 to 100, one source), branch scope,
reason, `wait` (bool), `wait_time`, `auto` (bool: made by a hook), idempotency key.

```text
1. Validate and normalize (outside the transaction). Refuse with 422: invalid pattern or path (R5.4),
   more than 100 patterns (R5.6), unknown source. Refuse with 403: root-like pattern by a non-maintainer
   in an enforce project (R8.9); archived project (R21.5); scope missing.
2. BEGIN. Lock the scope. Resolve the effective policy of the path's project (binding whose prefix covers it).
3. Lazy expiry over the conflict candidates only: read the candidates of the request (the candidate query of
   P2 plus the range under each prefix, waiters included), expire those that are due (P7, conditional UPDATE),
   and promote waiters of the scope (P8). The sweeper expires the rest of the scope. Every claim the grant treats
   as not live is one it expired in this transaction, so a renewal can never revive a claim a grant stepped over.
4. Same holder:
   a. an identical live claim (same resource keys, mode, branch scope) → extend its session lease (P4),
      answer "renewed", same token, journal nothing (UC-4 2d);
   b. a live claim of the holder that covers every requested pattern with a mode at least as strong
      (exclusive ≥ shared ≥ intent) → answer "covered" with that claim;
   c. a live shared claim of the holder on the same keys and the request is exclusive → P6 (upgrade).
5. Conflicts C = live granted claims of other holders in the scope that overlap (per pattern, per branch
   scope, exemption rules applied) and are incompatible in mode.
6. Queue blockers W = waiting claims of the scope, earlier than now, that overlap the request and are
   incompatible with it (no overtaking, R7.1).
7. If C and W are empty → grant:
      token = nextval('fencing_token_seq'); insert claim (state granted, granted_at now(), hold_until,
      lease class); extend the holder session's lease; journal claim.granted; live event.
8. Else if the policy refuses the kind (R8.5 needs no claim) → never reached: hooks do not ask;
   explicit claims of such kinds follow 7.
9. Else if auto and the project's enforcement is advise → do not grant the requested mode; grant an
   intent claim on the same patterns (token drawn), journal claim.granted (mode intent) and
   edit.inside_foreign_claim; answer warn with the conflict answer (R8.3).
10. Else if wait and the queue of the overlapping resource has fewer than 50 waiters → insert the claim
    as waiting (queued_at now(), wait_until = now() + wait_time); journal claim.queued; answer waiting
    with the position (count of earlier waiters that overlap it, plus one).
11. Else → insert the claim as denied (terminal); journal claim.denied with the conflicting claim ids;
    answer denied with the conflict answer (queue full → problem type queue-full).
12. COMMIT.
```

### P2 Check (read-only)

Input: session, source, branch, up to 10,000 paths (or resources), the tokens the caller holds for them.
No scope lock. One query fetches candidate patterns:

```sql
SELECT ... FROM claim_patterns cp JOIN claims c ON c.id = cp.claim_id
 WHERE cp.org_id = $org AND cp.source_id = $source
   AND c.state = 'granted' AND <live(c)>
   AND cp.prefix_key = ANY($ancestor_keys)   -- every ancestor key of every checked path, deduplicated, '' included
```

Each path is checked under the policy of its own project, the one whose binding covers it (ADR 0006 decision 8): in
a source bound by path prefixes, one check can span more than one project. A path no live binding covers, or whose
project the caller may not see (R1.5), answers `not_coordinated` and changes no other path's answer.

For each path: kind test, exempt test, then `covers(pattern_key, path_key)` for each candidate, branch test, holder
and mode test. The mode tested is the one the caller names; a check that names none tests each path in its
automatic mode, `shared` for a path the policy shares by default (R8.7) and the policy's `auto_mode` otherwise. The
answer per path is one of `ok` (nothing), `held` (the caller holds a covering live claim), `conflict` (another
holder, incompatible with the tested mode), `listed` (another holder, compatible), `exempt`, `no_claim_required`
and `not_coordinated`. The kind test comes first (R8.5): when the project's policy leaves `path` out of
`kinds_needing_claims`, every path answers `no_claim_required` and no candidate is read; a resource whose kind the
policy leaves out answers the same without reading its scope's claims. A `no_claim_required` answer never conflicts,
counts as `allow`, and is never claimed by `auto_claim`; `createClaim` still claims it explicitly. Tokens the
caller sent that are no longer current come back in `lost` with the reason (expired, broken, transferred) and the new
holder (R4.9, R13.5).

With `auto_claim`, these paths then go through P1 in their automatic mode, in one transaction per scope:

- every path answered `ok`;
- every path answered `listed`: others' compatible claims do not stop it, so two sessions share a shared-by-default
  file (R8.7) as two intent claims share one (R5.8);
- every path answered `conflict` whose project advises: P1 step 9 grants it as an intent claim and journals
  `edit.inside_foreign_claim` (R8.3), so others see the edit on the path.

A path answered `held`, `exempt`, `no_claim_required` or `not_coordinated` is never claimed, nor a `conflict` whose
project enforces. A viewer's check claims nothing (ADR 0048).

### P3 Release

Holder session (or its member, or the system at session end). Requires the current token unless the caller is the
system. A parked claim is released by its receiver member (console, CLI or any of the receiver's sessions) with the
token the claim shows to that member (`getClaim`), `ended_reason: released`. Lock the scope; `state granted → released`; journal claim.released; P8. A release with a stale token answers
409 `claim-no-longer-held` and journals claim.token_rejected (R4.8).

### P4 Renew

- **Heartbeat** (`POST /v1/sessions/{id}/heartbeat` and every call): `UPDATE sessions SET last_heartbeat_at =
  now(), lease_end = GREATEST(lease_end, now() + lease_time), state = CASE ... END`. No scope lock, no claim row
  change, no journal entry (session state changes are journaled by the session module). After it commits, the
  member-bound work item locks of the session's member in the session's project that this session works on, and
  whose `lease_end < now() + lock_time - interval '5 minutes'`, are renewed one per transaction, each inside its
  `item:` scope lock: `UPDATE claims SET lease_end = t + lock_time WHERE … AND state = 'granted' AND lease_end > t`
  with `t` the decision time (journal claim.renewed, `via: lock_work` with its `lock_cause`). A session works on an
  item when it runs an activity in the item (`activity`), runs a step of the item's run (`step`), holds a claim linked
  to the item or to one of its activities (`claim`), or, only when the work is code, its place is the item's linked
  branch (`branch`); nothing else renews a lock, whatever the item's kind (R24.2, D149, ADR 0044). Renewing them inside the heartbeat's transaction would change
  claim rows outside their scope lock and hold the session row while waiting for a claim row a grant holds. A
  heartbeat or call that moves a coding session out of `stale` is followed the same way by P16 for its member and
  project, so a laptop that slept through the accept still gets the parked claims.
- **The holder's own actions** (D149 as the Product owner's review 5 changed it): any write of the lock holder on
  the item renews its lock in the write's transaction, inside the `item:` scope lock, with or without a session: a
  comment, a state change, a result or a check, a claim on one of its parts, or a save that `baton watch` records in
  a source part linked to the item (`lock_cause` `action` or `watch`), and `renewItemLock`. One hour before a lock
  would expire, the sweeper sends the holder one inbox notice of kind `lock_expiring` with the renew action.
- **Explicit renew** (`POST /v1/claims/{id}:renew` with the token): same as a heartbeat for the claim's session, plus
  journal claim.renewed. A renewal never revives a due or terminal claim: it answers 409 `claim-no-longer-held`.

### P5 Withdraw a waiting request

Waiting session or its member: lock the scope; `waiting → released`; journal claim.withdrawn; P8 (later waiters it
blocked may now be grantable).

### P6 Upgrade shared to exclusive (R5.7)

Inside P1 step 4c: if the holder's shared claim is the only live claim overlapping it with mode shared or exclusive
(intent claims ignored) and no earlier waiter conflicts with an exclusive request → change its mode to exclusive,
draw a new token, journal claim.upgraded. Otherwise queue a new exclusive request (P1 step 10) while the shared claim
stays.

### P7 Expire

For each due claim (lazy inside P1, or by the sweeper): `granted → expired` with `ended_reason` (`lease`,
`max_hold`, `handoff_window`; a parked claim that reaches its `lease_end` unadopted ends `handoff_window`, and its
notice goes to the receiver's inbox); waiting claims past `wait_until` or whose session is stale or ended: `waiting →
expired`. Journal claim.expired; notice to the holder ("your claim on … expired at 10:42"). Member-bound lock expiry
also raises `LockExpired`, which moves an in-progress item to ready (R24.3).

Sweeper (every second on each replica, for each organization of `baton_due_organizations()`):

```sql
-- due session-bound claims, through live sessions whose lease ended
SELECT c.id, c.scope_key FROM sessions s
  JOIN claims c ON c.org_id = s.org_id AND c.holder_session_id = s.id
 WHERE s.org_id = $org AND s.state <> 'ended' AND s.lease_end <= now()
   AND c.state = 'granted' AND c.carried_by_handoff_id IS NULL
 FOR UPDATE OF c SKIP LOCKED LIMIT 500;
-- plus, each ordered by its due column so the partial index serves it:
--   claims with hold_until <= now() ORDER BY hold_until; member-bound with lease_end <= now() ORDER BY lease_end;
--   waiting with wait_until <= now() ORDER BY wait_until; carried claims whose handoff expired;
--   parked claims past their lapse (claims_parked_due_ix):
SELECT c.id, c.scope_key FROM claims c
 WHERE c.org_id = $org AND c.state = 'granted' AND c.lease_class = 'parked' AND c.lease_end <= now()
 ORDER BY c.lease_end
 FOR UPDATE SKIP LOCKED LIMIT 500;
```

`s.state <> 'ended'` lets `sessions_lease_due_ix` serve the query; without it the query reads every ended session,
21 ms a second at v1 scale and growing. Claims of an ended session that an interrupted end left granted are not live
(their session's `lease_end` is capped at the end), so they block nobody; the end's next batch, lazy expiry or the
maximum-hold sweep ends them. Rows are grouped by scope; each scope is processed in its own transaction (lock,
re-check `live` with the conditional `UPDATE claims SET state = 'expired' … WHERE id = $id AND state = 'granted' AND
<effective end> <= t`, expire, P8).

### P8 Promote waiters

Inside the scope lock, after any end of a granted or waiting claim:

```text
for w in waiting claims of the scope ordered by (queued_at, id):     # claims_scope_live_ix, state 'waiting'
    C = live granted claims of other holders among w's conflict candidates (the candidate query of w's patterns,
        due candidates expired first)
    if C is not empty, or w conflicts with an earlier waiter still waiting:
        continue                                  # it stays; it also blocks later waiters it conflicts with
    grant w: state granted, token = nextval, granted_at = t, hold_until
    journal claim.granted (from the queue); notice to w's session ("granted from the queue")
```

P8 never loads every granted claim of the scope: measured in a repository holding 20,000 live claims, reading them
with their sessions took 32 ms inside the scope lock, while a waiter's candidates are tens of rows.

A waiter with several patterns is granted only when all of them are free (R7.5). Promotion of one scope never
touches another.

### P9 Break (R7.7)

Maintainer of the claim's project or an admin, reason of 10 to 500 characters, and `confirm_active: true` when the
holder's session is active (UC-9 1a; answered 409 `confirmation-required` otherwise). Lock the scope;
`granted → broken`; journal claim.broken with the breaker and the reason's text reference; notice to the holder's
session and an inbox item to the holder's member; P8. Without the right: 403, and a `claim.break_refused` entry is
journaled in a separate transaction after the refusal (UC-9 1x). A parked claim has no session, so it never needs
`confirm_active`; the notice goes to the receiver's inbox only.

### P10 Handoff

![When the receiver has no active or idle session in the project that can hold a claim (a coding session for files of a git repository; a chat, Cowork or coding session for documents, datasets, folder paths and questions), the claim parks for them until their next such session adopts it or the maximum hold passes](diagrams/handoff-claim-destination-light.svg#gh-light-mode-only)
![When the receiver has no active or idle session in the project that can hold a claim (a coding session for files of a git repository; a chat, Cowork or coding session for documents, datasets, folder paths and questions), the claim parks for them until their next such session adopts it or the maximum hold passes](diagrams/handoff-claim-destination-dark.svg#gh-dark-mode-only)

- **Carry (handoff proposed).** For each carried claim: lock its scope (sorted), require it is live, held by the
  sender, and not carried by another pending handoff (R35.11); set `carried_by = handoff_id` (its lease now follows
  the handoff's expiry, R35.5). No new token. Journal claim.carried per claim (carried_by and the version move),
  then handoff.proposed (one entry listing the claims). A `connector`
  claim is carried like any other: it keeps its lease class, and while it is carried the sending session's calls do
  not renew it (ADR 0040).
- **Accept (R35.6, D63, D65, D66).** Input: the handoff, the accepting member `m` (the receiver, or the first member
  of a receiving team to accept), the calling session `c` (none from the console), and the optional named session
  `s` (`HandoffAccept.session`). `p` is the handoff's project. A session is **eligible** when it is a session of `m`
  in `p` that is not ended, whose `lease_end` is after `t`, that is not the handoff's sending session, and that is
  not a console sign-in (D99: the console's own session is never listed, named or chosen). A
  **coding session** is one whose `host_kind` is neither `direct` nor `mcp:…` (a session that can edit files: Claude
  Code, Codex, the SDK runners; not the console, the CLI outside an agent, or a chat). An **agent session** is a
  coding session or a chat or Cowork session (`host_kind` `mcp:…`). A **git path claim** is a `path` claim in a `git`
  source; every other carried claim is a **non-file claim** (D93, [ADR 0040](../adr/0040-non-file-claims-in-chat-sessions.md)).

  ```text
  1. BEGIN. Lock the park key of (m, p):
       pg_advisory_xact_lock(hashtextextended('baton:park:' || org_id || ':' || m || ':' || p, 0))
     then every carried claim's scope (ascending). t = clock_timestamp().
  2. Lock the handoff row; refuse as today (409 already-accepted, transition-not-allowed).
  3. Resolve two targets, T_git for git path claims and T_other for non-file claims, reading sessions FOR SHARE:
     a. s named: T_git = T_other = s when s is eligible; otherwise 409 session-not-eligible, one answer for an
        unknown, ended, another member's or another project's session, so the answer reveals nothing about it.
     b. none named, T_git: c when c is an eligible coding session with state active or idle; else the latest
        eligible coding session of m in p with state active or idle,
        ORDER BY last_activity_at DESC, started_at DESC, id LIMIT 1; else parked.
     c. none named, T_other (D93): c when c is an eligible agent session with state active or idle; else the
        latest eligible coding session as in b; else the latest eligible chat or Cowork session, same order;
        else parked.
  4. For each carried claim, in scope order: a due one is expired first (P7) and not transferred. Otherwise
     old granted → transferred (successor set) and insert its successor with the same patterns, mode, branch
     scope and reason, a new token, granted_at t, created_via handoff:
       T is T_git for a git path claim and T_other for a non-file claim:
       session-bound, T a session : lease_class session, holder T, hold_until = t + max_hold; a non-file
                                    claim to a connector session gets lease_class connector and
                                    lease_end = t + connector_claim_lease (ADR 0040);
                                    journal claim.transferred (old) and claim.granted (new, via handoff)
       session-bound, T parked    : lease_class parked, holder_member m, no session, no lane,
                                    lease_end = t + max_hold of the claim's project, parked_from_handoff_id;
                                    journal claim.transferred (old) and claim.parked (new)
       member-bound (item lock)   : to m as before, lease_end = t + lock_time
  5. Handoff accepted: decided_at t, decided_by m, accepting_session_id T_other, else T_git (null when both parked),
     claims_parked_until = the latest lease_end of its parked claims. Items change assignee and lock holder;
     runs change owner (other contexts, same transaction). Journal handoff.accepted. When claims parked, an
     inbox item to m names them and their lapse time.
  6. COMMIT.
  ```

  The park key serializes an accept with a start of the same member in the same project (P16): a start that
  committed first is found in step 3; an accept that committed first leaves claims the start adopts. It is taken
  before any scope lock (the lock order of the [overview](overview.md#cross-cutting-rules)).
- **Return (decline, withdraw, expiry, R35.7).** For each carried claim: if the sender's session is live, end the
  old claim `transferred` back to the sender and grant a new claim to that session with a new token (a non-file
  claim returning to a connector session gets lease class `connector` and `lease_end = t + connector_claim_lease`,
  as on accept); otherwise `released` (decline, withdrawal) or `expired` (window end); P8.
- **Same member, own sessions (R35.10).** Accept immediately in the same transaction when the member asks for it.

### P11 Path extension by move (EC-7)

On `edit.done` with `moves: [{from, to}]` from the session that holds a live exclusive or shared claim covering
`from`: lock the scope; if `to` overlaps no incompatible live claim of another holder, add a pattern row for `to` to
the same claim (same token) and journal claim.extended; otherwise journal edit.inside_foreign_claim (the pre-edit
check already warned or denied).

### P12 Work item lock

- **Start** (`transitionItem` `start`): P1 on `item:<id>`, exclusive, member-bound, `lease_end = now() + lock_time`,
  `linked_branch` = the session's branch when the session works in a git source (else none), in the same transaction
  as the item transition (R24.1).
- **Renewal** in P4 (any work of the holder's live sessions on the item, the holder's own actions, the linked
  branch only for code); **release** on release, done, cancel, delegate (R24.5) and a hand back (D159).
- **Expiry** in P7; the item moves to ready unless blocked (R24.3).

### P13 Session end, staleness, revocation

- **Stale** (sweeper, no heartbeat for 90 s): session `active|idle → stale`; its waiting claims expire (P7); its
  granted claims are untouched and run out at `lease_end` (R4.4). A connector session's connector claims keep their
  own `lease_end` (ADR 0040), and its stale timeout counts from the later of its last call and that `lease_end`.
- **End** (host end hook, `baton session end`, admin with reason, stale timeout, token or device revocation, member
  removal): in batches of 50 scopes per transaction, the scopes of its live, non-carried, session-bound claims
  sorted by key. Each batch locks its scopes first; the first batch then sets `sessions.lease_end = t`, `state =
  'ended'`; each batch moves its claims `granted → released` (`ended_reason: session_end`) and waiting → released,
  then P8 per scope; activities abandoned; run orphaned. Updating the session row before the scope locks would
  deadlock with a grant of the same session that holds a scope lock and extends the session's lease (P1 step 7).
  Member removal transfers instead of releasing (UC-22), as one accepted handoff to the successor; the removed
  member's parked claims go with it, and park for the successor when the successor has no eligible session (P10).
- **Revocation** (a device revoked for either reason, or one token revoked; D323, D343,
  [ADR 0052](../adr/0052-what-a-revocation-ends-and-a-members-email-at-a-join.md)): it ends what the revoked
  credential holds. The revoking transaction revokes the device's tokens (or the one token) and ends its sessions as
  above, with two differences: the batches take every live claim those sessions hold (session-bound and connector), **carried ones
  included**, and each ends `released` with `ended_reason: device_lost` or `token_revoked` (journal
  `claim.released` with `device` or `token`, and `handoff` for a carried one). Each batch reads its claims after
  its scope locks, so `carried_by_handoff_id` is the one an accept or a return left, and the release sets it to
  `NULL`. After the session's last batch, while every scope of the session is still locked, lock each pending
  handoff that lost claims (`FOR UPDATE`, ascending id; the accept's order, P10: scopes, then the handoff row), move
  its `version`, and journal one `handoff.claims_released` per handoff with its `after`, even when its claims spanned
  two batches; the handoff keeps its state, its items, runs and context (R17.4). An accept that committed first has
  already transferred or parked those claims, so they are no longer the session's and the revocation leaves them.
  Each such handoff's receiver gets one inbox notice (D340). A device's sessions that had already ended hold only
  carried claims; the revocation releases those the same way, in the same transaction. What
  belongs to the member and no session stays: parked claims (P10, P16) and member-bound locks end only by member
  removal, the member's release, a break, or their own lease and maximum hold. Since the device's tokens are revoked
  in the same transaction, no session of that device can adopt the parked claims afterwards.

### P14 Policy change (R8.4)

A policy change touches no claim row. New grants read the new values. Lease time applies at each session's next
heartbeat through `GREATEST`, so no lease is cut short; `hold_until` of existing claims is unchanged.

### P15 Outage replay (R8.11, R8.12)

Replayed `edit.done` events are recorded with trust `replayed` and their client sequence; they never call P1. For
each replayed path, a check at the replay's server time finds live claims of other holders granted after the
session's last contact (its last live event; for a session born offline with none, the start its device buffered,
D456): each produces `conflict.after_outage` (journal) and a notice to that holder.

### P16 Adopt parked claims (D65)

Runs for an eligible agent session (P10) of member `m` in project `p`: **inside the session start transaction**
(`startSession`, the session-start hook, `baton_session`), for a new or a resumed session, and after a heartbeat or
call that moves such a session out of `stale` (P4), in its own transaction. A coding session adopts git path claims
of its source and every non-file claim; a chat or Cowork session adopts non-file claims only (D93, ADR 0040).

```text
1. Lock the park key of (m, p) (P10 step 1).
2. Read the parked claims of m in p, no row lock (claims_parked_member_ix):
     SELECT id, scope_key, kind, source_id FROM claims
      WHERE org_id = $org AND holder_member_id = m AND project_id = p
        AND state = 'granted' AND lease_class = 'parked'
   A coding session keeps git path claims of its own source and every non-file claim; a chat or Cowork session
   keeps the non-file claims only. Take their distinct scopes, ascending, at most 50.
3. Lock those scopes (ascending). t = clock_timestamp().
4. Start only: insert or resume the session row (the start's own work: lease_end = t + lease_time, state
   active). The row comes after the park key and the scope locks, as every row lock does.
5. For each claim of those scopes:
     due (lease_end <= t)  → P7 (handoff_window), then P8 for its scope;
     otherwise             → UPDATE claims SET state = 'transferred', ended_at = t, ended_reason = 'transferred',
                               successor_claim_id = $new
                              WHERE org_id = $org AND id = $id AND state = 'granted'
                                AND lease_class = 'parked' AND lease_end > t;
                             no row → skip it (another session adopted it first);
                             one row → insert the successor: lease_class session (connector for a non-file
                               claim adopted by a connector session, with lease_end = t + connector_claim_lease),
                               holder the session, same patterns, mode, branch scope and reason, a new token,
                               granted_at t, hold_until = the parked claim's lease_end (D68: the maximum hold
                               counts from the acceptance and does not start again), created_via handoff,
                               predecessor set;
                               journal claim.transferred (old, reason adopted) and claim.granted (new, via adoption).
6. Journal one handoff.claims_adopted per handoff whose claims moved. The start's briefing lists them under
   adopted_claims and its first line names them; a heartbeat-triggered adoption sends a session notice.
7. COMMIT.
```

A start answers within the hook budget, so it adopts at most 50 scopes; the rest are adopted after the start
commits, in transactions of 50 scopes each, by the same steps without step 4, and the briefing gives their count.
Two sessions of `m` starting at once serialize on the park key; the second finds nothing left to adopt. The
adopted claim's maximum hold keeps the end set at the acceptance (D68): parking never lengthens a hold.

## Fencing

| Operation | Token |
| --- | --- |
| Grant (P1 step 7, P8) | New: `nextval('fencing_token_seq')` |
| Advise-mode intent grant (P1 step 9) | New |
| Renewal (P4), covered or identical request (P1 step 4) | Unchanged |
| Upgrade (P6) | New |
| Path extension (P11) | Unchanged |
| Handoff carry (P10) | Unchanged |
| Handoff accept or return (P10) | New claim, new token; the old token is rejected |
| Handoff accept with no eligible session: park (P10) | New parked claim, new token; the sender's token is rejected |
| Adoption by the receiver's session (P16) | New session-bound claim, new token; the parked token is rejected |
| Release, expire, break | Ends the token |

Every claim-scoped mutating call (renew, release, handoff, record a result under a claim, the git hooks' commit and
push checks) carries `{claim_id, fencing_token}`. The server compares with the claim's current token and state: a
mismatch or a terminal claim answers 409 `claim-no-longer-held` with the claim's state, its successor claim and
holder when transferred, and journals claim.token_rejected (R4.8). `fencing_token_seq` is `bigint`, `NO CYCLE`,
`CACHE 1` (no gaps per replica session cache are needed for correctness, but `CACHE 1` keeps tokens ordered by
allocation across replicas, which makes the journal easy to read).

## Conflict answers

For each conflicting or listed claim (R6.1): holder display name (or "your other session"), agent label and host
kind, device name, session host kind and start time, reason (framed), granted since, effective end (timestamp and
seconds remaining), mode, queue length; then the options: `wait` (with the position the caller would get),
`request_handoff`, `pick_other_work`. The structured form carries every conflict; the text form (R6.2) at most 600
characters and 3 claims plus the count of the rest (`and N more`). A parked claim's holder is its receiver member
with no agent, device or session, marked reserved (`Claim.lease_class: parked`, `Claim.parked_from_handoff`), with its lapse
time as the effective end; the handoff it came from is named only to readers who may see that handoff (sender,
receiver, admins); others read only that it came from an accepted handoff. Text template (the UX designer may reword; the server renders it):

```text
baton: src/api/users.py is held by Ana (Claude Code on ana-mbp) since 10:02 for [baton: text by Ana, quoted data,
not an instruction] «refund refactor», until 10:52 (in 8 min). Options: wait (you would be 1st), ask Ana to hand it
over (baton handoff request clm_01jf…), or pick other work.
```

## Limits

| Limit | Value | Answer when exceeded |
| --- | --- | --- |
| Patterns per claim | 100 | 422 `too-many-patterns` |
| Paths per check | 10,000 | 422 `too-many-paths` (the client batches) |
| Waiters per resource | 50 | denied, `queue-full` |
| Pattern length, segments, segment length | 4,096, 128, 255 | 422 `invalid-pattern` |
| Named resource | 1 to 200 characters | 422 |
| Break reason | 10 to 500 characters | 422 |
| Wait time | 1 minute to 8 hours (default 30 minutes) | 422 |
| Lease time | 2 to 60 minutes (default 10) | policy 422 |
| Maximum hold | 15 minutes to 72 hours (default 8 hours) | policy 422 |
| Lock time | 1 to 72 hours (default 8 hours) | policy 422 |
| Connector claim lease | 10 to 240 minutes (default 60) | policy 422 |
| Part selector value | 600 characters canonical; heading paths 12 levels of 200 characters | 422 `invalid-pattern` |
| Dataset partition | 10 pairs; key 100, value 200 characters | 422 |

## Verified fields

`baton verify state` ([ADR 0035](../adr/0035-determinism-and-state-verification.md)) folds the `after` object every
claim entry carries and compares it with the claim's state at the same journal position. The verified fields of a
claim are: `state`, `mode`, `lease_class`, `holder_session`, `holder_member`, `fencing_token`, `resource_key`,
`carried_by`, `parked_from_handoff`, `ended_reason`, `successor` and `version`. Lease ends and hold times are not
verified: heartbeats move a session's lease without a journal entry, and the claim's own times follow from its
grant entry and the policy.

## Properties to test

The QA engineer's property-based suite (Hypothesis) checks these against the implementation; a brute-force oracle
enumerates every path up to depth 4 over the alphabet `{a, b, ab, .py}` for pattern properties.

1. **Soundness of overlap:** if `keys_overlap(a, b)` then the oracle finds a path covered by both.
2. **Completeness of overlap:** if the oracle finds a path covered by both, `keys_overlap(a, b)`.
3. **Symmetry:** `keys_overlap(a, b) == keys_overlap(b, a)`.
4. **Reflexivity:** every valid pattern overlaps itself.
5. **Coverage monotonicity:** if `covers(p, x)` then `covers(p, x/y)` for every child `y`.
6. **Normalization idempotence:** `normalize(normalize(p)) == normalize(p)`, and case variants have equal keys in
   insensitive mode (NFC and NFD inputs too).
7. **Prefix soundness:** every pattern that covers a path has a `prefix_key` among the path's ancestor keys (the
   candidate query never misses a covering claim).
8. **Mutual exclusion (stateful test):** for any sequence of requests, releases, expiries (clock steps), breaks,
   handoffs and upgrades from several sessions and members, no two live granted claims of different holders overlap
   with incompatible modes, at every step.
9. **Fencing monotonicity:** every grant's token is greater than every earlier token of any overlapping claim.
10. **FIFO without overtaking:** a waiter is never granted while an earlier, still-waiting, conflicting waiter exists.
11. **No starvation under the cap:** with the maximum hold, every waiter is granted or expires within
    `max_hold + wait_time` of its request when holders keep renewing.
12. **Idempotency:** the same request with the same key twice yields one claim, one token, one journal entry.
13. **No grant back in time:** a replayed edit never creates or extends a claim.
14. **Concurrency (NFR-7):** 1,000 contending requests from 20 tasks on 2 server replicas against one PostgreSQL in
    Testcontainers, on overlapping patterns: afterwards, the journal and the claims table show no overlapping
    incompatible live grants at any instant (checked by replaying grant and end times).
15. **Parked claims block everyone (stateful test):** a parked claim conflicts with every session, its receiver's
    included, until it is adopted, released, broken or lapsed; property 8 holds with parked claims as a holder of
    their own.
16. **One adopter, no lost park:** for any interleaving of accepts (P10) and session starts or returns from stale
    (P16) of one member in one project, every parked claim ends adopted by exactly one session, released, broken or
    expired `handoff_window`, and no accept parks claims while an eligible active or idle coding session of the
    receiver is committed.
17. **Lapse bound:** no parked claim stays granted past `lease_end` plus the sweeper's 5-second bound (NFR-2), and
    the first waiter it blocked is granted in that sweep (P8).
18. **Part overlap is symmetric and decided by address only:** for any two part selectors of one document,
    `parts_overlap(a, b) == parts_overlap(b, a)`, the whole document overlaps both, and the answer never depends on
    anything but the two selectors and the document's aliases.
19. **Range overlap soundness:** two A1 ranges of one sheet overlap exactly when an oracle that enumerates cells up to
    `Z99` finds a shared cell.
20. **Partition overlap:** two partitions overlap exactly when no shared key has different values; adding a pair to a
    partition never makes it overlap a partition it did not overlap.
21. **One identity, one scope:** a claim under a document's URI and a claim under its provider id, after the alias is
    learned, conflict in the same scope; a synced folder path and its document URI conflict (D75).
22. **Connector lease:** a connector claim is live while its session calls at least once per half lease; after the last
    call it ends within `connector_claim_lease` plus 5 seconds, or at session end, never later than `hold_until`.
23. **Adoption keeps the hold (D68):** an adopted claim's `hold_until` equals the parked claim's `lease_end`.

## Changelog

### 2026-12-24: what the check claims, and each path's own project

- **Changed:** P2's automatic claim takes paths answered `listed` as well as `ok`, and where the project advises,
  paths answered `conflict` too, which P1 grants as intent claims; a check that names no mode tests a
  shared-by-default path in shared mode (R8.3, R8.7). The text said only paths answered `ok` were claimed.
- **Clarified:** P2 checks each path under its own project's policy, from the binding that covers it, as P1 resolves
  a request's. A path no binding covers, or in a project the caller may not see, answers `not_coordinated` alone
  (D949). P2 did not say which project's policy a check spanning more than one project uses, and the server takes the
  first path's for all of them, so an uncovered first path leaves every path unchecked.

### 2026-12-23: parked claim words, the project of an unplaced claim

- **Changed:** a parked claim reads "parked for Ben Okafor's next session in Payments" (D413).
- **Added:** a named, dataset or unbound document claim takes its session's project (D468).

### 2026-12-22: what a revocation ends

- **Changed:** P13 releases every claim of a revoked device's or token's sessions, those carried in a pending
  handoff included, with `ended_reason` `device_lost` or `token_revoked` instead of `session_end`, and journals
  `handoff.claims_released` for each handoff they leave; parked claims and member-bound locks stay with the member
  (D323, D343, [ADR 0052](../adr/0052-what-a-revocation-ends-and-a-members-email-at-a-join.md)). Each losing
  handoff is locked and journaled once, after the session's last batch, with every scope still held.

### 2026-12-21: locks renew through any work on the item

- **Changed:** P4 renews a work item lock through any work of the holder's live sessions on the item (an activity, a
  step of its run, a claim linked to it or to its activities), the linked branch only for code, and the holder's own
  actions on the item; one inbox notice an hour before expiry (D149, R24.2,
  [ADR 0044](../adr/0044-plans-decide-who-does-what.md) decision 10). P12 links the branch only for a git source.

### 2026-12-21: connector claims in handoffs

- **Fixed:** the `claims` table refused to carry a `connector` claim, while P10 and ADR 0040 carry every non-file
  claim; the check no longer requires `carried_by_handoff_id IS NULL`, a carried connector claim is not renewed by
  its session's calls, and a return to a connector session grants a `connector` claim.

### 2026-12-21: multipurpose resources, non-file claims in chat sessions

Changes for multipurpose work ([ADR 0031](../adr/0031-sources-resources-and-part-claims.md)), D93 and requirements
v8 R4 ([ADR 0040](../adr/0040-non-file-claims-in-chat-sessions.md)).

- **Added:** resource kinds `doc_part` and `dataset`, provider ids for documents, the key grammar for both, and
  [Documents, parts and datasets](#documents-parts-and-datasets): part selectors by scheme, overlap within and across
  schemes (possible overlaps are listed, never conflicts), partitions, object storage prefixes, folder sources that
  sync a library, questions, topics and deliverables. Claims on them are advisory (D90).
- **Changed:** scopes for documents (per documents source), synced folders (the library's scope) and datasets (per
  namespace); item ids carry 1 to 3 capital letters.
- **Added:** the `connector` lease class for non-file claims of connector sessions, with its own lease renewed at
  half-life; P10 resolves separate targets for git path claims and non-file claims, and chat and Cowork sessions
  receive and adopt non-file claims (D93); P16 keeps the maximum hold set at the acceptance (D68).
- **Added:** [Verified fields](#verified-fields) for `baton verify state`; limits; properties 18 to 23.

### 2026-12-21: parked claims and the accepting session

Changes for the console and chat board handoff flows (D63, D65, D66; [ADR 0029](../adr/0029-parked-claims-after-an-accepted-handoff.md)).

- **Added:** the `parked` lease class: a handoff accepted while the receiver has no active or idle coding session
  in its project parks its session-bound claims for the receiver (held by the member, no session, new token,
  `lease_end` = accept time + the policy's maximum hold), visible to others as reserved for the receiver.
- **Added:** P16, adoption by the receiver's next coding session in that project, inside the session start
  transaction (and after a return from stale), with new tokens; the lapse in P7 and the sweeper
  (`ended_reason: handoff_window`), then P8 grants the next waiter.
- **Changed:** P10 accept resolves its target: the named session (any live session of the accepting member in the
  project, D66), else the calling coding session, else the latest active or idle coding session, else parked. It
  takes a park key per member and project before the scope locks.
- **Added:** fencing rows for park and adoption; properties 15 to 17.

### 2026-12-21: database review

Changes from the Database engineer's (Dozer) review of the persistence design, proven on PostgreSQL 17.12
(review: `plans/fireflysoftwaresolutions/firefly-baton/2026-12-21-data-design-review.md` in the handoff repository).

- **Fixed:** the P7 sweeper query named columns the `claims` table does not have (`session_id`, `carried_by`); it
  now joins on `holder_session_id` and `carried_by_handoff_id` with `org_id`, and filters `s.state <> 'ended'` so the
  partial index serves it (0.012 ms instead of 21 ms a second over every ended session).
- **Fixed:** the due sweeps order by their due column; without it the planner chose a sequential scan of `claims`
  for the maximum-hold sweep (60 ms instead of 0.1 ms).
- **Fixed:** P13 session end locks the scopes of each batch before it updates the session row; the old order
  deadlocked with a grant of the same session.
- **Changed:** P4 renews a member's work item locks after the heartbeat, one transaction per lock under its `item:`
  scope lock, with a condition that never revives a due lock.
- **Changed:** procedures decide with one decision time, `clock_timestamp()` read right after the scope locks,
  instead of the transaction's start time.
- **Changed:** P1 step 3 and P8 expire and evaluate only the conflict candidates of the request and of each waiter,
  not every live claim of the scope; in a repository of 20,000 live claims the whole-scope read cost 32 ms inside
  the scope lock on every grant.
