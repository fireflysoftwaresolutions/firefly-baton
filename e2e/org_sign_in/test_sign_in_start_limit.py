"""The sign-in start bucket keys on the client address baton decides (D478): 20 starts at once, then one every 30 s
per address. Behind a load balancer only the balancer's ``X-Forwarded-For`` counts; a process on the replica's own
host that names a new address in each request still comes from loopback, so it shares one bucket, because Uvicorn's
own handling of forwarded headers is off (``BatonUvicornServer``).
"""

from __future__ import annotations

import httpx
import pytest

from e2e.org_sign_in.conftest import Deployment

STARTS_AT_ONCE = 20


@pytest.mark.criteria("AB-77")
def test_a_loopback_flood_naming_a_new_address_each_time_gets_429_on_the_21st_start(
    deployment_behind_a_proxy: Deployment,
) -> None:
    url = f"{deployment_behind_a_proxy.settings.public_url}/auth/login"
    with httpx.Client(timeout=15, follow_redirects=False) as client:
        statuses = [
            client.get(url, headers={"X-Forwarded-For": f"198.51.100.{n}"}).status_code
            for n in range(1, STARTS_AT_ONCE + 2)
        ]

    assert statuses == [302] * STARTS_AT_ONCE + [429]
