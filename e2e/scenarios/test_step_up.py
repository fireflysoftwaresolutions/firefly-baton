"""A privileged write needs a console sign-in under 15 minutes old (R16.9, C-BE-08): a client calling with an older
console session changes nothing. The console's own step-up dialog, which keeps the reason and the successor across
the new sign-in, is console/e2e/members.spec.ts ("removes a member only after a fresh sign-in").
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime

import pytest

from baton_protocol.ids import decode
from e2e.harness.console import Console
from e2e.harness.postgres import BatonDatabase
from e2e.harness.waiting import eventually
from e2e.harness.world import Acme

PAST_THE_WINDOW = 16  # minutes: the window is 15 (C-BE-08)
PRINCIPAL_CACHE_SECONDS = 2


@pytest.fixture
def omars_old_sign_in(acme: Acme, baton_database: BatonDatabase) -> Iterator[Console]:
    """A console of Omar's whose sign-in the database says was 16 minutes ago; put back at the end."""
    console = Console(acme.server_url, acme.admin.person).sign_in()
    omar = decode(acme.admin.id, "mbr")
    baton_database.age_console_sign_in(omar, PAST_THE_WINDOW)
    try:
        yield console
    finally:
        baton_database.age_console_sign_in(omar, -PAST_THE_WINDOW)
        console.client.close()


def server_now(acme: Acme) -> datetime:
    return datetime.fromisoformat(acme.admin.api.call("getMeta").expect(200).json()["time"].replace("Z", "+00:00"))


@pytest.mark.criteria("AC-186")
def test_a_removal_from_a_console_signed_in_16_minutes_ago_is_refused_and_ben_stays_a_member(
    acme: Acme, omars_old_sign_in: Console
) -> None:
    ben, lea = acme.members["ben"], acme.members["lea"]
    aged_at = server_now(acme)
    # The server caches a principal for 2 seconds; past that, Omar's next call reads the aged sign-in.
    eventually(
        lambda: True if (server_now(acme) - aged_at).total_seconds() > PRINCIPAL_CACHE_SECONDS else None,
        timeout=PRINCIPAL_CACHE_SECONDS + 5,
        interval=0.5,
        what="the cached principal of the aged console session to lapse",
    )
    body = {"reason": "left Acme on Dec 20", "successor": lea.id}
    answer = omars_old_sign_in.api.call("deactivateMember", path={"memberId": ben.id}, body=body)
    assert (answer.status, answer.problem) == (403, "recent-sign-in-required"), answer.body
    member = acme.admin.api.call("getMember", path={"memberId": ben.id}).expect(200).json()
    assert member["status"] == "active", "Ben is still a member"
