"""Whom a refused agent is told to ask when an admin switched its surface off (R38.25), end to end.

Each scenario plays in an Acme of its own (``organizations.py``), with the criterion's own people: the shared Acme has
only Omar as admin, and these criteria need two to four admins, one of them deactivated. The refused agent is Ana
Ruiz's Claude connector (claude.ai) calling ``/mcp`` with Claude connectors off: the same refusal, with the same
``organization`` and ``contact`` and the same closing sentence, as the ChatGPT app's that the criteria name, through
the surface the harness can issue a token for (``createConnectorToken``).
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import pytest

from e2e.harness.api import Api
from e2e.harness.console import device_login
from e2e.harness.keycloak import ConsoleRealm, Keycloak
from e2e.harness.mcp_client import challenge
from e2e.harness.server import ServerSettings
from e2e.harness.world import Acme, OrgRole
from e2e.scenarios.organizations import SmallOrganization, small_organization

DESK = "the IT service desk, #baton-help in Slack"
REASON = "Send surface requests to the desk"
CONNECTORS = "claude_connectors"


@pytest.fixture
def organization(
    acme: Acme, baton_settings: ServerSettings, keycloak_server: Keycloak, console_realm: ConsoleRealm
) -> Iterator[Any]:
    """Build an Acme of the scenario's own with the people it names (the shared Acme must exist first)."""
    built: list[SmallOrganization] = []

    def build(people: dict[str, tuple[str, OrgRole]], *, first_admin: str) -> SmallOrganization:
        built.append(
            small_organization(baton_settings, keycloak_server, console_realm.name, people, first_admin=first_admin)
        )
        return built[-1]

    yield build
    for world in built:
        for console in world.consoles.values():
            console.client.close()


def connector_token(world: SmallOrganization, key: str) -> str:
    """The member's Claude connector token, issued while Claude connectors are on; they are switched off after."""
    answer = world.api(key).call("createConnectorToken", body={"name": "Claude Cowork", "scopes": ["read", "work"]})
    return str(answer.expect(201).json()["token"])


def refusal(world: SmallOrganization, token: str) -> tuple[int, dict[str, Any]]:
    answered = challenge(f"{world.server_url}/mcp", token=token)
    assert isinstance(answered.body, dict), answered.body
    return answered.status, answered.body


def admins_named(body: dict[str, Any]) -> list[str]:
    return [admin["display_name"] for admin in body["contact"].get("admins", [])]


def contact_changes(world: SmallOrganization) -> list[dict[str, Any]]:
    """The ``org.settings_changed`` entries that changed the whom-to-ask setting."""
    return [
        entry
        for entry in world.journal(next(iter(world.consoles)), "org.settings_changed")
        if "surface_contact" in json.dumps(entry["payload"])
    ]


def ana_refused_with_admins(
    organization: Any, people: dict[str, tuple[str, OrgRole]], first_admin: str
) -> tuple[SmallOrganization, str]:
    """Acme with the setting admins and Claude connectors off, and Ana Ruiz's connector token."""
    world = organization({**people, "ana": ("Ana Ruiz", "member")}, first_admin=first_admin)
    world.set_surface(first_admin, CONNECTORS, on=True, reason="Ana connects Claude in claude.ai")
    token = connector_token(world, "ana")
    world.set_surface(first_admin, CONNECTORS, on=False, reason="Claude connectors wait for the pilot")
    world.set_contact(world.api(first_admin), {"setting": "admins", "text": None}, "Name the admins to agents").expect(
        200
    )
    return world, token


@pytest.mark.criteria("AC-444")
def test_only_an_admin_in_the_console_changes_whom_to_ask_and_with_a_reason(organization: Any) -> None:
    world = organization(
        {"lea": ("Lea Park", "admin"), "omar": ("Omar Haddad", "admin"), "ana": ("Ana Ruiz", "member")},
        first_admin="lea",
    )
    world.set_surface("lea", CONNECTORS, on=True, reason="Lea connects Claude Cowork")
    lea_device = Api(
        world.server_url, token=device_login(world.consoles["lea"], name="lea-mbp", platform="macos").token
    )
    lea_connector = Api(world.server_url, token=connector_token(world, "lea"))

    by_ana = world.set_contact(world.api("ana"), {"setting": "admins", "text": None}, "Name the admins to agents")
    no_reason = world.set_contact(world.api("lea"), {"setting": "text", "text": DESK}, None)
    assert by_ana.status == 403
    assert (no_reason.status, no_reason.problem) == (422, "validation")
    assert world.contact()["setting"] == "nobody"

    world.set_contact(world.api("lea"), {"setting": "text", "text": DESK}, REASON).expect(200)
    slack = {"setting": "text", "text": "#baton-help in Slack"}
    for token in (lea_device, lea_connector):
        refused = world.set_contact(token, slack, "Send surface requests to Slack")
        assert (refused.status, refused.problem) == (403, "insufficient-scope")
    assert world.contact() == {"setting": "text", "text": DESK}

    changed = contact_changes(world)
    assert len(changed) == 1, changed
    assert changed[0]["attribution"]["member"]["display_name"] == "Lea Park"
    assert DESK in json.dumps(changed[0], ensure_ascii=False)
    assert REASON in json.dumps(changed[0], ensure_ascii=False)


@pytest.mark.criteria("AC-445")
def test_a_contact_text_that_breaks_its_rules_is_refused_and_one_period_ends_the_refusal(organization: Any) -> None:
    world = organization({"lea": ("Lea Park", "admin"), "ana": ("Ana Ruiz", "member")}, first_admin="lea")
    world.set_surface("lea", CONNECTORS, on=True, reason="Ana connects Claude in claude.ai")
    token = connector_token(world, "ana")
    world.set_surface("lea", CONNECTORS, on=False, reason="Claude connectors wait for the pilot")
    lea = world.api("lea")

    broken = [
        {"setting": "text", "text": "d" * 201},
        {"setting": "text", "text": "the IT service desk\ncall 555"},
        {"setting": "nobody", "text": "the IT service desk"},
        {"setting": "text", "text": None},
    ]
    for contact in broken:
        answer = world.set_contact(lea, contact, REASON)
        assert (answer.status, answer.problem) == (422, "validation"), contact
    assert world.contact()["setting"] == "nobody"
    assert contact_changes(world) == []

    world.set_contact(lea, {"setting": "text", "text": "d" * 200}, REASON).expect(200)
    world.set_contact(lea, {"setting": "text", "text": "the IT service desk."}, REASON).expect(200)
    assert world.contact() == {"setting": "text", "text": "the IT service desk."}  # stored as written (EC-166)

    status, body = refusal(world, token)
    assert (status, body["slug"]) == (403, "surface-disabled")
    assert body["detail"].endswith("Acme says whom to ask: the IT service desk.")
    assert "desk.." not in body["detail"]


@pytest.mark.criteria("AC-447")
def test_the_setting_admins_names_the_first_three_of_four_admins(organization: Any) -> None:
    people: dict[str, tuple[str, OrgRole]] = {
        "omar": ("Omar Haddad", "admin"),
        "raj": ("Raj Mehta", "admin"),
        "lea": ("Lea Park", "admin"),
        "cara": ("Cara Lind", "admin"),
    }
    world, token = ana_refused_with_admins(organization, people, "omar")

    status, body = refusal(world, token)

    assert (status, body["slug"]) == (403, "surface-disabled")
    assert body["detail"].endswith("Ask an admin of Acme to switch it on: Cara Lind, Lea Park, Omar Haddad.")
    assert body["contact"]["setting"] == "admins"
    assert admins_named(body) == ["Cara Lind", "Lea Park", "Omar Haddad"]
    assert "Raj Mehta" not in json.dumps(body, ensure_ascii=False)


@pytest.mark.criteria("AC-449")
def test_a_deactivated_admin_is_named_in_no_refusal_right_after_the_deactivation(organization: Any) -> None:
    """EC-159: the admins are read at each refusal, never from a list kept when the setting was saved (D577)."""
    world, token = ana_refused_with_admins(
        organization, {"lea": ("Lea Park", "admin"), "omar": ("Omar Haddad", "admin")}, "lea"
    )
    status, before = refusal(world, token)
    assert (status, admins_named(before)) == (403, ["Lea Park", "Omar Haddad"])

    world.api("lea").call(
        "deactivateMember",
        path={"memberId": world.member_ids["omar"]},
        body={"successor": world.member_ids["lea"], "reason": "Omar left Acme at the end of the year"},
    ).expect(200)
    status, after = refusal(world, token)  # right after, with no wait in between

    assert (status, after["slug"]) == (403, "surface-disabled")
    assert after["detail"].endswith("Ask an admin of Acme to switch it on: Lea Park.")
    assert after["contact"]["setting"] == "admins"
    assert admins_named(after) == ["Lea Park"]
    assert "Omar Haddad" not in json.dumps(after, ensure_ascii=False)
    assert len(contact_changes(world)) == 1  # the setting was saved once, before Omar's deactivation
