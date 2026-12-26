"""tools/ci/release_draft.sh: the release workflow fills only a draft of the tag's release, with exactly the files it
built, and never reads an error of GitHub's API as "the tag has no release".

Each test runs the script with bash against a stand-in ``gh`` first on the PATH. The stand-in keeps the release in a
folder: ``state`` (``none``, ``draft``, ``published``, or ``error`` for an API that answers 502), ``assets`` (the names
of the files the release holds, one per line) and ``calls`` (every command line it was given), so a test sees what the
script asked GitHub to do as well as what it printed.
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "tools" / "ci" / "release_draft.sh"
REPOSITORY = "fireflysoftwaresolutions/firefly-baton"
TAG = "v26.12.0"
BUILT = (
    "SHA256SUMS",
    "firefly-baton-cli-requirements.txt",
    "firefly_baton_cli-26.12.0-py3-none-any.whl",
    "install.ps1",
    "install.sh",
)

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the release workflow runs the script with bash on Linux")

# The stand-in gh: `release view` answers from the state, `release create` makes an empty draft, `release upload` adds
# each file's name to the release, except the one named in `drop` (an upload GitHub lost).
_GH = r"""#!/usr/bin/env bash
set -eu
printf '%s\n' "$*" >> "$FAKE_GH/calls"
state="$(cat "$FAKE_GH/state")"
case "$1 $2" in
    "release view")
        case "$state" in
            none) echo "release not found" >&2; exit 1 ;;
            error) echo "HTTP 502: Bad Gateway (https://api.github.com/repos/o/r/releases/tags/v26.12.0)" >&2; exit 1 ;;
        esac
        case "$*" in
            *"--json isDraft"*) if [ "$state" = draft ]; then echo true; else echo false; fi ;;
            *"--json assets"*) cat "$FAKE_GH/assets" ;;
            *) echo "the stand-in gh does not know: $*" >&2; exit 64 ;;
        esac
        ;;
    "release create")
        [ "$state" = none ] || { echo "a release exists" >&2; exit 1; }
        echo draft > "$FAKE_GH/state"
        : > "$FAKE_GH/assets"
        ;;
    "release upload")
        [ "$state" = draft ] || { echo "HTTP 422: Cannot upload assets to an immutable release." >&2; exit 1; }
        shift 3
        while [ "$#" -gt 0 ]; do
            case "$1" in
                --repo) shift 2; continue ;;
                --clobber) shift; continue ;;
            esac
            name="$(basename "$1")"
            shift
            if [ "$name" = "$(cat "$FAKE_GH/drop" 2>/dev/null)" ]; then continue; fi
            grep -qxF "$name" "$FAKE_GH/assets" || printf '%s\n' "$name" >> "$FAKE_GH/assets"
        done
        ;;
    *) echo "the stand-in gh does not know: $*" >&2; exit 64 ;;
esac
"""


@dataclass(frozen=True)
class Release:
    """The stand-in gh's folder, and the folders of the run's files and notes."""

    gh: Path
    assets: Path
    notes: Path

    def calls(self) -> list[str]:
        path = self.gh / "calls"
        return path.read_text(encoding="utf-8").splitlines() if path.exists() else []

    def held(self) -> list[str]:
        return sorted((self.gh / "assets").read_text(encoding="utf-8").split())


@pytest.fixture
def release(tmp_path: Path) -> Release:
    gh = tmp_path / "gh"
    (gh / "bin").mkdir(parents=True)
    stand_in = gh / "bin" / "gh"
    stand_in.write_text(_GH, encoding="utf-8")
    stand_in.chmod(0o755)
    assets = tmp_path / "assets"
    assets.mkdir()
    for name in BUILT:
        (assets / name).write_text(f"the file {name}\n", encoding="utf-8")
    notes = tmp_path / "release-notes.md"
    notes.write_text("## [26.12.0] - 2026-12-24\n", encoding="utf-8")
    return Release(gh, assets, notes)


def _given(release: Release, state: str, held: tuple[str, ...] = (), drop: str = "") -> None:
    (release.gh / "state").write_text(f"{state}\n", encoding="utf-8")
    (release.gh / "assets").write_text("".join(f"{name}\n" for name in held), encoding="utf-8")
    if drop:
        (release.gh / "drop").write_text(f"{drop}\n", encoding="utf-8")


def _run(release: Release, *arguments: str) -> subprocess.CompletedProcess[str]:
    path = f"{release.gh / 'bin'}{os.pathsep}{os.environ['PATH']}"
    environment = dict(os.environ, FAKE_GH=str(release.gh), PATH=path)
    return subprocess.run(
        ["bash", str(SCRIPT), *arguments], env=environment, capture_output=True, text=True, timeout=60, check=False
    )


def _fill(release: Release) -> subprocess.CompletedProcess[str]:
    return _run(release, "fill", REPOSITORY, TAG, str(release.assets), str(release.notes))


def _uploads(release: Release) -> list[str]:
    return [call for call in release.calls() if call.startswith("release upload")]


def test_a_tag_without_a_release_gets_a_draft_that_holds_exactly_the_files_built(release: Release) -> None:
    _given(release, "none")

    result = _fill(release)

    assert result.returncode == 0, result.stdout + result.stderr
    create = f"release create {TAG} --repo {REPOSITORY} --verify-tag --draft --title {TAG} --notes-file {release.notes}"
    assert create in release.calls()
    assert (release.gh / "state").read_text(encoding="utf-8").strip() == "draft"
    assert release.held() == sorted(BUILT)


def test_the_draft_dev_release_created_is_filled_and_not_created_again(release: Release) -> None:
    # a re-run after an upload that stopped half way: the draft already holds some of this run's files
    _given(release, "draft", held=("install.sh", "SHA256SUMS"))

    result = _fill(release)

    assert result.returncode == 0, result.stdout + result.stderr
    assert not [call for call in release.calls() if call.startswith("release create")]
    assert release.held() == sorted(BUILT)


def test_a_published_release_stops_it_before_any_upload(release: Release) -> None:
    _given(release, "published", held=BUILT)

    result = _fill(release)

    assert result.returncode == 1, result.stdout + result.stderr
    assert f"::error::{TAG} is already published, and a published release takes no file" in result.stdout
    assert _uploads(release) == []
    assert not [call for call in release.calls() if call.startswith("release create")]


def test_a_draft_holding_a_file_this_run_did_not_build_stops_it_before_any_upload(release: Release) -> None:
    _given(release, "draft", held=("install.sh", "baton-for-windows.exe"))

    result = _fill(release)

    assert result.returncode == 1, result.stdout + result.stderr
    foreign = "baton-for-windows.exe, which this run did not build: delete it from the draft"
    assert f"::error::the draft of {TAG} holds {foreign}" in result.stdout
    assert _uploads(release) == []


def test_a_draft_that_after_the_upload_holds_another_set_of_files_stops_it(release: Release) -> None:
    _given(release, "draft", drop="install.ps1")

    result = _fill(release)

    assert result.returncode == 1, result.stdout + result.stderr
    assert len(_uploads(release)) == 1
    assert "< install.ps1" in result.stdout  # the diff names the file the draft lacks
    assert f"::error::the draft of {TAG} does not hold exactly the files this run built" in result.stdout


def test_an_error_of_the_api_is_never_read_as_no_release(release: Release) -> None:
    _given(release, "error")

    result = _fill(release)

    assert result.returncode == 1, result.stdout + result.stderr
    assert f"::error::gh release view {TAG} failed, so the state of its release is unknown: HTTP 502" in result.stdout
    assert [call.split(" ", 2)[:2] for call in release.calls()] == [["release", "view"]]


@pytest.mark.parametrize("arguments", [(), ("fill", REPOSITORY, TAG), ("publish", REPOSITORY, TAG)])
def test_a_wrong_call_stops_with_exit_2_and_asks_github_nothing(release: Release, arguments: tuple[str, ...]) -> None:
    _given(release, "draft")

    result = _run(release, *arguments)

    assert result.returncode == 2, result.stdout + result.stderr
    assert "usage: release_draft.sh" in result.stderr
    assert release.calls() == []


# --- the read-only check before the image is pushed ------------------------------------------------------------------


def _check(release: Release) -> subprocess.CompletedProcess[str]:
    return _run(release, "check", REPOSITORY, TAG)


def test_check_stops_a_rerun_of_a_published_release(release: Release) -> None:
    _given(release, "published", held=BUILT)

    result = _check(release)

    assert result.returncode == 1, result.stdout + result.stderr
    assert f"::error::{TAG} is already published: a re-run of its release pushes, signs and attests nothing" in (
        result.stdout
    )
    assert [call.split(" ", 2)[:2] for call in release.calls()] == [["release", "view"]]


@pytest.mark.parametrize("state", ["none", "draft"])
def test_check_passes_a_tag_without_a_published_release_and_changes_nothing(release: Release, state: str) -> None:
    _given(release, state)

    result = _check(release)

    assert result.returncode == 0, result.stdout + result.stderr
    assert f"{TAG} has no published release" in result.stdout
    assert [call.split(" ", 2)[:2] for call in release.calls()] == [["release", "view"]]
    assert (release.gh / "state").read_text(encoding="utf-8").strip() == state


def test_check_stops_on_an_error_of_the_api(release: Release) -> None:
    _given(release, "error")

    result = _check(release)

    assert result.returncode == 1, result.stdout + result.stderr
    assert f"::error::gh release view {TAG} failed, so the state of its release is unknown: HTTP 502" in result.stdout


def test_the_image_is_pushed_only_after_a_read_only_job_found_no_published_release() -> None:
    workflow = cast("dict[str, Any]", yaml.safe_load((ROOT / ".github" / "workflows" / "release.yml").read_text()))
    jobs = cast("dict[str, dict[str, Any]]", workflow["jobs"])
    state = jobs["release-state"]

    assert state["permissions"] == {"contents": "read"}
    assert [step["run"] for step in state["steps"] if "run" in step] == [
        'bash source/tools/ci/release_draft.sh check "${GITHUB_REPOSITORY}" "${TAG}"'
    ]
    assert "release-state" in jobs["ghcr"]["needs"]
