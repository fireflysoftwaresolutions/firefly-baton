"""The normalized remote URL that identifies a git source (R2.2, AC-4)."""

import pytest

from baton_protocol.paths import InvalidResourceError, normalize_remote


@pytest.mark.parametrize(
    "remote",
    [
        "git@github.com:Acme/payments.git",
        "https://github.com/acme/payments",
        "https://github.com/acme/payments.git",
        "https://ana@GitHub.com:443/Acme/Payments/",
        "ssh://git@github.com:22/acme/payments.git",
        "git://github.com/acme/payments",
        "github.com:acme/payments",
        "github.com/acme/payments",
        "GitHub.com/Acme/payments.git",
    ],
)
def test_remotes_that_name_one_repository_normalize_to_one_key(remote: str) -> None:
    assert normalize_remote(remote) == "github.com/acme/payments"


def test_nested_groups_are_kept() -> None:
    assert normalize_remote("git@gitlab.com:group/sub/Repo.git") == "gitlab.com/group/sub/repo"


@pytest.mark.parametrize(
    "remote",
    [
        "",
        "   ",
        "/home/ana/repo",
        "file:///srv/repo.git",
        "https://github.com",
        "git@host:",
        "C:/src/repo",
        "C:\\src\\repo",
        "repos/payments",
        "./payments",
        "../acme/payments",
        "github.com",
        "github.com/",
    ],
)
def test_values_that_name_no_hosted_repository_are_refused(remote: str) -> None:
    with pytest.raises(InvalidResourceError):
        normalize_remote(remote)


@pytest.mark.parametrize(
    "remote",
    [
        "git@github.com:Acme/payments.git",
        "https://ana@GitHub.com:443/Acme/Payments/",
        "ssh://git@gitlab.example.co.uk:2222/group/sub/repo.git",
        "gitlab.example.co.uk/group/sub/repo",
    ],
)
def test_a_normalized_remote_normalizes_to_itself(remote: str) -> None:
    """The CLI sends the remote normalized (hooks.md); the server normalizes what it receives again."""
    key = normalize_remote(remote)
    assert normalize_remote(key) == key
