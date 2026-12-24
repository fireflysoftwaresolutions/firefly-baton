"""A person in the console: signed in through baton's backend for frontend, with Keycloak's real login form.

The sign-in follows ADR 0009: ``/auth/login`` redirects to Keycloak, the login form posts the person's password,
Keycloak redirects to ``/auth/callback``, and the server sets the console session cookie and the CSRF cookie. In the
test profile over plain http the cookies are ``baton_session`` and ``baton_csrf`` (the production names carry the
``__Host-`` prefix; Backend engineer). Mutating calls echo the CSRF value in ``X-Baton-CSRF``.

The device approval of ``baton login`` (RFC 8628, ADR 0009 decision 2) is a console action, so it lives here too.
"""

from __future__ import annotations

import hashlib
import itertools
import secrets
import time
from dataclasses import dataclass, field
from typing import Literal, Self
from urllib.parse import urljoin

import httpx

from e2e.harness.api import Api
from e2e.harness.errors import FeatureMissingError
from e2e.harness.keycloak import Person, browser, follow_until, submit_login_form

CSRF_COOKIES = ("baton_csrf", "__Host-baton_csrf")
SESSION_COOKIES = ("baton_session", "__Host-baton_session")
Platform = Literal["macos", "windows", "linux"]
# Seats ask for their device codes from 127.0.0.2 to 127.0.0.254 in turn (X-Forwarded-For, which the server trusts
# from loopback), as people on their own machines would: the limit of device codes per address (C-BE-20) holds for
# each seat, and every address stays in the CLI's /24, so no first use from a new network is reported (C-BE-06).
SEAT_ADDRESSES = 253
_seats = itertools.count()


def seat_address() -> str:
    """The client address of the next seat that enrolls a device, or of the next browser."""
    return f"127.0.0.{2 + next(_seats) % SEAT_ADDRESSES}"


def own_browser() -> httpx.Client:
    """A browser at a loopback address of its own (``X-Forwarded-For``): the server limits sign-in starts per client
    address (D478), so each person's browser comes from their own address, as on their own machines."""
    return browser(headers={"X-Forwarded-For": seat_address()})


@dataclass
class Console:
    server_url: str
    person: Person
    client: httpx.Client = field(default_factory=own_browser)
    csrf: str | None = None
    # time.time() when the sign-in ended: the wall clock, as the server times its window, which runs on while a
    # Mac sleeps (time.monotonic() stops then)
    signed_in_at: float | None = None

    def signed_in_within(self, seconds: float) -> bool:
        """Whether this console signed in less than ``seconds`` ago."""
        return self.signed_in_at is not None and time.time() - self.signed_in_at < seconds

    def sign_in(self) -> Self:
        start = self.client.get(f"{self.server_url}/auth/login")
        if start.status_code in {404, 405, 501}:
            raise FeatureMissingError("consoleLogin (GET /auth/login) is not served yet")
        if start.status_code != 302:
            raise AssertionError(f"/auth/login answered {start.status_code}, not a redirect to the provider")
        page = self.client.get(urljoin(str(start.url), start.headers["location"]))
        callback_prefix = f"{self.server_url}/auth/callback"
        arrival = follow_until(self.client, submit_login_form(self.client, page, self.person), stop_at=callback_prefix)
        landing = self.client.get(urljoin(str(arrival.url), arrival.headers["location"]))
        if landing.status_code not in {302, 303}:
            raise AssertionError(f"/auth/callback answered {landing.status_code}: {landing.text[:300]}")
        names = {cookie.name: cookie.value for cookie in self.client.cookies.jar}
        if not any(name in names for name in SESSION_COOKIES):
            raise AssertionError(f"the callback set no console session cookie; cookies: {sorted(names)}")
        self.csrf = next((names[name] for name in CSRF_COOKIES if name in names), None)
        if self.csrf is None:
            raise AssertionError(f"the callback set no CSRF cookie; cookies: {sorted(names)}")
        self.signed_in_at = time.time()
        return self

    @property
    def api(self) -> Api:
        """The REST API as this person in the console (cookie session and CSRF echo)."""
        if self.csrf is None:
            raise AssertionError(f"{self.person.username} is not signed in to the console")
        return Api(self.server_url, csrf=self.csrf, client=self.client)

    def approve_device(self, user_code: str, *, device_name: str, approve: bool = True) -> None:
        self.api.call("getDeviceApproval", path={"userCode": user_code}).expect(200)
        self.api.call(
            "approveDevice", body={"user_code": user_code, "approve": approve, "device_name": device_name}
        ).expect(204)


@dataclass(frozen=True)
class DeviceLogin:
    name: str
    platform: Platform
    install_id: str
    token: str
    device_id: str
    organization_id: str

    @property
    def install_id_hash(self) -> str:
        return hashlib.sha256(self.install_id.encode("utf-8")).hexdigest()


def device_login(console: Console, *, name: str, platform: Platform, install_id: str | None = None) -> DeviceLogin:
    """What ``baton login`` does, over the API: request a code, approve it in the person's console, poll for the
    token."""
    install = install_id or secrets.token_hex(16)
    anonymous = Api(console.server_url, forwarded_for=seat_address())
    code = (
        anonymous.call(
            "requestDeviceCode",
            form={
                "client_id": "baton-cli",
                "device_name": name,
                "platform": platform,
                "install_id_hash": hashlib.sha256(install.encode("utf-8")).hexdigest(),
            },
        )
        .expect(200)
        .json()
    )
    # Each approval comes from a console sign-in of its own: the code entry limit (C-BE-20, 5 per console session in
    # 10 minutes) holds for a person at one browser, and the suite's long-lived people enroll a device in every test.
    approver = Console(console.server_url, console.person).sign_in()
    try:
        approver.approve_device(code["user_code"], device_name=name)
    finally:
        approver.client.close()
    issued = (
        anonymous.call(
            "pollDeviceToken",
            form={
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                "device_code": code["device_code"],
                "client_id": "baton-cli",
            },
        )
        .expect(200)
        .json()
    )
    return DeviceLogin(
        name, platform, install, issued["access_token"], issued["device"]["id"], issued["organization"]["id"]
    )
