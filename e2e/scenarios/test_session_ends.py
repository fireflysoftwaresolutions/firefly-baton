"""Who may end a person's laptop session, end to end in the shared Acme.

- A token an agent holds for Ana, delegated to a service account, acts for her but not in her laptop session: it
  cannot end that session (D613, D617); Ana herself ends it from the console (D615).
- An admin's forced stop of another person's session is taken only by the admin in person, from the console; an
  agent's token of the admin reads the session as any other end does, so Ana's session is not found (D623, D636).

The service account writes Ana's weekly research digest, a non-code job, and reads only her project.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from pathlib import Path

import pytest

from e2e.harness.api import Api
from e2e.harness.waiting import eventually
from e2e.harness.world import Acme, Seat, revoke, seat
from e2e.scenarios.steps import start_session


def state(seat: Seat, session: str) -> str:
    return str(seat.api.call("getSession", path={"sessionId": session}).expect(200).json()["state"])


def switch_api_tokens(acme: Acme, *, on: bool, reason: str) -> bool:
    """Switch Acme's API and SDK tokens as Omar; the switch as it was before."""
    current = acme.admin.api.call("getOrganization").expect(200)
    surfaces = current.json()["surfaces"]
    acme.admin.api.call(
        "updateOrganization",
        body={"surfaces": {**surfaces, "api_tokens": on}, "reason": reason},
        if_match=current.headers.get("etag"),
    ).expect(200)
    return bool(surfaces["api_tokens"])


@pytest.fixture
def delegated_for_ana(acme: Acme) -> Iterator[str]:
    """A delegated token acting for Ana: Omar switches API and SDK tokens on for the digest and creates its service
    account, Ana delegates to it. At the end the shared Acme is left as it was: Ana's delegation revoked, the service
    account disabled, and the switch as it was."""
    was = switch_api_tokens(acme, on=True, reason="The weekly research digest runs on a service account")
    issued: Delegated | None = None
    try:
        issued = issue_delegated_for_ana(acme)
        yield issued.token
    finally:
        if issued is not None:
            acme.members["ana"].api.call("revokeDelegation", path={"delegationId": issued.delegation}).expect(200)
            acme.admin.api.call(
                "updateServiceAccount",
                path={"serviceAccountId": issued.account},
                body={"status": "disabled", "reason": "The scenario's service account is done"},
                if_match=f'"{issued.account_version}"',
            ).expect(200)
        switch_api_tokens(acme, on=was, reason="The scenario's service account is done")


@dataclasses.dataclass(frozen=True)
class Delegated:
    token: str
    account: str
    account_version: int
    delegation: str


def issue_delegated_for_ana(acme: Acme) -> Delegated:
    omar, ana = acme.admin.api, acme.members["ana"].api
    project = acme.project().id
    created = omar.call("createServiceAccount", body={"name": "Weekly research digest"}).expect(201).json()
    account = created["id"]
    issued = omar.call(
        "createServiceAccountToken",
        path={"serviceAccountId": account},
        body={"scopes": ["read", "claims", "work"], "project_ids": [project], "expires_in_days": 1},
    )
    service = Api(acme.server_url, token=issued.expect(201).json()["token"])
    delegation = ana.call(
        "createDelegation",
        body={
            "service_account": account,
            "scopes": ["read", "claims", "work"],
            "projects": [project],
            "expires_in_days": 1,
        },
    ).expect(201)
    token = service.call("createDelegatedToken", path={"delegationId": delegation.json()["id"]}).expect(201)
    return Delegated(str(token.json()["token"]), account, int(created["version"]), delegation.json()["id"])


@pytest.fixture
def omar_device(acme: Acme, tmp_path: Path) -> Iterator[Seat]:
    taken = seat(acme, tmp_path, "omar", "omar-mbp", "macos")
    yield taken
    revoke(taken)


@pytest.mark.criteria("AC-454")
def test_a_delegated_token_cannot_end_its_members_laptop_session_and_the_console_can(
    acme: Acme, ana: Seat, delegated_for_ana: str
) -> None:
    laptop = start_session(ana, project=acme.project())
    delegated = Api(acme.server_url, token=delegated_for_ana)

    refused = delegated.call("endSession", path={"sessionId": laptop}, body={"reason": "cli"})

    assert (refused.status, refused.problem) == (404, "not-found")
    assert state(ana, laptop) != "ended"
    acme.members["ana"].api.call("endSession", path={"sessionId": laptop}, body={"reason": "cli"}).expect(202)
    assert state(ana, laptop) == "ended"


@pytest.mark.criteria("AC-457")
def test_an_admins_forced_stop_is_taken_only_from_the_console(acme: Acme, ana: Seat, omar_device: Seat) -> None:
    laptop = start_session(ana, project=acme.project())
    forced = {"reason": "admin", "admin_reason": "Ana's laptop was reported stolen this morning"}

    by_agent = omar_device.api.call("endSession", path={"sessionId": laptop}, body=forced)

    assert (by_agent.status, by_agent.problem) == (404, "not-found")
    assert state(ana, laptop) != "ended"
    acme.admin.api.call("endSession", path={"sessionId": laptop}, body=forced).expect(202)
    assert state(ana, laptop) == "ended"


@pytest.mark.criteria("AC-457")
@pytest.mark.xfail(strict=True, reason="B-iidvww8ad8ki: the forced stop sends the ended person no inbox notice yet")
def test_the_person_an_admin_stops_hears_of_it_once_in_the_inbox(acme: Acme, ana: Seat) -> None:
    laptop = start_session(ana, project=acme.project())
    inbox = acme.members["ana"].api
    before = {entry["id"] for entry in inbox.call("listInbox").expect(200).json()["items"]}
    forced = {"reason": "admin", "admin_reason": "Ana's laptop was reported stolen this morning"}

    acme.admin.api.call("endSession", path={"sessionId": laptop}, body=forced).expect(202)

    def told() -> list[dict[str, object]] | None:
        items = inbox.call("listInbox").expect(200).json()["items"]
        return [entry for entry in items if entry["id"] not in before] or None

    assert len(eventually(told, timeout=10, what="Ana's inbox notice of the forced stop")) == 1
