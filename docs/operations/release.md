# Release a version

This guide is for the maintainers who release baton: how a version goes from the main branch to PyPI, the container
registry, and the GitHub release, and how to check what was published.

## What a release publishes

| What | Where | Signed with |
| --- | --- | --- |
| The four client packages: `firefly-baton-protocol`, `firefly-baton-sdk`, `firefly-baton-devkit-import`, `firefly-baton-cli` | PyPI, by trusted publishing | An attestation for every file |
| The server | The image `ghcr.io/fireflysoftwaresolutions/firefly-baton-server:<version>` only | A cosign signature and an attested SBOM |
| The Claude Code and Codex plugins, the skill, the ChatGPT app, and the cloud setups | Files of the GitHub release, with the SBOM | `SHA256SUMS` and its cosign signature |

The server is not on PyPI: it depends on pyfly from a git tag, which no package index can hold, so it ships only as
the image. Versions follow CalVer, `YY.MM.PATCH`: `26.12.0` is the first release of December 2026. Tags are
`vYY.MM.PATCH`.

## Before you begin

- The main branch is green in CI, and the restore drill passed on its latest commit.
- The work items of every branch merged since the last tag are closed.
- You have `dev`, uv, and rights to review the `pypi` and `release` environments of the repository.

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

The tag starts the release workflow. It checks the tag, the versions, and the CHANGELOG again, runs the test gate,
and builds the distributions, the image, and the integration files. Nothing is published until every build job
passed; each publishing job then waits for a reviewer of its environment:

| Job | Environment | It publishes |
| --- | --- | --- |
| Publish to PyPI | `pypi` | The four client packages, with their attestations |
| Publish the image | `release` | The image, then its cosign signature and SBOM attestation, and checks both |
| Attach the files | `release` | The integration files, the SBOM, the image's digest, `SHA256SUMS`, and its signature; then downloads them again and checks them |

A last job installs the published CLI from PyPI and checks the attestation of every file.

## 5. Check what was published

Install the CLI from PyPI on a clean machine, and verify the image and the release files as an operator would; see
[Install and verify the server image](install-the-server-image.md).

## See also

[CHANGELOG](../../CHANGELOG.md) · [Install and verify the server image](install-the-server-image.md) ·
[Upgrade a deployment](upgrade.md) · [The release workflow](../../.github/workflows/release.yml)
