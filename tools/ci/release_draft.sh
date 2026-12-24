#!/usr/bin/env bash
# The GitHub release of a tag, as the release workflow fills it: a draft, never a published release, that ends up
# holding exactly the files the run built.
#
# The release workflow's release-state and github-release jobs call this file instead of holding its body, so that its
# refusals have tests: tools/tests/test_release_draft.py runs it against a stand-in gh.
#
# Usage:
#   tools/ci/release_draft.sh check REPOSITORY TAG
#     Read-only, before the image is pushed: stops when the tag's release is already published, so that a re-run of
#     a published release pushes, signs and attests nothing. A token that cannot see drafts reads a draft as no
#     release, which passes too.
#   tools/ci/release_draft.sh fill REPOSITORY TAG ASSETS NOTES
#     Creates the tag's release as a draft with the notes file NOTES when the tag has none. Stops before any upload
#     when the release is already published (a published release takes no file) or when the draft holds a file that
#     ASSETS lacks. Then uploads every file of ASSETS, replacing those of an earlier attempt, and checks that the
#     draft holds exactly the files of ASSETS.
#
# An error of `gh release view` other than "release not found", such as a 502 of the API, stops it: read as "no
# release", it would create a second draft of the tag. gh takes its token from GH_TOKEN.
#
# Exit codes: 0 done; 1 refused, the reason printed as a GitHub error annotation; 2 a wrong argument.
set -euo pipefail

usage() {
    printf 'usage: release_draft.sh check REPOSITORY TAG | fill REPOSITORY TAG ASSETS NOTES\n%s\n' "$1" >&2
    exit 2
}

refuse() {
    printf '::error::%s\n' "$1"
    exit 1
}

# Sets STATE to the state of TAG's release: draft, published, or none when the tag has no release.
read_state() { # <repository> <tag>
    local answer message
    if answer="$(gh release view "$2" --repo "$1" --json isDraft --jq .isDraft 2> "$work/view-error")"; then
        case "$answer" in
            true) STATE=draft ;;
            false) STATE=published ;;
            *) refuse "gh release view $2 answered isDraft '${answer}', neither true nor false" ;;
        esac
        return 0
    fi
    message="$(cat "$work/view-error")"
    if [ "$message" = "release not found" ]; then
        STATE=none
        return 0
    fi
    refuse "gh release view $2 failed, so the state of its release is unknown: ${message}"
}

check() { # <repository> <tag>
    read_state "$1" "$2"
    if [ "$STATE" = published ]; then
        refuse "$2 is already published: a re-run of its release pushes, signs and attests nothing; release a new patch version"
    fi
    echo "$2 has no published release (${STATE}): the image may be pushed"
}

fill() { # <repository> <tag> <assets> <notes>
    local repository="$1" tag="$2" assets="$3" notes="$4" name
    [ -d "$assets" ] || usage "ASSETS '${assets}' is not a folder"
    [ -f "$notes" ] || usage "NOTES '${notes}' is not a file"
    find "$assets" -maxdepth 1 -type f ! -name '.*' -exec basename {} \; | LC_ALL=C sort > "$work/built.txt"
    [ -s "$work/built.txt" ] || refuse "${assets} holds no file to upload"

    read_state "$repository" "$tag"
    case "$STATE" in
        none) gh release create "$tag" --repo "$repository" --verify-tag --draft --title "$tag" --notes-file "$notes" ;;
        published) refuse "${tag} is already published, and a published release takes no file: release a new patch version" ;;
    esac

    gh release view "$tag" --repo "$repository" --json assets --jq '.assets[].name' > "$work/present.txt"
    while IFS= read -r name; do
        if [ -n "$name" ] && [ ! -f "${assets}/${name}" ]; then
            refuse "the draft of ${tag} holds ${name}, which this run did not build: delete it from the draft"
        fi
    done < "$work/present.txt"

    gh release upload "$tag" --repo "$repository" --clobber "$assets"/*
    gh release view "$tag" --repo "$repository" --json assets --jq '.assets[].name' | LC_ALL=C sort > "$work/uploaded.txt"
    if ! diff "$work/built.txt" "$work/uploaded.txt"; then
        refuse "the draft of ${tag} does not hold exactly the files this run built (the diff above: < only built, > only in the draft)"
    fi
    echo "the draft of ${tag} holds exactly the $(wc -l < "$work/built.txt" | tr -d ' ') files this run built"
}

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

case "${1:-}" in
    check)
        [ "$#" -eq 3 ] || usage "check takes REPOSITORY TAG"
        check "$2" "$3"
        ;;
    fill)
        [ "$#" -eq 5 ] || usage "fill takes REPOSITORY TAG ASSETS NOTES"
        fill "$2" "$3" "$4" "$5"
        ;;
    *) usage "the first argument is check or fill" ;;
esac
