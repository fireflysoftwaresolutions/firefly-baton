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

- The main branch is green in CI, and the restore drill passed on its latest commit.
- The work items of every branch merged since the last tag are closed.
- Immutable releases are on for the repository, so no published file and no release tag can change. Check it:

  ```bash
  gh api repos/fireflysoftwaresolutions/firefly-baton/immutable-releases
  ```

  The answer must say `"enabled":true`. While it says `false`, no release ships: a repository administrator turns
  immutable releases on in the repository's settings first.
- You have `dev`, uv, and rights to review the `release` environment of the repository.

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

## 2. Check the release before the tag

```bash
uv run python tools/release_version.py check v26.12.0
```

It exits with `0` when every distribution names the version and the CHANGELOG has its section with text. Otherwise it
lists each problem, such as
`packages/cli/pyproject.toml: firefly-baton-cli is '26.12.0.dev0', not '26.12.0'`, and ends with
`v26.12.0 must not be published from this commit`. Run the test gate of the delivery policy (`dev ci --run`) too.

## 3. Merge, then tag

Open one pull request for the release branch, and merge it with `dev pr merge` once CI is green. When the restore
drill has passed on the merged commit, tag it:

```bash
dev release
```

`dev release` refuses a tag that breaks the delivery policy, a release without CI evidence, and open work items of
the merged branches.

## 4. Approve the publication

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

The Homebrew jobs stay off until the `HOMEBREW_TAP` variable names the tap. Then they run after the release is
published and its install checks passed, and the formula takes baton's four wheels from the release's addresses.

## 5. Check what was published

On a clean machine, install the release with its tag's address, as a person would. On macOS or Linux:

```bash
curl --proto '=https' --tlsv1.2 -fsSL https://github.com/fireflysoftwaresolutions/firefly-baton/releases/download/v26.12.0/install.sh | sh
```

The script ends by printing the version it installed. Then verify the image, the release files, and their
attestations as an operator would; see [Install and verify the server image](install-the-server-image.md).

## If a release is wrong

A published release cannot be fixed: immutable releases keep its files and its tag as they are. Fix the cause on
the main branch and release the next patch version, such as `26.12.1`, from step 1.

## See also

[CHANGELOG](../../CHANGELOG.md) · [Install the clients](../how-to/install-the-clients.md) ·
[Install and verify the server image](install-the-server-image.md) · [Upgrade a deployment](upgrade.md) ·
[The release workflow](../../.github/workflows/release.yml)
