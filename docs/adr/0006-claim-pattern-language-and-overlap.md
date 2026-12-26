# ADR 0006: The claim pattern language, its overlap procedure, exempt paths and the claims map

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** Software architect (The Architect); approved by the tech lead (Morpheus); Performance analyst (The Merovingian) consulted
- **Settles:** OQ-8, OQ-15, OQ-16, OQ-17, OQ-20; applies D5 and D18

## Context

General glob overlap is a regular-language intersection (spec, Risks). Checks must never need the repository's file
list (R5.5) and must stay fast at 2 million files and 50,000 active claims (NFR-1). Paths differ in case and Unicode
form across macOS, Windows and git (OQ-15). A monorepo can belong to several teams (OQ-16). Documents have URIs, not
paths (OQ-17). devkit's crew scopes use `?` and character classes; the design does not (OQ-20). The console needs a
claims map with no file tree (OQ-8).

## Decision

1. **Language.** A pattern is a sequence of `/`-separated segments. A segment is `**` (zero or more segments) or a
   segment glob made of literal characters and `*` (zero or more characters, never `/`). `?`, `[...]`, `{...}`,
   `!` prefixes, backslash escapes and regular expressions are refused with 422 and the allowed syntax (OQ-20).
   Limits: 4,096 characters per pattern, 255 per segment, 128 segments, 100 patterns per claim.
2. **Coverage.** Every pattern covers what it matches and everything under it: `P` means `P/**` unless it already
   ends with `**` (R5.3; `src/api` is `src/api/**`; a file has nothing under it, so a literal file name is exact
   in practice).
3. **Normalization.** NFC, `/` separators, no leading `./`, no empty or `.` segments, no `..`, no absolute paths
   (R3.2). The comparison key is `casefold(NFC(p))` unless the project's policy sets `path_case: sensitive`
   (default `insensitive`, OQ-15).
4. **Overlap.** Two patterns overlap when some path is covered by both. The decision procedure is a memoized dynamic
   program over segments whose segment step is a memoized dynamic program over characters; both are polynomial in
   the pattern lengths and never look at files. Algorithm, proof sketch and worked examples in
   [claims.md](../architecture/claims.md#overlap-decision-procedure).
5. **Branch scope (D5).** A path claim holds a branch scope: every branch by default, or one branch, or a branch
   pattern in the same language without the coverage rule. Two path claims overlap only if their branch scopes
   overlap and their path patterns overlap.
6. **Candidate index.** Each pattern stores its literal prefix key (the leading segments without `*`). Candidates
   for a checked path are the claims whose prefix key is one of the path's ancestors (an equality lookup); for a
   checked pattern also those whose prefix key lies under the pattern's own prefix (a range scan). Root-prefixed
   patterns (`**/*.md`) are always candidates and need a maintainer in enforce projects (R8.9).
7. **Exempt paths (D18).** A path that matches an exempt pattern is never claimed automatically and never covered by
   a broader claim. An explicit claim whose pattern is a literal equal to an exempt path is an exact exempt claim:
   it conflicts only with exact claims on the same key. Pattern-versus-pattern overlap ignores exemptions otherwise,
   which may report a conflict whose only shared paths are exempt: a conservative over-approximation, accepted and
   documented, because the exact test needs automaton complement and product.
8. **Monorepos (OQ-16).** A source may be bound to several projects with pairwise disjoint path prefixes; claims stay
   scoped to the source (one scope lock per repository), and a path's project, for policy and visibility, is the
   binding whose prefix covers it.
9. **Documents (OQ-17).** Document URIs are normalized (lowercase scheme and host, default port removed,
   percent-encoding normalized to uppercase hex with unreserved characters decoded, fragment removed, query kept).
   A URI ending in `/` covers every URI that starts with it; others are exact. Scope: scheme and host.
10. **Named resources.** `kind:name`, compared exactly, no hierarchy (R3.5).
11. **Claims map (OQ-8).** The tree of a project is built from the patterns of its live claims plus the distinct
    paths of `tool.recorded`, `commit.recorded` and `claim.*` journal entries of the last 30 days, never from file
    listings; a pattern node shows the pattern as written. A tree from the git host is a later option.

## Options considered

| Option | Decidable and fast | devkit compatibility | Verdict |
| --- | --- | --- | --- |
| A. Literal segments, `*`, `**`, coverage closure (chosen) | Yes: polynomial dynamic programs | Most devkit scopes; `?` and classes refused | **Chosen** |
| B. Full gitignore-style globs (`?`, classes, braces, negation) | Intersection still decidable, but negation needs complement; classes multiply segment states | Full | Rejected for v1: complexity in the correctness core; widen later with automata if asked |
| C. Prefix-only claims (directories and files, no wildcards) | Trivial | Poor | Rejected: `**/*.sql` is a real need |
| D. Expand patterns against the file tree | Exact | — | Rejected by R5.5 |
| Case-sensitive comparison by default | Exact for git on Linux | — | Rejected: unsafe on macOS and Windows checkouts |

## Consequences

- The pattern code lives in `baton_protocol.paths` so the server, the CLI and the hooks normalize identically; a
  property-based suite checks the procedure against a brute-force oracle over a small alphabet ([claims.md](../architecture/claims.md#properties-to-test)).
- Over-approximated conflicts near exempt paths are possible; the answer names the patterns, and an exact claim on
  the exempt file is the workaround.

> **Amended by [ADR 0031](0031-sources-resources-and-part-claims.md)** (2026-12-21): resource kinds `doc_part` and `dataset`, provider ids for documents, part and partition overlap, folder sources that sync a library.
