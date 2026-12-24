"""The servers this device is signed in to, and which one a call goes to (TM-02, C-DX-03).

``state.json`` in the data directory lists each login origin with its organization and device (no secrets; the
tokens live in the credential store under their origin). A token is sent only to the origin it was issued for:
``BATON_URL`` selects among signed-in origins; an origin nobody signed in to is refused, and the hook then follows
the fail policy as if the server were unreachable (hooks.md, "Origin binding"). A repository that sets ``BATON_URL``
(for example in ``.claude/settings.json``) therefore cannot redirect a token. In CI and containers ``BATON_TOKEN``
with ``BATON_URL`` replaces the login.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast
from urllib.parse import urlsplit

from baton_cli.hook.files import FileLock, read_json, write_json

STATE = "state.json"
TOKEN_WITHOUT_URL_WARNING = "baton: BATON_TOKEN is set without BATON_URL; working uncoordinated."  # noqa: S105
_LOOPBACK_NAMES = frozenset({"localhost"})


@dataclass(frozen=True, slots=True)
class Login:
    origin: str
    organization_id: str
    organization_slug: str
    device_id: str
    organization_name: str = ""
    device_name: str = ""


@dataclass(frozen=True, slots=True)
class Selection:
    """Where calls go. ``refused`` means BATON_URL named a server this device has no login for."""

    origin: str | None
    warning: str | None = None
    environment_token: str | None = None
    refused: bool = False


def _refused(origin: str) -> Selection:
    return Selection(
        None, f"baton: {origin} is not a server you logged in to; run baton login --url {origin}", refused=True
    )


def normalize_origin(url: str) -> str:
    """``scheme://host[:port]`` in lower case, a name outside ASCII in its IDNA form; HTTPS, or plain HTTP on the
    loopback only (development)."""
    text = url.strip()
    if any(ord(character) <= 0x20 or ord(character) == 0x7F for character in text):
        raise ValueError("a server origin has no space or control character")  # urlsplit would drop a tab silently
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError as error:
        raise ValueError(f"not a server origin: {error}") from None
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if scheme not in ("https", "http") or not host:
        raise ValueError("a server origin is https://host[:port]")
    if not _is_host(host):
        raise ValueError("a server origin's host is a host name, an IPv4 address or a bracketed IPv6 address")
    # Any @ is a user: an empty one (https://:@host) parses as no user name and no password.
    if "@" in parts.netloc or parts.query or parts.fragment or parts.path not in ("", "/"):
        raise ValueError("a server origin has no user, path, query or fragment")
    if scheme == "http" and not _is_loopback(host):
        raise ValueError("a server origin uses https; plain http only on the loopback")
    # A name outside ASCII is kept in its IDNA form (xn--), the server it connects to: a fullwidth letter or a
    # zero-width space is mapped away, and a look-alike from another script shows as what it is.
    shown = f"[{host}]" if ":" in host else host if host.isascii() else host.encode("idna").decode("ascii")
    default_port = 443 if scheme == "https" else 80
    return f"{scheme}://{shown}" if port in (None, default_port) else f"{scheme}://{shown}:{port}"


def mcp_origin(url: str) -> str | None:
    """The origin of ``url`` when it is a baton server's ``/mcp``: ``<origin>/mcp`` with no user, query or fragment,
    the origin as :func:`normalize_origin` gives it; None for any other URL (packaging.md, D741)."""
    try:
        parts = urlsplit(url)
        if parts.path.rstrip("/") != "/mcp" or parts.query or parts.fragment:
            return None
        return normalize_origin(f"{parts.scheme}://{parts.netloc}")
    except ValueError:
        return None


_IDNA_DEVIATIONS = frozenset("\u00df\u03c2\u200c\u200d")
"""Sharp s, final sigma, zero-width non-joiner and joiner: Python's IDNA 2003 codec maps them away, while browsers
(UTS 46 nontransitional) keep them, so a host holding one would name two servers: refused."""


def _is_host(host: str) -> bool:
    """Whether ``host`` (lower case, an IPv6 literal without its brackets) names one server for every tool that reads
    it: an IPv6 address, or a name whose IDNA form is letters, digits and inner hyphens per label; a name whose last
    label is a number is a dotted IPv4 address, as browsers read it so. No backslash, percent sign or other character
    another URL parser would take for something else."""
    if ":" in host:
        import ipaddress  # only for an address, as for the loopback check: a host name never loads it

        try:
            ipaddress.IPv6Address(host)
        except ValueError:
            return False
        return "%" not in host  # a zone id names an interface of this computer only
    if any(character in _IDNA_DEVIATIONS for character in host):
        return False
    try:
        name = host if host.isascii() else host.encode("idna").decode("ascii")  # the codec only outside ASCII
    except UnicodeError:
        return False
    labels = name.split(".")
    if len(name) > 253 or not all(_is_label(label) for label in labels):
        return False
    if labels[-1].isdigit() or labels[-1].startswith("0x"):
        import ipaddress

        try:
            ipaddress.IPv4Address(name)
        except ValueError:
            return False
    return True


def _is_label(label: str) -> bool:
    return (
        0 < len(label) <= 63
        and label[0] != "-"
        and label[-1] != "-"
        and all(character.isascii() and (character.isalnum() or character == "-") for character in label)
    )


def _is_loopback(host: str) -> bool:
    if host in _LOOPBACK_NAMES:
        return True
    import ipaddress  # only for an origin that is not a loopback name

    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def load_logins(data_dir: Path) -> tuple[str | None, dict[str, Login]]:
    """The default origin and every login of this device."""
    state = read_json(data_dir / STATE) or {}
    logins: dict[str, Login] = {}
    raw = state.get("origins")
    if isinstance(raw, dict):
        for origin, entry in cast(dict[object, object], raw).items():
            if isinstance(origin, str) and isinstance(entry, dict):
                pairs = cast(dict[object, object], entry).items()
                fields = {str(key): value for key, value in pairs if isinstance(value, str)}
                logins[origin] = Login(
                    origin=origin,
                    organization_id=fields.get("organization_id", ""),
                    organization_slug=fields.get("organization_slug", ""),
                    device_id=fields.get("device_id", ""),
                    organization_name=fields.get("organization_name", ""),
                    device_name=fields.get("device_name", ""),
                )
    default = state.get("default")
    return (default if isinstance(default, str) and default in logins else None), logins


def remember_login(data_dir: Path, login: Login) -> None:
    """Record a login and make it the default origin."""
    with FileLock(data_dir / f".{STATE}.lock"):
        state = read_json(data_dir / STATE) or {}
        origins = state.get("origins")
        table: dict[str, object] = dict(cast(dict[str, object], origins)) if isinstance(origins, dict) else {}
        table[login.origin] = {
            "organization_id": login.organization_id,
            "organization_slug": login.organization_slug,
            "organization_name": login.organization_name,
            "device_id": login.device_id,
            "device_name": login.device_name,
            "signed_in_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        write_json(data_dir / STATE, {**state, "origins": table, "default": login.origin})


def forget_login(data_dir: Path, origin: str) -> str | None:
    """Remove a login; return the new default origin (another login, or None)."""
    with FileLock(data_dir / f".{STATE}.lock"):
        state = read_json(data_dir / STATE) or {}
        origins = state.get("origins")
        table: dict[str, object] = dict(cast(dict[str, object], origins)) if isinstance(origins, dict) else {}
        table.pop(origin, None)
        default = state.get("default")
        if default == origin or default not in table:
            default = next(iter(table), None)
        write_json(data_dir / STATE, {**state, "origins": table, "default": default})
        return default if isinstance(default, str) else None


def environment_token(environment: Mapping[str, str]) -> str | None:
    """``BATON_TOKEN`` without the white space around it; None when it is unset or blank, so that every reader takes
    a blank variable for an unset one, as the choice of the server does."""
    return environment.get("BATON_TOKEN", "").strip() or None


def select_origin(data_dir: Path, environment: Mapping[str, str]) -> Selection:
    """Where a call goes, and with which token source, following the module's rules."""
    url = environment.get("BATON_URL", "").strip()
    token = environment_token(environment)
    if token:
        if not url:
            return Selection(None, TOKEN_WITHOUT_URL_WARNING)
        try:
            return Selection(normalize_origin(url), environment_token=token)
        except ValueError:
            return Selection(None, TOKEN_WITHOUT_URL_WARNING)
    default, logins = load_logins(data_dir)
    if not url:
        return Selection(default)
    try:
        wanted = normalize_origin(url)
    except ValueError:
        return Selection(None, "baton: BATON_URL is not a server origin (https://host[:port])", refused=True)
    if wanted in logins:
        return Selection(wanted)
    return _refused(wanted)
