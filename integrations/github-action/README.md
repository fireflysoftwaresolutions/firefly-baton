# baton pull request check

This composite action fails a pull request whose changed paths sit under another holder's exclusive claim in an
enforce project, and writes baton's answer to the job summary. It runs where no member's machine has a say, so it
holds even when someone commits with `--no-verify` ([ADR 0027](../../docs/adr/0027-pull-request-check.md)).

## Use it

1. In the console, make a service token with the **read** scope only, and store it as the repository secret
   `BATON_CHECK_TOKEN`. Store it as a Dependabot secret with the same name too: GitHub gives the runs of
   Dependabot's pull requests only the Dependabot secrets, so without it they fail as a setup error.
2. Add a workflow. Pin the action by commit SHA, grant `contents: read` and nothing else, and check out the whole
   history, so the action can compare the pull request's base and head:

   ```yaml
   name: baton
   on:
     pull_request:
   permissions:
     contents: read
   jobs:
     claims:
       runs-on: ubuntu-latest
       steps:
         - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
           with:
             fetch-depth: 0
             persist-credentials: false
         - uses: fireflysoftwaresolutions/firefly-baton/integrations/github-action@<commit sha>
           with:
             baton-url: https://baton.example.org
             token: ${{ secrets.BATON_CHECK_TOKEN }}
             on-unreachable: pass
   ```

   Keep the `pull_request` event: it gives a fork's run no secrets. Never use `pull_request_target` for this check.

3. To make the check required, add it to the branch's protection rules. That is your organization's choice; baton
   cannot force it. Where the check is required and merges must never skip it, set `on-unreachable: fail`, and
   accept that merges wait while baton is down.

The action installs the baton CLI of its own commit from that commit's `uv.lock`, with the lock's versions and file
hashes, so the SHA you pin decides the CLI and everything it runs with. It runs `baton ci check-pr`, which lists the
changed paths (both sides of renames) and asks baton about them on the base branch. Claims of a session working on
the pull request's own branch count as the change's own, except for a pull request from a fork.

## Inputs

| Input | Required | Default | What it is |
| --- | --- | --- | --- |
| `baton-url` | yes | — | The baton server, `https://host[:port]` |
| `token` | yes | — | The read-only service token; pass it from a secret |
| `base`, `head` | no | the pull request's base and head commits | The commits to compare |
| `base-branch`, `head-branch` | no | the pull request's base and head branches | Where the change lands, and whose claims count as its own |
| `on-unreachable` | no | `pass` | What the check does when baton cannot answer, or when a fork's pull request has no token: `pass` with a warning, or `fail`. Set `fail` where the project's fail policy is closed |

## What the result means

| Result | When |
| --- | --- |
| Fails | A changed path is under another holder's exclusive claim in an enforce project; the summary names the holder and the claim |
| Passes, with baton's warning in the summary | baton answers `warn`, as it does where the project only advises |
| Passes | No conflict |
| Passes, not checked (warning) | baton cannot answer, or a fork's pull request has no token, and `on-unreachable` is `pass` |
| Fails, not checked (exit 6) | The same, with `on-unreachable: fail` |
| Fails (exit 2) | A setup error: the token secret is missing outside a fork, baton refuses the token (401, 403), or baton refuses the request (another 4xx); the log says which |

baton cannot answer when nothing answers within the client's timeout, when it answers 5xx, or when it still answers
429 after the client's retries. The check never passes silently: the summary and the log say `not checked`, and a
warning (`pass`) or error (`fail`) annotation shows it in the pull request. Run the job again when baton is back to
check the change.

When the check fails for a claim that is no longer needed, the holder releases it or hands it off, and you run the
job again.

## Pull requests from forks

A fork's owner names its branch, so the branch cannot vouch for whose work it is. The action detects a fork (the pull
request's head repository is not this repository, or is gone) and checks it with no claim counting as its own: every
claim on a changed path is another holder's, the author's own included. That detection is not an input, so no
workflow can switch it off.

GitHub passes no secrets to a run that a fork's pull request triggers, unless a private repository allows it, so in a
public repository such a run has no token and is `not checked`; it follows `on-unreachable`. A member who works from
a fork releases their own claims before the check, or pushes the branch to the repository itself.

See also: [the Claude Code plugin](../claude-code-plugin/README.md), [the Codex plugin](../codex-plugin/README.md).
