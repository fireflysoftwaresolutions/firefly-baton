# ADR 0027: A pull request check outside the member's machine

- **Status:** Accepted
- **Date:** 2026-12-21
- **Deciders:** the tech lead (Morpheus), D46; designed by the Software architect (The Architect)
- **Applies:** D46 (TM-05)
- **Amends:** [ADR 0008](0008-integration-surfaces-and-fail-open.md)

## Context

Hooks and git hooks run on the member's machine, and under R40 nothing can force them on: `--no-verify`, a removed
plugin or a repository's git configuration silently turns coordination off (TM-05). ADR 0008 accepted that as the
nature of guardrails. D46 asks for one check that runs where the member's machine has no say: the pull request.

Forces: the check must not need write access to the repository or to baton; it must know which claims are the pull
request's own (its author's session on its branch) without mapping GitHub accounts to members; it must stay
advisory where the project is advisory; it must run on GitHub Actions with a pinned, least-privilege action.

## Decision

1. **Where:** a composite GitHub Action, `integrations/github-action/` ([packaging.md](../../contracts/packaging.md#pull-request-check-d46)),
   pinned by commit SHA, with `contents: read` only. It runs `baton ci check-pr --base <sha> --head <sha>
   --base-branch <base> --head-branch <head>`.
2. **What it asks:** `checkPaths` with the pull request's changed paths (both sides of renames), its source, `branch` set
   to the base branch (where the change lands), no session and no `auto_claim`, and `own_branch` set to the head branch: claims held by a session working
   on that branch of the same source, or by that session's member for a lock, are the change's own and count as
   held, not as conflicts.
3. **Credential:** a service token with the `read` scope only, under the `api_tokens` surface; `checkPaths` without
   `auto_claim` needs only `read`.
4. **Outcome:** `deny` (a path under another holder's exclusive claim in an enforce project) fails the check and
   writes the answer's text to the job summary; `warn` and `allow` pass. An unreachable baton follows the project's
   fail policy, as hooks do.

## Options considered

| Option | Trade-off | Verdict |
| --- | --- | --- |
| A. A pinned composite action calling `checkPaths` with `own_branch` (chosen) | Small, read-only, reuses the claim check; trusts the branch name as the pull request's identity | **Chosen** |
| B. A GitHub App with webhooks | Richer status and comments, but a hosted app, a private key, and write permissions | Rejected for v1 |
| C. Map GitHub logins to members and exclude the author's claims | Exact author, but a new identity mapping to keep and erase | Rejected; the branch says whose work it is |
| D. Next release (D46 option B) | No work now | Rejected by D46 |

## Consequences

- A member who works on a pull request's branch from another session is not blocked by their own claims; a
  colleague's claim on the same path in an enforce project fails the check until it is released or handed off.
- The check reads claims only; it never claims, renews, or releases.
- Repositories opt in by adding the workflow; baton cannot force it, as it cannot force hooks. Branch protection
  that requires the check is the organization's choice.
