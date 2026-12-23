#!/usr/bin/env bash
# Codex cloud install script for baton: installs the baton CLI and its git hooks (contracts/packaging.md).
#
# Use it as the environment's install script, or run it from a checkout: bash integrations/codex-cloud/setup.sh
# Safe to run again: it reinstalls the same pinned CLI and rewrites only baton's own git hook entries.
#
# Optional settings:
#   BATON_REF      the firefly-baton release tag whose CLI to install from PyPI (default: the release this file was
#                  built for); a version on PyPI never changes once published, unlike a git tag, which can be moved.
#                  Every package the CLI installs is pinned to the release's firefly-baton-cli-requirements.txt, on
#                  github.com, so the environment needs pypi.org and github.com
#   BATON_CLI_SRC  install from this local packages/cli folder instead of PyPI (for a fork or a test), unpinned
set -euo pipefail

BATON_REF="${BATON_REF:-v26.12.0}"
UV_VERSION="0.13.7" # the uv the repository's own CI and pull request check run with

fail() {
  printf 'baton setup: %s\n' "$1" >&2
  exit 1
}

if ! command -v uv >/dev/null 2>&1; then
  command -v python3 >/dev/null 2>&1 || fail "neither uv nor python3 is installed; add Python 3.11 or later to the environment"
  python3 -m pip install --user --quiet "uv==${UV_VERSION}" ||
    fail "could not install uv ${UV_VERSION} with pip; allow pypi.org in the environment's network settings, or preinstall uv"
  export PATH="$HOME/.local/bin:$PATH"
fi

if [ -n "${BATON_CLI_SRC:-}" ]; then
  source="$BATON_CLI_SRC"
  pins=()
else
  source="firefly-baton-cli==${BATON_REF#v}"
  # The versions the release was tested with; uv takes the file's versions, not its hashes.
  pins=(--constraints "https://github.com/fireflysoftwaresolutions/firefly-baton/releases/download/${BATON_REF}/firefly-baton-cli-requirements.txt")
fi
uv tool install --force --quiet ${pins[@]+"${pins[@]}"} "$source" ||
  fail "could not install the baton CLI from $source; allow pypi.org and github.com, and check that BATON_REF names a release tag"

bin_dir="$(uv tool dir --bin)"
case ":$PATH:" in
  *":$bin_dir:"*) ;;
  *) export PATH="$bin_dir:$PATH" ;;
esac
# Later shells (the agent's commands, git's hooks) find baton too; the line is written once.
line="export PATH=\"$bin_dir:\$PATH\""
grep -qxF "$line" "$HOME/.bashrc" 2>/dev/null || printf '%s\n' "$line" >>"$HOME/.bashrc"

# Git 2.54 or later takes the hooks once in the global configuration; older git needs them in this checkout.
if baton hooks install --git 2>/dev/null; then
  :
elif git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  baton hooks install --git --repo || fail "baton hooks install --git --repo failed; run baton doctor to see why"
else
  fail "git older than 2.54 installs hooks per repository: run this script from the repository's checkout"
fi
printf 'baton setup: installed the baton CLI (%s) and its git hooks\n' "$BATON_REF"
