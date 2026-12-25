# Release a version

This guide is for the maintainers who release baton: how a version goes from the main branch to the GitHub release
and the container registry, and how to check what was published.

## What a release publishes

| What | Where | Checked with |
| --- | --- | --- |
| The four client distributions, `firefly-baton-protocol`, `firefly-baton-sdk`, `firefly-baton-devkit-import`, and `firefly-baton-cli`, each as a wheel and an sdist | Files of the GitHub release `v<version>` | A build provenance attestation for every file, and `SHA256SUMS` with its cosign signature |
| The CLI's requirements file and install scripts: `firefly-baton-cli-requirements.txt`, `install.sh`, and `install.ps1` | Files of the GitHub release | The same |
| The Claude Code and Codex plugins, the skill, the ChatGPT app, the cloud setups, the server's SBOM, and the image's digest | Files of the GitHub release | The same |
| The server | The image `ghcr.io/fireflysoftwaresolutions/firefly-baton-server:<version>` only | A cosign signature and an attested SBOM |

Nothing goes to PyPI or any other package index
([ADR 0054](../adr/0054-clients-ship-from-the-github-release-never-an-index.md)). Anyone can register baton's
names on an index, so every installer takes baton's files from the release by their address and SHA-256: the wheels
name each other that way, and the install scripts install only what the hashed requirements file lists. The server
ships only as the image. Versions follow CalVer, `YY.MM.PATCH`: `26.12.0` is the first release of December 2026.
Tags are `vYY.MM.PATCH`.

## Before you begin

- The main branch is green in CI, and the restore drill and the performance check passed on its latest commit.
  A failed performance check names each budget it missed, such as
  `Claim check, one path (NFR-1): p99 260 ms over 200 measurements, budget 200 ms: missed`: fix the path, or attach
  a profile that shows the cause and add the Product owner's waiver for the version to `e2e/perf/waivers.json`
  ([Check the performance budgets](#check-the-performance-budgets)).
- The work items of every branch merged since the last tag are closed.
- Immutable releases are on for the repository, so no published file and no release tag can change. Check it:

  ```bash
  gh api repos/fireflysoftwaresolutions/firefly-baton/immutable-releases
  ```

  The answer must say `"enabled":true`. While it says `false`, no release ships: a repository administrator turns
  immutable releases on in the repository's settings first.
- The repository's settings hold what the release workflow relies on ([below](#repository-settings-the-release-relies-on)).
- You have `dev` and uv, and you are a required reviewer of the `release` and `homebrew` environments.
- You have a Mac and a Windows machine with WSL 2, each with Docker running Linux containers, for the start of the
  release image ([below](#start-the-release-image-on-macos-and-on-windows-before-you-approve)).
- For the surface check, you have your own Claude account on an individual plan (Free, Pro, Max, or Ultra) and your
  own ChatGPT Plus or Pro account, which includes Codex. For the SDK and API surfaces, you have your own
  pay-as-you-go Claude API and OpenAI API accounts, each with an API key.

## Repository settings the release relies on

The release workflow publishes only from a `v*` tag on the main branch, after a reviewer approves. These settings of
the repository make that hold: without them, anyone with write access could push to the main branch, move a tag, or
publish with no approval.

| Setting | What it holds |
| --- | --- |
| Ruleset `main: pull request and ci passed`, on the default branch | Every change arrives through a pull request, with 0 approvals required. The pull request merges only when the `ci passed` check from GitHub Actions passed: the last job of `ci.yml`, which fails when any other job failed, was cancelled or was skipped. No force push and no deletion. Nobody bypasses it, administrators included: `dev pr merge` merges a pull request once its checks pass and needs no bypass. |
| Ruleset `release tags: never moved or deleted`, on `refs/tags/v*` | Nobody updates or deletes a `v*` tag, administrators included. |
| Ruleset `release tags: created by repository admins only`, on `refs/tags/v*` | Only a repository administrator creates a `v*` tag. |
| Environment `release` | The `ghcr` and `github-release` jobs wait for the repository owner, its required reviewer. It deploys only from `v*` tags, and administrators cannot bypass the review. |
| Environment `homebrew` | The same reviewer, `v*` tags only, and no bypass, for the `homebrew-tap` job. It alone holds the secret `HOMEBREW_TAP_TOKEN` ([the tap](../../packaging/README.md)). |
| Immutable releases | On: no published file and no release tag can change. |
| Actions: full-SHA pinning required | GitHub refuses a workflow that uses an action by a tag or a branch instead of a full commit SHA. |
| Actions: default token permissions read | A workflow or job without a `permissions` block gets a read-only `GITHUB_TOKEN`, and the token cannot approve pull requests. Every workflow here sets its own block. |

The person who pushes the tag may approve its run, since one person maintains releases today. When a second
release maintainer joins, add them as a reviewer of both environments and turn on **Prevent self-review**, so that
no one approves their own release.

Read the settings back before the first tag of a new repository, and after any change to them:

```bash
gh api repos/fireflysoftwaresolutions/firefly-baton/rules/branches/main
gh api repos/fireflysoftwaresolutions/firefly-baton/rulesets --jq '.[] | {name, target, enforcement}'
gh api repos/fireflysoftwaresolutions/firefly-baton/environments \
  --jq '.environments[] | {name, can_admins_bypass, protection_rules}'
gh api repos/fireflysoftwaresolutions/firefly-baton/environments/release/deployment-branch-policies
gh api repos/fireflysoftwaresolutions/firefly-baton/environments/homebrew/deployment-branch-policies
gh api repos/fireflysoftwaresolutions/firefly-baton/actions/permissions
gh api repos/fireflysoftwaresolutions/firefly-baton/actions/permissions/workflow
```

The first answer lists `deletion`, `non_fast_forward`, `pull_request` and `required_status_checks` with the context
`ci passed`. The rulesets answer lists the three rulesets, each `"enforcement":"active"`. Each environment answers
`"can_admins_bypass":false` and a `required_reviewers` rule, and each deployment policy is `{"name":"v*","type":"tag"}`.
The Actions answers say `"sha_pinning_required":true` and `"default_workflow_permissions":"read"`. A job name
changed in `ci.yml` must change the required check too, or no pull request can merge.

## 1. Prepare the release branch

From an up-to-date main branch:

```bash
dev branch new release/26.12.0
uv run python tools/release_version.py set 26.12.0
uv lock
uv run python tools/build_integrations.py
```

`set` writes the version into every `packages/*/pyproject.toml` and every pin between them; `build_integrations.py`
copies the skill into both plugins and stamps the CLI's version on the plugins, the marketplace, and the skill.

Then move the CHANGELOG's **Unreleased** entries under a section for the version, such as
`## [26.12.0] - 2026-12-29`. That section becomes the release notes.

## 2. Check each surface on a real account

The automated suite reaches no vendor account, so before the tag you use each surface with your own account on an
individual plan, or for the SDK and API surfaces your own pay-as-you-go API account, and write what you saw on the
surface's page. Nothing here needs a Team, Business, or Enterprise plan
([ADR 0023](../adr/0023-individual-plans-only.md)).

1. Run the release branch's server where the vendors reach it, as
   [the connector release check](../security/connector-release-check.md#before-you-start) says, with Claude
   connectors, the ChatGPT app, and API and SDK tokens switched on for your organization
   ([Deploy baton](deploy.md#5-let-claude-chatgpt-and-cloud-sessions-reach-baton)).
2. On each surface of the table below, connect baton as its page says, then check three things: you sign in, a
   claim you make there shows on the console board, and the MCP App board shows in the chat where the host renders
   it. For the Claude and ChatGPT connectors, follow [the connector release check](../security/connector-release-check.md)
   too. For an SDK or API surface, signing in is the program's first call to baton with a delegated token from
   `baton delegation token`, and no host renders the board.
3. On the surface's page, fill the surface's row of the **Release check** table: the release's tag, your plan, the
   date, and the result.

| Surfaces | Their page | When one does not pass |
| --- | --- | --- |
| claude.ai on the web, Claude Desktop chat, Cowork | [Connect Claude](../connect-claude.md#release-check) | The release waits for a fix |
| ChatGPT on the web and in the desktop app | [Connect ChatGPT](../connect-chatgpt.md#release-check) | Write what the account allowed, such as the read tools only; the release goes on, since ChatGPT is best effort |
| Claude Code in the terminal and in the Code tab of Claude Desktop | [The Claude Code plugin](../../integrations/claude-code-plugin/README.md#release-check) | The release waits for a fix |
| Claude Code on the web | [Claude Code cloud sessions](../../integrations/claude-code-cloud/README.md#release-check) | The release waits for a fix |
| The Codex CLI and the Codex app | [The Codex plugin](../../integrations/codex-plugin/README.md#release-check) | The release waits for a fix |
| Codex cloud | [Codex cloud](../../integrations/codex-cloud/README.md#release-check) | The release waits for a fix |
| The Claude Agent SDK, the Claude API's MCP connector, Claude Managed Agents, the OpenAI Agents SDK, and the Responses API with remote MCP | [Programs on an agent SDK or API](../connect-sdk-and-api.md#release-check) | The release waits for a fix |

A filled row names the tag, the plan with its vendor's name, such as `Claude Pro` or `ChatGPT Plus`, or for an SDK
or API surface the API account of its vendor, `Claude API` or `OpenAI API`, and the date as `YYYY-MM-DD`:

```markdown
| claude.ai on the web | v26.12.0 | Claude Pro | 2026-12-29 | Passed: sign-in, a claim on the console board, the MCP App board |
```

Then check that every page names this release, a plan, and a date for each of its surfaces:

```bash
BATON_SURFACE_CHECK=1 uv run pytest e2e/packaging/test_surface_pages.py
```

It fails naming each row that does not. Commit the pages to the release branch, so the release ships them.

## 3. Check the release before the tag

```bash
uv run python tools/release_version.py check v26.12.0
```

It exits with `0` when every distribution names the version and the CHANGELOG has its section with text. Otherwise it
lists each problem, such as
`packages/cli/pyproject.toml: firefly-baton-cli is '26.12.0.dev0', not '26.12.0'`, and ends with
`v26.12.0 must not be published from this commit`. Run the test gate of the delivery policy (`dev ci --run`) too.

## 4. Merge, then tag

Open one pull request for the release branch, and merge it with `dev pr merge` once CI is green. When the restore
drill and the performance check have passed on the merged commit, tag it:

```bash
dev release --draft
```

`dev release --draft` tags the merged commit, pushes the tag, and creates the tag's release as a draft with the
CHANGELOG section as its notes. Always pass `--draft`: without it, `dev release` publishes the release before the
workflow has built its files, immutable releases keep that release empty for good, and the workflow stops at it, so
the version can never ship. `dev release` refuses a tag that breaks the delivery policy, a release without CI
evidence, and open work items of the merged branches.

## 5. Approve the publication

The tag starts the release workflow, which works in this order:

1. **It checks the tag.** The versions, the CHANGELOG section, and the test gate, again.
2. **It builds the release files.** The four distributions, the protocol first, then the SDK, the devkit importer,
   and the CLI: in each wheel and sdist, a dependency on another of the four names that wheel on this release by its
   address and SHA-256. Then the requirements file, the install scripts written for this release, the image, and
   the integration files, with the cloud setups stamped with this release's tag and the SHA-256 of its `install.sh`.
3. **It installs before it publishes.** The install scripts, written for a local copy of the release's files,
   install the CLI and run it on Linux, macOS, and Windows runners. A changed hash of a file stops them.
4. **It publishes, once you approve.** The publishing jobs wait for a reviewer of the `release` environment. The
   workflow then creates the release as a draft, uploads every file, attests the build provenance of each one,
   writes `SHA256SUMS`, which lists the install scripts too, signs it with cosign, and only then publishes the
   release. The image goes to ghcr.io with its signature and its SBOM attestation.
5. **It installs what it published.** On a Linux, a macOS, and a Windows runner, a check job runs the system's
   paste command with the tag's address in a new home folder and checks that `baton` runs at the version. On Linux,
   it also downloads every file and checks it with `gh attestation verify`, `SHA256SUMS`, and the cosign signature.

### Start the release image on macOS and on Windows before you approve

The workflow's `image` job starts the image on PostgreSQL 17 on a Linux runner and makes a claim through it
(`tools/ci_image.py`). GitHub's macOS runners on Apple silicon have no nested virtualization, so they cannot start a
Linux container, and Docker on its Windows runners runs Windows containers only. Before you approve the publishing
jobs, start the same image on a Mac and in WSL 2 on Windows. On each, with Docker running Linux containers, uv, the
GitHub CLI, and the repository at the tag:

```bash
git checkout v26.12.0 && uv sync --locked
gh run download <run-id> --name server-image --dir image
docker load --input image/server-image.tar
uv run python -m tools.ci_image ghcr.io/fireflysoftwaresolutions/firefly-baton-server:26.12.0
```

`<run-id>` is the tag's run of the release workflow, as `gh run list --workflow release.yml` lists it; its
`server-image` artifact is kept for 7 days. The check installs and migrates a database on PostgreSQL 17, starts the
image on it, waits for its health check, and ends with
`claim: a session started through the image claimed reports/q4-refunds.md exclusively: granted` and exit code `0`.
Any other end names what failed, and the release waits for a fix. On Windows, run it inside a WSL 2 distribution, with
Docker Desktop's WSL 2 engine or Docker Engine installed there. The image is built for `linux/amd64`: on a Mac with
Apple silicon, turn on Rosetta in Docker Desktop, or start Colima with `--vm-type vz --vz-rosetta`.

The Homebrew jobs stay off until the `HOMEBREW_TAP` variable names the tap. Then they run after the release is
published and its install checks passed, and the formula takes baton's four wheels from the release's addresses.

## 6. Check what was published

On a clean machine, install the release with its tag's address, as a person would. On macOS or Linux:

```bash
curl --proto '=https' --tlsv1.2 -fsSL https://github.com/fireflysoftwaresolutions/firefly-baton/releases/download/v26.12.0/install.sh | sh
```

The script ends by printing the version it installed. Then verify the image, the release files, and their
attestations as an operator would; see [Install and verify the server image](install-the-server-image.md).

## Check the performance budgets

The performance check (`performance.yml`) runs on every push to the main branch, every night, and by hand from
**Actions › performance › Run workflow** on a release branch. It loads the NFR-6 data set into PostgreSQL 17, starts a
server on it, sends 100 claim checks a second to it as NFR-6's load, and meanwhile times claim checks of one, 1,000
and 10,000 paths and a `pre-push` of 100,000 paths; it also opens a plan's board of 1,000 cards 100 times. Each time
is judged against its row of the [budget table](../architecture/overview.md#performance-budgets). The run's
`performance` artifact holds every measurement (`performance.json`) and the server's log.

The server is one replica of a v1 deployment: 4 workers. For one minute the check also sends it 250 claim checks a
second, its share of the check burst of 500 a second on two replicas, and judges every one-path check of that minute
against the same budget. The runner shares its 4 vCPUs with PostgreSQL and the load, so the burst's verdicts are
reported with the others but block no release; the one-path checks at 100 a second and the `pre-push` of 100,000
paths do. Gating the burst needs a larger runner
([ADR 0057](../adr/0057-run-calibration-journal-coverage-agent-notices-and-v1-capacity.md)).

Run the same check on a quiet machine before you ask for a run on GitHub:

```bash
BATON_PERF=1 uv run pytest packages/server/tests/integration/test_board_performance.py
BATON_PERF=1 BATON_PERF_RESULTS=performance.json uv run pytest e2e/perf
```

The full data set needs about 16 GB of disk for Docker and about 10 minutes to load. `BATON_NFR6_SCALE=0.1` loads a
tenth of it, to try the check on a small machine; only the full scale counts for a release.

When a budget misses, the release waits for one of two things (R53.5):

- **A fix.** Profile the path (start from the server's log in the artifact, then py-spy or the request's trace),
  fix the cause, and run the check again.
- **A waiver.** The Product owner accepts the miss for this version. Commit the profile that shows the cause, and add
  an entry to `e2e/perf/waivers.json` in the release branch's pull request:

  ```json
  {"budget": "Claim check, one path (NFR-1)", "statistic": "p99", "version": "26.12.0",
   "profile": "e2e/perf/profiles/26.12.0-check.svg", "approved_by": "the Product owner's name",
   "reason": "why the miss can ship"}
  ```

  The check passes the miss of that budget and statistic only (a waiver of the one-path p50 does not pass its p99),
  only for that version, and only while the profile is a file in `e2e/perf/profiles`.

## If a release is wrong

A published release cannot be fixed: immutable releases keep its files and its tag as they are. Fix the cause on
the main branch and release the next patch version, such as `26.12.1`, from step 1.

## See also

[CHANGELOG](../../CHANGELOG.md) · [Install the clients](../how-to/install-the-clients.md) ·
[Install and verify the server image](install-the-server-image.md) · [Upgrade a deployment](upgrade.md) ·
[The release workflow](../../.github/workflows/release.yml)
