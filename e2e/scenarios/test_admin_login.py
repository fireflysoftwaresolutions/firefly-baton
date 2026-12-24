"""An admin-purpose login (R16.10, ADR 0024, D255, D409): only an admin approves it, and its token is an hour's admin
token the API takes and ``/mcp`` refuses.

What ``baton login --admin`` sends (packages/cli/src/baton_cli/login.py): a device code with ``purpose: admin`` from
the installation of Omar's registered device; Ben, who is no admin, opens the approval first.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from e2e.harness.api import Api
from e2e.harness.console import Console, seat_address
from e2e.harness.world import Acme, Device

ONE_HOUR = 3600
INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "probe", "version": "1"}},
}


@pytest.fixture
def omars_device(acme: Acme, tmp_path: Path) -> Iterator[Device]:
    device = acme.device("omar", "omar-mbp", platform="macos", root=tmp_path / "omar-mbp")
    yield device
    acme.admin.api.call(
        "revokeDevice", path={"deviceId": device.login.device_id}, body={"reason": "end of the scenario"}
    ).expect(200)


def admin_code(acme: Acme, device: Device) -> tuple[Api, dict[str, Any]]:
    anonymous = Api(acme.server_url, forwarded_for=seat_address())
    form = {
        "client_id": "baton-cli",
        "device_name": device.name,
        "platform": "macos",
        "install_id_hash": hashlib.sha256(device.login.install_id.encode("utf-8")).hexdigest(),
        "purpose": "admin",
    }
    return anonymous, anonymous.call("requestDeviceCode", form=form).expect(200).json()


@pytest.mark.criteria("AC-187")
def test_only_an_admin_approves_an_admin_login_and_its_hour_long_token_works_in_the_api_and_not_at_mcp(
    acme: Acme, omars_device: Device
) -> None:
    anonymous, code = admin_code(acme, omars_device)
    ben = Console(acme.server_url, acme.members["ben"].person).sign_in()
    try:
        shown = ben.api.call("getDeviceApproval", path={"userCode": code["user_code"]})
        refused = ben.api.call(
            "approveDevice", body={"user_code": code["user_code"], "approve": True, "device_name": "omar-mbp"}
        )
    finally:
        ben.client.close()
    assert (shown.status, shown.json()["purpose"]) == (200, "admin"), shown.body
    assert refused.status == 403, refused.body

    omar = Console(acme.server_url, acme.admin.person).sign_in()  # signed in a moment ago, within 15 minutes
    try:
        omar.approve_device(code["user_code"], device_name="omar-mbp")
    finally:
        omar.client.close()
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
    assert (issued["token_kind"], issued["expires_in"]) == ("admin", ONE_HOUR)
    token = Api(acme.server_url, token=issued["access_token"])
    me = token.call("getMe").expect(200).json()
    assert (me["principal"]["kind"], sorted(me["principal"]["scopes"])) == ("admin", ["admin", "import", "read"])
    token.call("listInvitations").expect(200)  # an admin operation accepts it

    mcp = httpx.post(
        f"{acme.server_url}/mcp",
        json=INITIALIZE,
        headers={"Authorization": f"Bearer {issued['access_token']}", "Accept": "application/json, text/event-stream"},
        timeout=10,
    )
    assert mcp.status_code == 403, mcp.text
