# Packaging the clients

This page is for whoever prepares a release or changes what the client packages hold. It covers how baton's
clients reach people, and how to check them before they go: PyPI for macOS, Windows, and Linux, and a Homebrew tap
for macOS ([ADR 0022](../docs/adr/0022-client-platforms.md), decision 10).

| Distribution | Where it goes | People install it with |
| --- | --- | --- |
| `firefly-baton-cli`, the `baton` command | PyPI, and the Homebrew tap `fireflysoftwaresolutions/homebrew-baton` | pipx or uv with the release's `firefly-baton-cli-requirements.txt`, or `brew install fireflysoftwaresolutions/baton/firefly-baton-cli` ([the CLI's install guide](../packages/cli/README.md#install)) |
| `firefly-baton-cli-requirements.txt` | The GitHub release, listed in its signed `SHA256SUMS` | `pipx install --pip-args="-c <file>" firefly-baton-cli` checks every file's hash; `uv tool install --constraints <file> firefly-baton-cli` takes the versions only |
| `firefly-baton-sdk`, `firefly-baton-protocol` | PyPI | `uv add firefly-baton-sdk` (the CLI installs both) |
| `firefly-baton-devkit-import` | PyPI | The CLI's `devkit` extra: `"firefly-baton-cli[devkit]"` |
| `firefly-baton-server` | Never PyPI: it ships as the container image | [Operations](../docs/operations.md) |

The release workflow, `.github/workflows/release.yml`, builds and publishes all of them from a `v*` tag. The
commands below are the ones it runs, so you can try a release on your own machine first.

## Check a release's files

Build the four distributions and check them, at the version of the tag you plan:

```bash
python3 tools/release_dists.py build dist
python3 tools/release_dists.py check dist v26.12.0
python3 tools/check_packaging.py dist v26.12.0
```

`release_dists.py check` confirms that `dist` holds exactly the eight files with their pins. `check_packaging.py`
reads inside each wheel and sdist, because a file on PyPI can never be replaced:

- the license file, and no tests or compiled caches in a wheel;
- no secrets: no `.env`, `.pypirc`, `*.pem` or SSH key file, and no private key or token of baton, GitHub, PyPI, AWS,
  Anthropic or OpenAI in any file;
- the tag's version in the metadata;
- what PyPI shows: a summary, the license expression, `Requires-Python >=3.11`, project URLs, the classifiers of
  macOS, Windows, Linux, and Python 3.11, and a Markdown README with no relative link.

A clean run ends with `check_packaging: the 8 files in …/dist are fit to publish as 26.12.0`. Each problem is one
line that names the file and the fix, and the run exits 1.

## Write the CLI's requirements file

Without a pinned file, an install from PyPI takes the newest release of every package the CLI's ranges allow on the
day it runs, such as `keyring>=25.7.0`. The release publishes the versions it tested instead, with their hashes:

```bash
python3 tools/export_requirements.py --dist dist --out requirements
```

It writes `requirements/firefly-baton-cli-requirements.txt`: every package the CLI and its `devkit` and `watch`
extras install on macOS, Windows, and Linux, at the version `uv.lock` pins and with the hash of each of its files,
and baton's four packages with the SHA-256 of their wheels in `dist`. The file has the same name in every release,
so `releases/latest/download/firefly-baton-cli-requirements.txt` is always the newest. Try both installs with it
before the release, in folders of their own so that your own `baton` stays as it is:

```bash
export PIPX_HOME=~/Development/.tmp/baton-try/pipx PIPX_BIN_DIR=~/Development/.tmp/baton-try/pipx/bin
export UV_TOOL_DIR=~/Development/.tmp/baton-try/uv UV_TOOL_BIN_DIR=~/Development/.tmp/baton-try/uv/bin
uvx --from "pipx==1.22.0" pipx install --pip-args="--find-links dist -c requirements/firefly-baton-cli-requirements.txt" "firefly-baton-cli[devkit,watch]"
uv tool install --find-links dist --constraints requirements/firefly-baton-cli-requirements.txt "firefly-baton-cli[devkit]"
```

pipx checks every file it installs against the file's hashes, and stops with `Hash mismatch` at one that differs;
`uv tool install` reads the versions of a constraints file but not its hashes. The release workflow's `python` job
runs both, and checks that a changed hash of the CLI's wheel stops the install; `github-release` attaches the file and
lists it in `SHA256SUMS`; `verify-pypi` installs the published CLI from PyPI with it.

## Write the Homebrew formula

`packaging/homebrew/formula.py` writes the formula to the file `--out` names, from the wheels in `dist` and the
versions `uv.lock` pins. Keep it outside the repository, which holds no copy:

```bash
uv run python packaging/homebrew/formula.py --dist dist --out ~/Development/.tmp/baton-formula/firefly-baton-cli.rb
```

Every package installs from its pure-Python wheel: Homebrew builds an sdist's build backend from source too, and
uv_build, which builds baton and one of its dependencies, then needs a Rust toolchain. Each baton wheel's URL is
the one PyPI stores it under, worked out from the file, so the formula can be written before the upload. The
markers of `uv.lock` are decided for macOS and Python 3.14: Windows-only and Linux-only packages stay out. Running it
again with the same files changes nothing and says `is current`.

The release workflow's `homebrew-formula` job writes the tap's copy the same way, from the wheels it published, then
audits, installs, and tests it. The `homebrew-tap` job, which builds nothing and so is the only one to hold the
tap's token, then pushes that copy to the tap.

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
| `export_requirements: … holds none for firefly-baton-sdk` or `… baton wheels of 26.12.0, 26.12.1` | `dist` is not one release's wheels: empty it and run `tools/release_dists.py build dist` again. |
| `export_requirements: uv export gave '…', which is not an exact version with its hashes` | A dependency of the CLI comes from git, a path or a URL, which cannot be pinned by hash. Depend on a release from PyPI and run `uv lock`. |
| `formula: … has no firefly_baton_sdk-26.12.0-py3-none-any.whl` | `dist` holds another release's files: empty it and run `tools/release_dists.py build dist` again. |
| `formula: cannot evaluate the marker "…"` | A dependency in `uv.lock` depends on the Mac's processor or macOS release, which one formula cannot decide for every Mac. Read that dependency in `uv.lock`, and change `ENVIRONMENT` in `formula.py` only when one value holds for every Mac. |
| `formula: … has no sdist and no py3-none-any wheel in uv.lock` | A dependency ships only platform wheels: the formula cannot install it without a build. Pin a version that has a pure wheel or an sdist, and run `uv lock`. |
| `Refusing to load formula … from untrusted tap` | Run `brew trust --tap <tap>` for the tap you made. |
| `brew audit --online` says a baton wheel is `not reachable (HTTP status code 404)` | Before the release, PyPI does not have it yet: audit without `--online`. After it, the formula was written from other files than PyPI got: write it from the release's `python-dist` artifact. |
| `python3.14 -m venv` fails during `brew install` | Do not pass `--ignore-dependencies`: Homebrew then leaves Python off the build's `PATH`. |

Never add an `__init__.py` under this folder: its name is that of the `packaging` library, which Python would then
import from here.

## See also

[Packaging for agent hosts](../contracts/packaging.md) · [ADR 0022: client platforms](../docs/adr/0022-client-platforms.md) ·
[The baton command](../packages/cli/README.md) · [Getting started](../docs/getting-started.md#install-the-baton-command-on-your-teams-machines)
