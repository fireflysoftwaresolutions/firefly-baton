# Packaging the clients

This page is for whoever prepares a release or changes what the client packages hold. baton's clients are never
published on PyPI or any other index ([ADR 0054](../docs/adr/0054-clients-ship-from-the-github-release-never-an-index.md)):
every client file is a file of the GitHub release `v<version>`, and no installer ever asks an index for one of
baton's four names, which anyone could register there. Third-party packages come from PyPI, each pinned by hash.

| Release file | What it is | People and programs use it with |
| --- | --- | --- |
| `install.sh`, `install.ps1` | The CLI's installers for macOS and Linux, and for Windows 11 | The paste commands of [the CLI's install guide](../packages/cli/README.md#install) |
| `firefly-baton-cli-requirements.txt` | Every package an install of the CLI holds, each with its hashes; baton's four by the release's URL | The install scripts; by hand only with `uv pip install --require-hashes --only-binary :all: -r` |
| `firefly_baton_<name>-<version>-py3-none-any.whl` and `.tar.gz` | The protocol, the SDK, the devkit importer and the CLI, each naming the others by the release's wheel URL and SHA-256 | A program names the SDK wheel's URL with its hash ([contracts/packaging.md](../contracts/packaging.md#programs-and-the-sdk)) |
| `baton-<integration>-<version>.zip` | The integrations people install from a file; the two cloud zips carry a `setup.sh` stamped with the SHA-256 of `install.sh` | [Codex cloud](../integrations/codex-cloud/README.md), [Claude Code cloud](../integrations/claude-code-cloud/README.md) |
| `SHA256SUMS`, `SHA256SUMS.sigstore.json` | The SHA-256 of every file, and its keyless cosign signature by the release workflow | `sha256sum --check`, `cosign verify-blob` |

Every file also has a build provenance attestation: `gh attestation verify <file> --repo
fireflysoftwaresolutions/firefly-baton --deny-self-hosted-runners --signer-workflow
fireflysoftwaresolutions/firefly-baton/.github/workflows/release.yml --source-ref refs/tags/v<version>`. The server ships as the container image on ghcr.io
([Operations](../docs/operations.md)), and a Homebrew tap takes baton's wheels from the release once the tap exists.

The release workflow, `.github/workflows/release.yml`, builds all of them from a `v*` tag. The commands below are the
ones it runs, so you can try a release on your own machine first.

## Build and check the distributions

Build the four distributions, each naming the others by the release's wheel URL and SHA-256, and check them, at the
version of the tag you plan:

```bash
python3 tools/release_dists.py build dist
python3 tools/release_dists.py check dist v26.12.0
python3 tools/check_packaging.py dist v26.12.0
```

`release_dists.py build` builds the protocol, the SDK, the devkit importer and the CLI in that order, each from a copy
of its folder in which every `==<version>` pin on another of the four becomes
`<name> @ https://github.com/fireflysoftwaresolutions/firefly-baton/releases/download/v<version>/<wheel>#sha256=<hash>`.
The committed `pyproject.toml` files keep their pins, which the workspace resolves to its members.

`release_dists.py check` confirms that `dist` holds exactly the eight files, each reference to another of the four
naming that wheel's URL and SHA-256, in any spelling of the name an installer accepts. `check_packaging.py` reads
inside each wheel and sdist, because a published release file can never be replaced:

- the license and the notice, and no tests or compiled caches in a wheel;
- no secrets: no `.env`, `.pypirc`, `*.pem` or SSH key file, and no private key or token of baton, GitHub, PyPI, AWS,
  Anthropic or OpenAI in any file;
- the tag's version in the metadata;
- complete metadata: a summary, the license expression, `Requires-Python >=3.11`, project URLs, the classifiers of
  macOS, Windows, Linux, and Python 3.11, and a Markdown README with no relative link.

A clean run ends with `check_packaging: the 8 files in …/dist are fit to publish as 26.12.0`. Each problem is one
line that names the file and the fix, and the run exits 1.

## Write the requirements file and the install scripts

```bash
python3 tools/export_requirements.py --dist dist --out release
python3 tools/release_installers.py --version 26.12.0 --requirements release/firefly-baton-cli-requirements.txt --out release
python3 tools/release_installers.py --version 26.12.0 --requirements release/firefly-baton-cli-requirements.txt --check release
```

`export_requirements.py` writes `firefly-baton-cli-requirements.txt`: baton's four wheels by the release's URL with
`--hash`, and every package the CLI and its `devkit` and `watch` extras install on macOS, Windows, and Linux, at the
version `uv.lock` pins, with the hash of each of its files and the marker of a package only some systems need.

`release_installers.py` writes `install.sh` and `install.ps1` from the templates in `packaging/installers/`,
embedding the version, the SHA-256 of that requirements file, and the SHA-256 of uv 0.13.7's archive for each
platform, from `packaging/installers/uv.json`. `--check` confirms that the scripts are exactly those for the tag's
`https://` URL and the pinned uv: the release never ships a script with another base.

The scripts download uv and the requirements file, check both by hash, and run
`uv pip install --require-hashes --only-binary :all:` into a folder of that version, then switch the `current` link to
it only after the new version runs. [contracts/packaging.md](../contracts/packaging.md#the-install-scripts) has their
steps, folders, settings, and exit codes.

## Try the install scripts before a release

`tools/tests/test_release_installers.py` builds a local copy of a release from your checkout, serves it on
127.0.0.1, and runs the script of your system against it: a full install, a second run, an upgrade while a process
of the old version runs, a changed hash of the CLI's wheel, of httpx and of the requirements file, a foreign `baton`
in the launcher's folder, wrong settings, a truncated download, and the uninstall. It downloads uv 0.13.7, CPython
3.13 and the third-party wheels as a person's install does, into a home folder of its own:

```bash
uv run --frozen pytest tools/tests/test_release_installers.py
```

CI runs it on Linux, macOS and Windows for every pull request, and the release workflow runs it again before it
publishes anything.

To try a script by hand, write one for a local base and serve the folder; the shipped scripts have no setting that
changes where they download from:

```bash
python3 tools/release_dists.py build ~/Development/.tmp/baton-release --url-base http://127.0.0.1:8765
python3 tools/export_requirements.py --dist ~/Development/.tmp/baton-release --out ~/Development/.tmp/baton-release --url-base http://127.0.0.1:8765
python3 tools/release_installers.py --version 26.12.0.dev0 --requirements ~/Development/.tmp/baton-release/firefly-baton-cli-requirements.txt \
  --out ~/Development/.tmp/baton-release --url-base http://127.0.0.1:8765
python3 -m http.server 8765 --bind 127.0.0.1 --directory ~/Development/.tmp/baton-release &
BATON_INSTALL_DIR=~/Development/.tmp/baton-try BATON_BIN_DIR=~/Development/.tmp/baton-try/bin BATON_NO_MODIFY_PATH=1 \
  sh ~/Development/.tmp/baton-release/install.sh
```

Use the version your `pyproject.toml` files declare, stop the server when you are done, and remove both folders.

## Write the Homebrew formula

`packaging/homebrew/formula.py` writes the formula to the file `--out` names, from the wheels in `dist` and the
versions `uv.lock` pins. Keep it outside the repository, which holds no copy:

```bash
uv run python packaging/homebrew/formula.py --dist dist --out ~/Development/.tmp/baton-formula/firefly-baton-cli.rb
```

baton's wheels come from the release's GitHub URL of their version, every other package from `files.pythonhosted.org`
at the version `uv.lock` pins, and Homebrew installs each by URL and SHA-256 with `--no-deps`. Every package installs
from its pure-Python wheel where it has one, because Homebrew builds an sdist's build backend from source too, and
uv_build, which builds baton and one of its dependencies, then needs a Rust toolchain. The markers of `uv.lock` are decided for
macOS and Python 3.14, so Windows-only and Linux-only packages stay out. Running it again with the same files changes
nothing and says `is current`.

The release workflow's `homebrew-formula` job writes the tap's copy the same way, after the release is published and
its install checks passed, then audits, installs, and tests it. The `homebrew-tap` job, which builds nothing and so
is the only one to hold the tap's token, then pushes that copy to the tap.

## Try the formula before a release

Install the formula from a temporary tap, with baton's wheels taken from your `dist` folder. Keep the files outside
the repository, for example in `~/Development/.tmp/baton-formula`:

1. Write a copy that points at your local wheels:

   ```bash
   uv run python packaging/homebrew/formula.py --dist dist \
     --out ~/Development/.tmp/baton-formula/firefly-baton-cli.rb --url-base "file://$PWD/dist"
   ```

2. Check that the install upgrades nothing else on your Mac. If this lists any formula, `brew install` upgrades it:

   ```bash
   brew outdated python@3.14 $(brew deps python@3.14)
   ```

3. Make a temporary tap, trust it, and add the formula:

   ```bash
   brew tap-new --no-git local/baton-check
   brew trust --tap local/baton-check
   cp ~/Development/.tmp/baton-formula/firefly-baton-cli.rb "$(brew --repository local/baton-check)/Formula/"
   ```

4. Audit, install, and test it:

   ```bash
   brew audit --strict --formula local/baton-check/firefly-baton-cli
   brew install --formula local/baton-check/firefly-baton-cli
   brew test local/baton-check/firefly-baton-cli
   ```

5. Remove it all again:

   ```bash
   brew uninstall --formula local/baton-check/firefly-baton-cli
   brew untrust --tap local/baton-check
   brew untap local/baton-check
   ```

On an M-series Mac the install takes about 20 seconds, and `brew test` runs `baton --help` and `baton whoami`.

## Set up the tap once

The `homebrew-formula` and `homebrew-tap` jobs stay off until the tap exists. To turn them on:

1. Create the public repository `fireflysoftwaresolutions/homebrew-baton` with a `main` branch. The job adds
   `Formula/firefly-baton-cli.rb` at the first release.
2. Set the repository variable `HOMEBREW_TAP` to `fireflysoftwaresolutions/homebrew-baton`.
3. Give the `homebrew` environment the secret `HOMEBREW_TAP_TOKEN`: a fine-grained token with contents read and
   write on the tap only.
4. Make `fireflysoftwaresolutions/firefly-baton` public before the first release: `brew audit --online` checks
   that the formula's homepage answers.

## If something fails

| What you see | What to do |
| --- | --- |
| `check_packaging: … ships tests (…)` | Keep tests out of the package's `src` folder, then build again. |
| `… is a secret's kind of file` or `… holds a … token` | Remove the file or the value, rotate the secret if it was ever real, and build again. Nothing was published. |
| `its metadata says version 26.12.0.dev0, the tag says 26.12.0` | Run `uv run python tools/release_version.py set 26.12.0` and `uv lock`, then build again. |
| `release_dists: … requires '…'; it must be '…'` | A wheel names another of the four by a pin, another URL or another hash: build `dist` again with `tools/release_dists.py build`, with the same `--url-base` as the check. |
| `export_requirements: … holds none for firefly-baton-sdk` or `… baton wheels of 26.12.0, 26.12.1` | `dist` is not one release's wheels: empty it and run `tools/release_dists.py build dist` again. |
| `export_requirements: uv export gave '…', which is not an exact version with its hashes` | A dependency of the CLI comes from git, a path or a URL, which cannot be pinned by hash. Depend on a release from PyPI and run `uv lock`. |
| `release_installers: … differs from the script written for …` | The scripts were written with `--url-base` or `--uv-manifest`: write them again without either. |
| `Requirements contain conflicting URLs for package firefly-baton-…` | The requirements file and the wheels name different bases: build both with the same `--url-base`. |
| `formula: … has no firefly_baton_sdk-26.12.0-py3-none-any.whl` | `dist` holds another release's files: empty it and run `tools/release_dists.py build dist` again. |
| `formula: cannot evaluate the marker "…"` | A dependency in `uv.lock` depends on the Mac's processor or macOS release, which one formula cannot decide for every Mac. Read that dependency in `uv.lock`, and change `ENVIRONMENT` in `formula.py` only when one value holds for every Mac. |
| `formula: … has no sdist and no py3-none-any wheel in uv.lock` | A dependency ships only platform wheels: the formula cannot install it without a build. Pin a version that has a pure wheel or an sdist, and run `uv lock`. |
| `Refusing to load formula … from untrusted tap` | Run `brew trust --tap <tap>` for the tap you made. |
| `brew audit --online` says a baton wheel is `not reachable (HTTP status code 404)` | Before the release, the GitHub release does not hold it yet: audit without `--online`. After it, the formula was written for another version than the release's. |
| `python3.14 -m venv` fails during `brew install` | Do not pass `--ignore-dependencies`, which leaves Python off the build's `PATH`. |

Never add an `__init__.py` under this folder: its name is that of the `packaging` library, which Python would then
import from here.

## See also

[Packaging for agent hosts](../contracts/packaging.md) ·
[ADR 0054: the clients ship from the GitHub release](../docs/adr/0054-clients-ship-from-the-github-release-never-an-index.md) ·
[The baton command](../packages/cli/README.md) · [Getting started](../docs/getting-started.md#install-the-baton-command-on-your-teams-machines)
