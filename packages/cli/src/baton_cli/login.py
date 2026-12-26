"""``baton login`` and ``baton logout``: the device authorization grant (RFC 8628, UC-1) and its undoing.

Login shows a short code and the approval page; the member approves it in the console with a fresh sign-in. The
device token is stored under the login origin (C-DX-03) in the credential store, never in a file; ``--admin`` gets
a one-hour admin token after a fresh approval instead (C-BE-08). The CLI never shows a link that carries the code
(C-BE-05). Only the SHA-256 of the installation id is sent (C-DX-02).
"""

from __future__ import annotations

import hashlib
import platform
import sys
import time
from typing import Any, cast

from baton_cli.context import INVALID, CommandError, Context
from baton_cli.credentials import CredentialStore, CredentialStoreError, forget_installation_id, installation_id
from baton_cli.hook.files import read_json
from baton_cli.hook.origin import Login, forget_login, load_logins, mcp_origin, normalize_origin, remember_login
from baton_cli.hook.secrets import Item, admin_item, device_item, session_item
from baton_sdk import BatonClient, BatonError
from baton_sdk.models import DeviceCodeRequest


def login(context: Context, *, url: str | None, name: str | None, organization: str | None, admin: bool) -> int:
    origin = _origin(context, url)
    store = CredentialStore(context.environment)
    install = installation_id(context.environment)
    request: dict[str, Any] = {
        "client_id": "baton-cli",
        "device_name": (name or platform.node() or "device")[:80],
        "platform": _platform(),
        "os_version": _os_version()[:60] or "unknown",
        "install_id_hash": hashlib.sha256(install.encode()).hexdigest(),
    }
    if organization:
        request["organization"] = organization
    if admin:
        request["purpose"] = "admin"
    sleep = context.sleep or time.sleep
    with BatonClient(origin, None, sleep=sleep) as client:
        code = client.request_device_code(cast(DeviceCodeRequest, request))
        minutes = max(1, code["expires_in"] // 60)
        context.warn(
            f"To sign in, open {code['verification_uri']} and enter the code {code['user_code']}.\n"
            "Check that the page shows this device's request before you approve it. "
            f"The code expires in {minutes} minutes."
        )
        interval = max(1, code["interval"])
        deadline = time.monotonic() + code["expires_in"]
        while True:
            sleep(interval)
            answer = cast(dict[str, Any], client.poll_device_token(code["device_code"]))
            if "access_token" in answer:
                break
            error = answer.get("error")
            if error == "authorization_pending" and time.monotonic() < deadline:
                continue
            if error == "slow_down":
                interval += 5
                continue
            if error == "access_denied":
                raise CommandError("the sign-in was denied on the approval page")
            if error in ("expired_token", "authorization_pending"):
                raise CommandError("the code expired before it was approved: run baton login again for a new code")
            raise CommandError(f"the sign-in failed ({error}): run baton login again")
    token = cast(str, answer["access_token"])
    expires_in = cast(int, answer.get("expires_in") or 0)
    device = cast(dict[str, Any], answer.get("device") or {})
    org = cast(dict[str, Any], answer.get("organization") or {})
    try:
        store.set(admin_item(origin) if admin else device_item(origin), token, expires_in=expires_in or None)
    except CredentialStoreError as error:
        raise CommandError(f"signed in, but the token could not be stored: {error}") from error
    if not admin:
        remember_login(
            context.data,
            Login(
                origin=origin,
                organization_id=str(org.get("id", "")),
                organization_slug=str(org.get("slug", "")),
                device_id=str(device.get("id", "")),
                organization_name=str(org.get("name", "")),
                device_name=str(device.get("name", "")),
            ),
        )
        from baton_cli.hook import rotation

        rotation.record(context.data, origin, now=time.time())  # a new token: its first rotation is a day away
        _codex_elsewhere(context, origin)
    kind = "admin token for one hour" if admin else f"device {device.get('name', '')}"
    context.emit(
        {
            "origin": origin,
            "organization": org,
            "device": device,
            "token_kind": "admin" if admin else "device",
            "expires_in": expires_in,
        },
        f"Signed in to {org.get('name') or org.get('slug') or origin} at {origin} ({kind}).",
    )
    return 0


def _codex_elsewhere(context: Context, origin: str) -> None:
    """Say so when Codex's ``[mcp_servers.baton]`` table stays at another server than this login: its helper names
    that server, so it keeps serving it (D312, D741)."""
    url = _codex_url(context)
    if url is not None and mcp_origin(url) != origin:
        context.warn(
            f"Codex's baton MCP server stays at {url}; run baton hooks install --codex to point it to {origin}."
        )


def _codex_signed_out(context: Context, origin: str) -> None:
    """Say so when Codex's table names the server signed out of: its helper prints {} from now on (D741)."""
    url = _codex_url(context)
    if url is not None and mcp_origin(url) == origin:
        context.warn(
            f"Codex's baton MCP server points to {url}, which you signed out of: its helper prints {{}} until you run "
            f"baton login --url {origin}, or baton hooks install --codex to point it to another server."
        )


def _codex_url(context: Context) -> str | None:
    """The ``url`` of Codex's ``[mcp_servers.baton]`` table, or None."""
    from baton_cli import codex
    from baton_cli.install import codex_home

    try:
        table = codex.read_table(codex.config_path(codex_home(context)))
    except CommandError:
        return None  # an unreadable config.toml: baton doctor reports it
    url = table.get("url") if table else None
    return url if isinstance(url, str) else None


def logout(context: Context, *, url: str | None) -> int:
    """Revoke this device's token on the server when reachable, then remove every local credential of the origin:
    the device and admin tokens and the tokens of the hooks' sessions, the direct session and the MCP hosts' own
    sessions. It ends no session on the server: a session token a host already holds works until it expires."""
    origin = _origin(context, url)
    store = CredentialStore(context.environment)
    token = store.get(device_item(origin))
    revoked = False
    if token:
        try:
            with BatonClient(origin, token, sleep=context.sleep or time.sleep) as client:
                me = client.get_me()
                token_id = me["principal"].get("token")
                if token_id:
                    client.revoke_token(token_id, {"reason": "signed out with baton logout"})
                    revoked = True
        except BatonError as error:
            context.warn(
                f"baton: the server did not confirm the revocation ({error}); revoke the device in the console"
            )
    for item in [device_item(origin), admin_item(origin), *_session_items(context, origin)]:
        store.delete(item)
    context.forget_direct_session(origin)
    context.forget_host_sessions(origin)
    remaining = forget_login(context.data, origin)
    _codex_signed_out(context, origin)
    _, logins = load_logins(context.data)
    if not logins:
        forget_installation_id(context.environment)
    context.emit(
        {"origin": origin, "revoked": revoked, "default_origin": remaining},
        f"Signed out of {origin}." + ("" if revoked else " The token was removed here; revoke it in the console."),
    )
    return 0


def _origin(context: Context, url: str | None) -> str:
    chosen = url or context.environment.get("BATON_URL")
    if not chosen:
        default, _ = load_logins(context.data)
        if default is None:
            raise CommandError("name the server: baton login --url https://<your baton server>", INVALID)
        return default
    try:
        return normalize_origin(chosen)
    except ValueError as error:
        raise CommandError(f"{chosen}: {error}", INVALID) from error


def _session_items(context: Context, origin: str) -> list[Item]:
    items: list[Item] = []
    for path in sorted((context.data / "sessions").glob("*.json")):
        cached = read_json(path) or {}
        session = cached.get("session")
        if cached.get("origin") == origin and isinstance(session, str):
            items.append(session_item(origin, session))
    direct = (read_json(context.data / "direct-session.json") or {}).get(origin)
    if isinstance(direct, str):
        items.append(session_item(origin, direct))
    # The MCP hosts' own sessions (mcp-sessions.json, D728): their tokens would keep a host acting after the logout.
    items += [session_item(origin, session) for session in context.host_sessions(origin)]
    return items


def _platform() -> str:
    if sys.platform == "darwin":
        return "macos"
    if sys.platform == "win32":
        return "windows"
    return "linux"


def _os_version() -> str:
    if sys.platform == "darwin":
        return platform.mac_ver()[0]
    if sys.platform == "win32":
        return platform.version()
    return platform.release()
