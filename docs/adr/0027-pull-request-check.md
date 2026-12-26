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
   writes the answer's text to the job summary; `warn` and `allow` pass.
5. **When baton cannot answer:** the workflow decides, with the action's input `on-unreachable` (`pass` by default,
   or `fail`), passed to the CLI as `--on-unreachable`. Hooks read the project's fail policy from a cache on the
   device ([ADR 0008](0008-integration-surfaces-and-fail-open.md), decision 6); a runner starts empty for every job and
   cannot read the policy while baton is down, so the workflow states it. `pass` matches baton's default (fail open);
   a project whose policy is fail closed sets `fail` in its workflow.
   - "Cannot answer" means no connection within the client's timeout, a 5xx answer, or a 429 after the client's
     retries. A refused token (401, 403) or another 4xx is a setup error and always fails, whatever the input says.
   - The check never passes silently: the job summary and the log say `not checked`, and on GitHub the log carries a
     warning annotation (with `pass`) or an error annotation (with `fail`), so the run shows it in the pull request.
   - With `pass` it exits 0; with `fail` it exits 6, the CLI's code for a denial because baton is unreachable.
6. **A fork's pull request:** the fork's owner names its branch, so the branch cannot vouch for whose work it is.
   The action detects a fork (the pull request's head repository differs from the workflow's repository, or is
   gone) and passes `--fork`; it is not an input, so a workflow cannot switch it off by mistake. With `--fork` the
   CLI sends no `own_branch`: every claim on a changed path counts as another holder's, the author's own included.
   - GitHub passes no secrets to a run that a fork's pull request triggers, unless a private repository allows it,
     so such a run has no token. A fork's pull request without a token is `not checked` and follows
     `on-unreachable`, as in decision 5.
   - A run without a token that is not from a fork is a setup error (the secret is missing) and always fails.
   - The check stays on the `pull_request` event; `pull_request_target`, which would give a fork's run the secret,
     is not used.

## Options considered

| Option | Trade-off | Verdict |
| --- | --- | --- |
| A. A pinned composite action calling `checkPaths` with `own_branch` (chosen) | Small, read-only, reuses the claim check; trusts the branch name as the pull request's identity | **Chosen** |
| B. A GitHub App with webhooks | Richer status and comments, but a hosted app, a private key, and write permissions | Rejected for v1 |
| C. Map GitHub logins to members and exclude the author's claims | Exact author, but a new identity mapping to keep and erase | Rejected; the branch says whose work it is |
| D. Next release (D46 option B) | No work now | Rejected by D46 |

When baton cannot answer (decision 5):

| Option | Trade-off | Verdict |
| --- | --- | --- |
| A. The workflow's `on-unreachable` input, `pass` by default, never silent (chosen) | Each repository states its own rule; a fail-closed project must also set it in the workflow | **Chosen** |
| B. Always pass | Simple, but a fail-closed project's required check lets every pull request through during an outage | Rejected |
| C. Always fail | Never hides an outage, but a required check then blocks every merge of every repository while baton is down | Rejected |
| D. Cache the project's policy between runs (`actions/cache`) | Follows the policy without an input, but a first run has no cache, the cache needs its own scope, and a fork's run can write it | Rejected |

A fork's pull request (decision 6):

| Option | Trade-off | Verdict |
| --- | --- | --- |
| A. Detect a fork in the action and send no `own_branch` (chosen) | No change to the server; a member who works from a fork is checked against their own claims too | **Chosen** |
| B. Qualify `own_branch` with the head repository | Exact, but sessions must record their repository: a server and contract change | Rejected for v1 |
| C. Skip the check for forks | No false failures, but any fork's pull request passes, whatever it touches | Rejected |
| D. Run on `pull_request_target` to get the secret | Forks are checked with a token, but the secret reaches a run a fork triggers; workflow hardening flags it | Rejected |

## Threats

| Entry point | Threat | Mitigation |
| --- | --- | --- |
| The connection from the runner to baton | Denial of service as bypass: baton is down or slow, and a required check passes every pull request | `on-unreachable: fail` for fail-closed projects; with `pass`, `not checked` in the summary and a warning annotation; the server's outage alerts, as for hooks |
| The connection from the runner to baton | Denial of service: an outage fails every required check and blocks every merge | `pass` by default; `fail` only where the project chose fail closed |
| The pull request's head branch name | Spoofing: a fork names its branch like a claim holder's branch and has those claims counted as its own | `--fork` from the event's repositories, not from an input; no `own_branch` for a fork |
| The pull request's head branch name and repository | Tampering: a fork's branch name injects shell into the action's script | Event values reach the script only through `env:`, never as `${{ }}` inside `run:`; the job summary never prints the branch name |
| The token input | Elevation: a fork's run gets the read token | `pull_request` only, never `pull_request_target`; the token has the `read` scope only |
| The token input | Information disclosure: the token leaks through a process list or a traced log | The token reaches the CLI only as the masked `BATON_TOKEN` variable, never as an argument; the job has `contents: read` only; every action pinned by commit SHA |
| The token input | Tampering: a missing or wrong secret hides the check behind "unreachable" | No token outside a fork, or a 401 or 403, always fails as a setup error |
| The workflow file | Tampering: the pull request edits its own workflow (`pull_request` runs the merge commit's workflow) to set `pass` or drop the step | Outside the check's power, as for any check; code owners on `.github/workflows` and a required check name are the organization's controls |

## Consequences

- A member who works on a pull request's branch from another session is not blocked by their own claims; a
  colleague's claim on the same path in an enforce project fails the check until it is released or handed off.
- The check reads claims only; it never claims, renews, or releases.
- Repositories opt in by adding the workflow; baton cannot force it, as it cannot force hooks. Branch protection
  that requires the check is the organization's choice.
- During an outage a required check passes with `not checked` by default; a project that wants merges to stop sets
  `on-unreachable: fail`, and then every merge waits until baton is back.
- A member who opens a pull request from a fork is checked against their own claims: they release them before the
  check, or push the branch to the repository itself. In a public repository, a fork's pull request is
  `not checked`, because GitHub gives it no token.
- Dependabot's pull requests come from the repository itself, not a fork, but GitHub gives their runs only the
  Dependabot secrets. Without the token stored there as well, they fail as a setup error (exit 2), loudly rather than
  unchecked; the repository stores `BATON_CHECK_TOKEN` as a Dependabot secret too.
- Anyone who can keep baton out of the runner's reach (DNS, an outage) gets `not checked` with `pass`. Where the check
  is required on a protected branch and merges must never skip it, set `fail` and accept that merges wait for baton.
- The check proves nothing for a pull request that changes the workflow file itself until a code owner approves it.
- Revisit option B of decision 6 if work from forks becomes common among members.

## Changelog

- **2026-12-22:** decision 4 no longer says the check follows the project's fail policy, which the CLI cannot read
  while baton is down; decision 5 adds the `on-unreachable` input and its exit codes, decision 6 the rule for a
  fork's pull request, and the Threats section covers both. The consequences add Dependabot's pull requests, whose
  runs get only the Dependabot secrets.
