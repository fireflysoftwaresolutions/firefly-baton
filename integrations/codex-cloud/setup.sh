#!/usr/bin/env bash
# Codex cloud install script for baton: installs the baton CLI with the release's install.sh, checked by its SHA-256,
# and baton's git hooks (contracts/packaging.md, "Cloud environments").
#
# Use the copy in the release's baton-codex-cloud-<version>.zip: it carries the release's tag and the SHA-256 of that
# tag's install.sh. The copy in the repository carries no hash and stops, unless BATON_INSTALL_SHA256 is set.
# Paste it as the environment's install script. Safe to run again: the same release is installed once.
#
# Optional settings:
#   BATON_REF             the release tag whose CLI to install (default: the release this file was built for)
#   BATON_INSTALL_SHA256  the SHA-256 of that tag's install.sh, from the release's SHA256SUMS; needed for another tag
#   BATON_PYPI_MIRROR     an https:// index for third-party packages instead of pypi.org; every file is still checked
# The environment's network allowlist: github.com and release-assets.githubusercontent.com (the release's files, uv
# and Python), pypi.org and files.pythonhosted.org (third-party packages, each by hash; or the host of
# BATON_PYPI_MIRROR instead), and your baton's host.
set -euo pipefail

# The release this copy is for: tools/build_integrations.py stamps the tag, tools/release_bundle.py the hash in the zip.
stamped_ref="v26.12.0"
stamped_install_sha256=""

fail() {
  printf 'baton setup: %s\n' "$1" >&2
  exit 1
}

ref="${BATON_REF:-$stamped_ref}"
if ! [[ "$ref" =~ ^v[0-9]{2}\.(0?[1-9]|1[0-2])\.[0-9]+$ ]]; then
  fail "BATON_REF must be a release tag such as $stamped_ref, not '$ref': a branch or a commit has no checked install script"
fi
if [ "$ref" = "$stamped_ref" ]; then
  sha256="${BATON_INSTALL_SHA256:-$stamped_install_sha256}"
else
  sha256="${BATON_INSTALL_SHA256:-}"
  [ -n "$sha256" ] ||
    fail "BATON_REF $ref is not the release this script was built for ($stamped_ref): set BATON_INSTALL_SHA256 to the SHA-256 of install.sh in the SHA256SUMS of release $ref"
fi
[ -n "$sha256" ] ||
  fail "this copy of setup.sh carries no SHA-256 of install.sh: use the one in the release's baton-codex-cloud zip, or set BATON_INSTALL_SHA256 from the SHA256SUMS of release $ref"
[[ "$sha256" =~ ^[0-9a-f]{64}$ ]] || fail "BATON_INSTALL_SHA256 must be 64 hex digits, as SHA256SUMS lists them"

url="https://github.com/fireflysoftwaresolutions/firefly-baton/releases/download/$ref/install.sh"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
curl --proto '=https' --tlsv1.2 -fsSL --retry 3 --output "$tmp/install.sh" "$url" ||
  fail "could not download $url; allow github.com and release-assets.githubusercontent.com in the environment's network settings"
if command -v sha256sum >/dev/null 2>&1; then
  got="$(sha256sum "$tmp/install.sh" | cut -d ' ' -f 1)"
else
  got="$(shasum -a 256 "$tmp/install.sh" | cut -d ' ' -f 1)"
fi
[ "$got" = "$sha256" ] || fail "install.sh of $ref has SHA-256 $got, not $sha256; nothing was installed"
BATON_NO_MODIFY_PATH=1 sh "$tmp/install.sh" ||
  fail "installing baton $ref failed (exit $?): the lines above name the host to allow or the fix"

bin_dir="${BATON_BIN_DIR:-$HOME/.local/bin}"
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
printf 'baton setup: installed the baton CLI (%s) and its git hooks\n' "$ref"

# The task's cloud session: Codex runs no hooks of baton's, so the task's baton check and its git hooks act in the
# session started here with your connector token, on your cloud device. A start that fails leaves the task working
# uncoordinated, never without its environment.
if [ -z "${BATON_URL:-}" ] || [ -z "${BATON_TOKEN:-}" ]; then
  printf 'baton setup: BATON_URL or BATON_TOKEN is not set, so the task has no cloud session: set both in the environment'"'"'s variables\n' >&2
elif started="$(baton session start --host codex)"; then
  printf 'baton setup: %s, the task'"'"'s cloud session\n' "$started"
else
  printf 'baton setup: baton session start --host codex failed (exit %s), so the task works uncoordinated: the lines above name the cause; baton doctor says more\n' "$?" >&2
fi
