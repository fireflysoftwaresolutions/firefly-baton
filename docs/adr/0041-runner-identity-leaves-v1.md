# ADR 0041: The cloud runner identity leaves v1

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** the tech lead (Morpheus), R40; recorded by the Software architect (The Architect); Backend engineer
  (Tank), Database engineer (Dozer) and Security engineer (The Keymaker) informed
- **Applies:** R40, D30
- **Amends:** [ADR 0009](0009-identity-tokens-and-authentication.md) (runner tokens), [ADR 0023](0023-individual-plans-only.md)
  (what v1 does not build)

## Context

ADR 0009 accepted a platform workload token from a cloud runner (Claude Code on the web and self-hosted
environments, Codex cloud) and exchanged it for a 12-hour baton runner token (RFC 8693), for environments an admin
mapped. ADR 0023 already left Codex cloud's OIDC identity out of v1 because it is Enterprise only. The tech lead's R40
check of 2026-12-21 finds the same for Claude Code: self-hosted environments, which carry the runner JWT
(`CLAUDE_CODE_SESSION_ACCESS_TOKEN`), are Team and Enterprise only (code.claude.com: the Availability and limitations section of the Self-hosted environments page). No individual plan issues a runner identity baton could verify.

## Decision

1. **Not in v1:** the runner token exchange (`exchangeToken`, `POST /v1/auth/token`), runner environments
   (`listRunnerEnvironments`, `createRunnerEnvironment`, `updateRunnerEnvironment`), the tables
   `runner_environments`, `runner_member_subjects` and `runner_token_uses`, and the lookup
   `baton_runner_environments_for_issuer`. They stay in the contracts marked `x-baton-release: next`, so the next
   release adds them without a new design; the v1 server does not route them (404), and v1 migrations do not create
   the tables.
2. **Cloud sessions in v1** use the member's connector token (D30): device kind `cloud`, trust `cloud_reported`,
   advise-only enforcement, as ADR 0009 already allows when no runner token exists.
3. The token kind `runner`, the device fields `runner_platform` and `runner_environment_id`, and the trust level
   `cloud_runner` stay as reserved values; nothing in v1 writes them.

## Options considered

| Option | Trade-off | Verdict |
| --- | --- | --- |
| A. Mark the runner exchange next release, kept in the contracts (chosen) | No v1 code path, no lost design; reserved enum values cost nothing | **Chosen** |
| B. Delete the operations and tables from the contracts | Smaller contracts, but the next release redesigns what is already reviewed | Rejected |
| C. Keep it in v1 for teams that have Enterprise plans | Contradicts R40 | Rejected |

## Consequences

- The Backend engineer removes the exchange route and its tests from v1, or keeps the code unrouted behind the
  release flag; the Database engineer leaves the three runner tables out of the v1 migration chain.
- The threat model's "cloud runner identity" entry point moves to the next release.

> **Amended** (2026-12-24, D788; the requirements' R38.17 and R38.22): the runner identity is **later**, not next
> release. It waits until individual plans only (R38.19) is lifted, so no release plans it yet. The four operations
> of decision 1 are marked `x-baton-release: later`, their summaries start with `Later:`, and v1 still answers 404 for
> them; `x-baton-release: next` stays for what the next release builds (openapi.yaml, "Next release and later").
> Decision 1 also said v1 migrations do not create the three runner tables: revision 0002 creates
> `runner_environments`, `runner_member_subjects` and `runner_token_uses`, with forced row-level security, and
> nothing in v1 writes them (a member's data export and erasure read `runner_member_subjects`, which is empty). They
> stay: dropping them now and adding them again later costs two revisions for no gain. Only
> `runner_environments_issuer_ix` and `baton_runner_environments_for_issuer` are not created. The third integration
> class of the architecture overview is cloud sessions on the member's connector token (decision 2), not cloud
> runners with a runner token.
