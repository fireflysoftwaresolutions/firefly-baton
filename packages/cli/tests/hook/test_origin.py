"""Tokens bound to their login origin: BATON_URL selects among signed-in origins only (TM-02, C-DX-03, AB-10)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from baton_cli.hook.origin import (
    STATE,
    Login,
    forget_login,
    load_logins,
    mcp_origin,
    normalize_origin,
    remember_login,
    select_origin,
)

ACME = "https://baton.acme.dev"
LONGEST_NAME = f"https://{'a' * 63}.{'b' * 63}.{'c' * 63}.{'d' * 61}"  # 253 characters, the most a name holds


@pytest.mark.parametrize(
    ("url", "origin"),
    [
        ("https://Baton.Acme.dev", "https://baton.acme.dev"),
        ("https://baton.acme.dev:443/", "https://baton.acme.dev"),
        ("https://baton.acme.dev:8443", "https://baton.acme.dev:8443"),
        ("http://localhost:8080", "http://localhost:8080"),
        ("http://127.0.0.1:8080/", "http://127.0.0.1:8080"),
        ("http://[::1]:8080", "http://[::1]:8080"),
        ("http://localhost:80", "http://localhost"),
        ("http://localhost:443", "http://localhost:443"),
    ],
)
def test_origins_are_normalized(url: str, origin: str) -> None:
    assert normalize_origin(url) == origin


@pytest.mark.parametrize(
    "url",
    [
        "http://baton.acme.dev",  # plain HTTP off the loopback
        "https://user:secret@baton.acme.dev",
        "https://:@baton.acme.dev",  # an empty user and password read as no user
        "https://@baton.acme.dev",
        "https://baton.acme.dev/v1",
        "ftp://baton.acme.dev",
        "baton.acme.dev",
        "https://baton.acme.dev?x=1",
        "https://baton.acme.dev#x",
        "http://10.0.0.7:8080",  # a private address is not the loopback
    ],
)
def test_anything_but_an_https_or_loopback_origin_is_refused(url: str) -> None:
    with pytest.raises(ValueError, match="origin"):
        normalize_origin(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://baton.acme.dev\\evil.example",  # a browser reads the backslash as the start of the path
        "https://baton.acme.dev%40evil.example",
        "https://baton%2eacme.dev",
        "https://baton acme.dev",
        "https://baton.acme.dev\tx",
        "https://baton_acme.dev",
        "https://-baton.acme.dev",
        "https://baton..acme.dev",
        "https://0x7f.1",  # a browser reads it as 127.0.0.1
        "https://baton.0x7f",  # a browser parses a host ending in a hexadecimal label as IPv4, and fails here
        "https://[fe80::1%25en0]",
        # IDNA 2003 maps these four where a browser keeps them, so baton and a browser would reach two domains.
        "https://stra\u00dfe.de",
        "https://\u03bb\u03cc\u03b3\u03bf\u03c2.gr",
        "https://ab\u200ccd.example",
        "https://ab\u200dcd.example",
        f"https://{'a' * 64}.example",  # a label is at most 63 characters
        f"https://{'a' * 63}.{'b' * 63}.{'c' * 63}.{'d' * 62}",  # a name is at most 253 characters
    ],
)
def test_a_host_that_is_no_host_name_or_ip_address_is_refused(url: str) -> None:
    """Only an IDNA host name, an IPv4 address or a bracketed IPv6 address names a server: any other host could be
    read as another server by another tool, under which baton login would store a credential."""
    with pytest.raises(ValueError, match="origin"):
        normalize_origin(url)


@pytest.mark.parametrize(
    ("url", "origin"),
    [
        ("https://Bücher.Example", "https://xn--bcher-kva.example"),
        ("https://xn--bcher-kva.example:8443", "https://xn--bcher-kva.example:8443"),
        # A look-alike is kept in its IDNA form, so what baton stores and shows is the server it connects to.
        ("https://\uff25XAMPLE.com", "https://example.com"),
        ("https://exa\u200bmple.com", "https://example.com"),
        ("https://\u0435xample.com", "https://xn--xample-2of.com"),
        ("https://10.0.0.7", "https://10.0.0.7"),
        ("https://baton-1.acme.dev", "https://baton-1.acme.dev"),
        (LONGEST_NAME, LONGEST_NAME),
    ],
)
def test_host_names_in_any_script_and_ip_addresses_are_origins(url: str, origin: str) -> None:
    assert normalize_origin(url) == origin


@pytest.mark.parametrize("url", ["https://:@baton.acme.dev/mcp", "https://@baton.acme.dev/mcp"])
def test_an_mcp_url_with_any_user_info_names_no_server(url: str) -> None:
    """Any @ in the authority is a user, empty or not: the helper prints no token for it (D744)."""
    assert mcp_origin(url) is None
    assert mcp_origin("https://baton.acme.dev/mcp") == ACME
    assert mcp_origin("https://baton.acme.dev/mcp/") == ACME


def _signed_in(tmp_path: Path, *origins: str) -> Path:
    for origin in origins:
        remember_login(
            tmp_path, Login(origin=origin, organization_id="org_1", organization_slug="acme", device_id="dev_1")
        )
    return tmp_path


def test_the_last_login_is_the_default_origin(tmp_path: Path) -> None:
    _signed_in(tmp_path, "https://other.example", ACME)

    default, logins = load_logins(tmp_path)

    assert default == ACME
    assert set(logins) == {"https://other.example", ACME}


def test_without_baton_url_the_default_origin_is_used(tmp_path: Path) -> None:
    selection = select_origin(_signed_in(tmp_path, ACME), {})

    assert (selection.origin, selection.warning, selection.environment_token) == (ACME, None, None)


def test_baton_url_selects_another_signed_in_origin(tmp_path: Path) -> None:
    selection = select_origin(
        _signed_in(tmp_path, "https://other.example", ACME), {"BATON_URL": "https://other.example/"}
    )

    assert selection.origin == "https://other.example"
    assert selection.warning is None


def test_a_repository_cannot_redirect_tokens_to_an_origin_nobody_signed_in_to(tmp_path: Path) -> None:
    selection = select_origin(_signed_in(tmp_path, ACME), {"BATON_URL": "https://attacker.test/"})

    assert selection.origin is None
    assert selection.refused
    assert selection.warning == (
        "baton: https://attacker.test is not a server you logged in to; run baton login --url https://attacker.test"
    )


def test_a_malformed_baton_url_is_refused_too(tmp_path: Path) -> None:
    selection = select_origin(_signed_in(tmp_path, ACME), {"BATON_URL": "http://attacker.test"})

    assert selection.origin is None
    assert selection.refused


def test_an_environment_token_needs_and_uses_baton_url(tmp_path: Path) -> None:
    with_url = select_origin(tmp_path, {"BATON_TOKEN": "btn_svc_x", "BATON_URL": "https://ci.acme.dev"})
    without = select_origin(tmp_path, {"BATON_TOKEN": "btn_svc_x"})

    assert (with_url.origin, with_url.environment_token) == ("https://ci.acme.dev", "btn_svc_x")
    assert without.origin is None
    assert without.warning is not None


def test_nobody_signed_in_gives_no_origin(tmp_path: Path) -> None:
    assert select_origin(tmp_path, {}).origin is None


def test_a_default_that_names_no_login_is_no_default_and_forgetting_a_login_picks_one(tmp_path: Path) -> None:
    _signed_in(tmp_path, "https://other.example", ACME)
    state = json.loads((tmp_path / STATE).read_text())
    (tmp_path / STATE).write_text(json.dumps({**state, "default": "https://gone.example"}))

    assert load_logins(tmp_path)[0] is None
    assert select_origin(tmp_path, {}).origin is None
    assert forget_login(tmp_path, "https://other.example") == ACME
    assert load_logins(tmp_path)[0] == ACME


def test_a_blank_environment_token_is_no_token_and_a_padded_one_is_trimmed(tmp_path: Path) -> None:
    blank = select_origin(_signed_in(tmp_path, ACME), {"BATON_TOKEN": "  \t"})
    padded = select_origin(tmp_path, {"BATON_TOKEN": " btn_svc_x\n", "BATON_URL": "https://ci.acme.dev"})

    assert (blank.origin, blank.environment_token, blank.warning) == (ACME, None, None)
    assert (padded.origin, padded.environment_token) == ("https://ci.acme.dev", "btn_svc_x")
