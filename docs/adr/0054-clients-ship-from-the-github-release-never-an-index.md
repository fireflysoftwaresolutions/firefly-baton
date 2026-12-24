# ADR 0054: The clients ship from the GitHub release and never from a package index

- **Status:** Accepted
- **Date:** 2026-12-24
- **Deciders:** Software architect (The Architect); approval: the tech lead (Morpheus). The Security engineer (The
  Keymaker) is consulted on the threats; the Release engineer (Link) and the DevEx engineer (Kid) review it before
  they build it
- **Applies:** the developer's decision of 2026-12-24 that baton is never published on PyPI; D768, D769, D770;
  C-CI-02, C-CI-11
- **Amends:** [ADR 0022](0022-client-platforms.md) decision 10, which this ADR replaces whole

## Context

ADR 0022 decision 10 shipped the four client distributions (`firefly-baton-protocol`, `firefly-baton-sdk`,
`firefly-baton-devkit-import`, `firefly-baton-cli`) on PyPI and installed the CLI with `uv tool install
firefly-baton-cli` or pipx. The developer decided that baton is never published on PyPI or any other index. Third-party
packages still come from PyPI at the versions uv.lock pins.

That decision opens a dependency confusion risk: baton's four names are not registered on PyPI, so anyone can register
them, as an unrelated project already holds `pyfly`. Any install that resolves one of the four by name from an index
would then install that project's code. The forces:

1. **No index holds baton's names, and no installer asks one for them.** Every one of the four comes from the release's
   own files, by URL and SHA-256. Every third-party package is pinned by hash from uv.lock.
2. **One command that a person can paste** on macOS, in Windows 11 PowerShell and on Linux, and the same command to
   upgrade.
3. **Cloud agent environments** (Claude Code cloud, Codex cloud) install the same pinned files behind a network
   allowlist.
4. **Programs depend on the SDK** without an index, and their own lockfile pins it.
5. **Integrity of every release file:** a build provenance attestation, the cosign-signed `SHA256SUMS` the release
   already writes, and an install check of the published release on all three systems.
6. **What must not change:** the server image on ghcr.io and the integration zips; the Homebrew jobs stay off until
   `HOMEBREW_TAP` names a tap; hooks keep the absolute launcher path (C-DX-01); the clients keep Python 3.11 or later.

The spikes behind this ADR ran on 2026-12-24 with uv 0.13.7 (the pinned uv) and pip 26.3.1, against the release's
wheels served from a local server and an index that answers 404 to every request and logs the names it is asked for.
They found:

| Claim | Version | Evidence | Kind |
| --- | --- | --- | --- |
| A program that depends only on the SDK wheel's URL makes uv ask the index for `/simple/firefly-baton-protocol/`; with today's `==` pins, `uv tool install` of the CLI wheel's URL asks it for `firefly-baton-sdk` | uv 0.13.7 | `uv lock` and `uv tool install` against the logging index | primary (spike) |
| When the requirements name the four by direct URL, uv asks the index only for third-party names | uv 0.13.7 | the logging index's log | primary (spike) |
| `uv tool install` checks no hash, neither in `--constraints` nor in `--with-requirements`: a changed hash of the CLI wheel, the protocol wheel or httpx installs anyway | uv 0.13.7 | exit 0 with zeroed hashes | primary (spike) |
| `uv pip install --require-hashes --only-binary :all: -r <file>` installs every package, and stops at a changed hash of the CLI wheel, the protocol wheel or httpx | uv 0.13.7 | exit 1, "Hash mismatch for …" | primary (spike) |
| uv and pip accept a dependency that a wheel's metadata names by direct URL, and both check a `#sha256=` fragment on it | uv 0.13.7, pip 26.3.1 | a changed fragment stops both | primary (spike) |
| uv_build writes a direct URL dependency into the wheel's metadata; in the workspace the member's `workspace = true` source still wins | uv 0.13.7, uv_build 0.14 | `Requires-Dist` of the built wheel, `uv sync` of the workspace | primary (spike) |
| A program's uv.lock records the SHA-256 of a direct URL dependency, a transitive one included, and `uv sync --frozen` stops at a changed one | uv 0.13.7 | exit 1 with a zeroed hash in uv.lock | primary (spike) |
| pip in hash mode refuses an unhashed command-line URL beside a hashed constraints file, so pipx with the release's file cannot install the CLI from its URL | pip 26.3.1 | "Hashes are required in --require-hashes mode" | primary (spike) |
| Release files redirect to `release-assets.githubusercontent.com` | GitHub, 2026-12-24 | `curl -I` of a release asset | primary |
| The repository has immutable releases turned off | GitHub, 2026-12-24 | `gh api repos/…/immutable-releases`: `enabled: false` | primary |
| uv 0.13.7's archives have these SHA-256 values: `aarch64-apple-darwin.tar.gz` 81b811b5…, `x86_64-apple-darwin.tar.gz` 20c47e4c…, `x86_64-unknown-linux-gnu.tar.gz` c5221ff4…, `aarch64-unknown-linux-gnu.tar.gz` 71279f8d…, `x86_64-pc-windows-msvc.zip` 0cdc5b38…, `aarch64-pc-windows-msvc.zip` 505d9e65… (full values in [packaging.md](../../contracts/packaging.md#the-install-scripts)) | uv 0.13.7 | astral-sh/uv release `.sha256` files; the macOS arm64 archive hashed again locally | primary |

Not verified: that uv checks the managed CPython archive it downloads against its own embedded checksums (secondary:
uv's documentation and its download metadata, not read at the pinned version), that the default "package managers"
allowlist of Claude Code cloud includes `pypi.org`, `files.pythonhosted.org` and `release-assets.githubusercontent.com`,
and that a copied console script launcher (`baton.exe`) runs from another folder on Windows 11. The release workflow's
install checks on Windows runners verify the last one before anything is published.

## Decision

1. **Nothing is published to an index.** Every client file is a file of the GitHub release `v<version>` of
   `fireflysoftwaresolutions/firefly-baton`, under
   `https://github.com/fireflysoftwaresolutions/firefly-baton/releases/download/v<version>/`. The release holds the four
   wheels and their sdists, `firefly-baton-cli-requirements.txt`, `install.sh` and `install.ps1`, the integration zips,
   the server SBOM and image reference, `SHA256SUMS` and its Sigstore bundle. The server image stays on ghcr.io.
2. **The wheels name each other by URL and hash.** In each built wheel and sdist, every dependency on another of the
   four is a direct reference to that wheel on the same release, with its SHA-256 as a fragment:
   `firefly-baton-protocol @ https://github.com/…/releases/download/v26.12.0/firefly_baton_protocol-26.12.0-py3-none-any.whl#sha256=<hash>`.
   The source keeps `==<version>` pins, which the workspace resolves to its members; the release build writes the
   references, building the protocol, then the SDK, then the devkit importer, then the CLI, so each hash is known
   when a dependent is built. Any installer that reads a wheel's metadata, uv, pip or a program's lock, then never
   asks an index for one of baton's names and refuses a replaced file even without a hashed requirements file.
3. **The CLI installs only through the release's install scripts.** `install.sh` (macOS, Linux) and `install.ps1`
   (Windows 11) are written for each release and embed its version, the SHA-256 of its requirements file and the
   SHA-256 of uv 0.13.7's archive for each platform. A script downloads that uv and checks it, downloads the
   requirements file by the tag's URL and checks it, creates a virtual environment of uv-managed CPython 3.13 in a
   folder of that version, and runs `uv pip install --require-hashes --only-binary :all:` from the file. uv runs with
   `--no-config`, and the script drops every `UV_*` and `PIP_*` variable for its own calls, so no configuration of the
   person's or an agent's can turn off hashes or point uv at another index. A version installs beside the current one,
   and a link (`current`) switches to it only after the new one runs, so an upgrade never leaves a half-installed CLI
   under the hooks. The script body is one function called on the last line, so a truncated download runs nothing.
   The paste commands, the folders, the variables and the exit codes are in
   [packaging.md](../../contracts/packaging.md#the-install-scripts).
4. **The requirements file is complete.** `firefly-baton-cli-requirements.txt` lists the four by URL with
   `--hash=sha256:` and every package the CLI and both extras install on the three systems from uv.lock, with its
   hashes and markers; the install scripts install everything it lists, so the `devkit` and `watch` parts come with
   every install. It is read only with `--require-hashes`; `--find-links`, `--constraints`, `uv tool install` and
   pipx are no longer install paths.
5. **Programs depend on the SDK wheel's URL.** A program names
   `firefly-baton-sdk @ <release URL of the wheel>#sha256=<hash>` (extras included, such as `[claude-agent-sdk]`);
   the SDK brings the protocol by URL and hash (decision 2), and the program's uv.lock records both hashes. A program
   on pip lists both wheels by URL with `--hash` and installs with `--require-hashes`. The git tag with a
   subdirectory is not a supported source: it builds from source and its pins are the workspace's.
6. **Cloud environments run the same install script.** The Codex cloud and Claude Code cloud setup scripts, in the
   release's zips, carry the release tag and the SHA-256 of that tag's `install.sh`, download it by the tag's URL,
   check it and run it. `BATON_REF` must be a release tag; another tag than the one stamped needs its
   `BATON_INSTALL_SHA256` too. The network allowlist is `github.com` and `release-assets.githubusercontent.com` (the
   release files, uv, and uv's managed CPython), plus `pypi.org` and `files.pythonhosted.org` (third-party wheels, by
   hash), or the host of `BATON_PYPI_MIRROR` instead of the PyPI pair.
7. **Integrity.** The release workflow creates the release as a draft, uploads every file, attests the build
   provenance of each one with `actions/attest-build-provenance`, writes and signs `SHA256SUMS` (which lists the install
   scripts too) as today, and only then publishes it. Immutable releases are on for the repository before the first
   release that ships these scripts (D770, C-CI-11), so a published file and its tag can no longer change. A check job
   then installs from the published release on Linux, macOS and Windows runners with the paste command of each system,
   and verifies every file with `gh attestation verify` and `SHA256SUMS`. Before anything is published, the same
   scripts, written for a local copy of the release, install and run on the three systems.

   > **Amended** (2026-12-24, the Security engineer's distribution review, threat model "Changes the contracts must
   > carry" item 15): the release workflow fills only a draft, the one `dev release --draft` created with the
   > CHANGELOG notes or one it creates for a tag pushed without it; it stops before it uploads a file when the tag's
   > release is already published, refuses a draft holding a file it did not build, and checks the uploaded set
   > before it publishes, since with immutable releases a release published before its files stays locked half
   > filled. A read-only job (`contents: read`) checks the tag's release before the image is pushed, so a re-run of a
   > published release pushes, signs and attests nothing, and the draft step creates a draft only when
   > `gh release view` answers `release not found`: any other error of it (a 502 of the API) stops the run instead
   > of creating a second draft (`tools/ci/release_draft.sh`). The install scripts refuse `BATON_INSTALL_DIR` and
   > `BATON_BIN_DIR` values a shell would read as code in the profile line they write (exit 2). `baton doctor`'s
   > install check reads each of the four distributions in the CLI's environment, so a protocol or an SDK installed
   > by name beside a release CLI is reported ([packaging.md](../../contracts/packaging.md#the-install-scripts)).

8. **Homebrew** takes baton's four wheels from the release's URLs (`packaging/homebrew/formula.py --url-base` of the
   tag) and every other package from `files.pythonhosted.org` as today. The jobs stay off until `HOMEBREW_TAP` names a
   tap, and run after the release is published.
9. **No placeholder projects on PyPI** (D769). A placeholder is a publication, which the developer ruled out. The
   residual risk is a person who types `pip install firefly-baton-cli` from habit and gets a squatter's package. No
   document names an index install, and `baton doctor` reports a CLI that was not installed from the release (its
   `direct_url.json` names no release file) with the command that replaces it.

## Options considered

| Option | Trade-off | Verdict |
| --- | --- | --- |
| A: install scripts that run `uv pip install --require-hashes` from the release's hashed file into a versioned folder (decision 3) | Every file is checked by hash, and baton's names never reach an index; but baton maintains two small scripts and its own install folder, and `uv tool list` does not show the CLI | **Chosen** (D768) |
| B: `uv tool install` of the CLI wheel's release URL, with the requirements file as constraints | One uv command, upgrades with uv's own tools; but uv 0.13.7 checks no hash in either file (spike), so a replaced third-party file installs, which breaks force 1 | Rejected |
| C: a wheelhouse zip per platform (six of them) on each release, installed with `uv tool install --no-index` | No PyPI hosts in a cloud allowlist; but six large archives per release, redistribution of every third-party license, and still no hash check inside `uv tool` | Rejected for now; it returns if an organization needs installs without PyPI |
| pipx with the requirements file | Familiar to Python users; but pip in hash mode refuses the CLI's unhashed URL beside the hashed file (spike), and pipx upgrades its shared pip by name | Rejected |
| A shipped `pyproject.toml` and `uv.lock` installed with `uv sync --frozen` | uv checks every hash; but the lock must hold release URLs before the files exist, and the CLI lands in a project folder, not on the `PATH` | Rejected |
| Keep `==` pins in the wheels and rely on every installer having the full hashed file | Fewer changes to the build; but a program that names only the SDK asks the index for the protocol (spike), the exact confusion path | Rejected: decision 2 |
| Direct URL references committed in each `pyproject.toml` | The source tag itself names no index dependency; but every version change rewrites four URLs, the lock holds URLs of tags that do not exist between releases, and no hash can be committed before the build | Rejected: the build writes them |
| The person's own uv instead of the pinned one | No download; but the installer would run whatever uv is first on the `PATH`, untested and unchecked | Rejected: the script checks its uv's archive |
| A runtime override of the release base URL for tests | One script for tests and releases; but an environment variable that redirects downloads is an abuse path | Rejected: tests get a script written for their local base |
| Register the four names on PyPI as empty placeholders | Closes name squatting for people who type an index install; but it is a publication on PyPI | Rejected (D769, decision 9) |
| A self-update command in the CLI | Upgrades from inside baton; but a downloader inside every hook's process, and a second install path to secure | Rejected: the paste command upgrades |

## Consequences

- An upgrade is the paste command again; `baton doctor` names how the CLI was installed and prints the upgrade
  command for that way. Hooks keep a stable launcher: the CLI maps a path inside a version folder to the `current`
  link that leads to the same file, as it already maps a Homebrew keg to its `opt` link.
- People who installed a pre-release CLI with `uv tool install` or pipx keep it until they remove it; the install
  script refuses to replace a `baton` it did not write and prints the removal command.
- A cloud environment needs four hosts, two of them GitHub's; an organization that mirrors PyPI sets
  `BATON_PYPI_MIRROR`, and third-party files are still checked by hash.
- Each release writes its install scripts and stamps the cloud setup scripts after the wheels exist, so these files
  are built in the release workflow, not committed. The committed `integrations/codex-cloud/setup.sh` refuses to run
  without the hash of an install script.
- The release can no longer be fixed by replacing a file once published (immutable releases); a broken release is
  followed by a new patch release.
- The delivery policy publishes the GitHub release and the image; PyPI leaves it, with its environment and trusted
  publishers.

> **Amends [ADR 0022](0022-client-platforms.md)** (2026-12-24): decision 10 (distribution) is replaced by this ADR.
