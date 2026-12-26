"""A small organization of its own for a scenario whose criterion changes who its admins are, or its settings.

The shared Acme has one admin, Omar, whom every scenario needs; a criterion that deactivates or erases an admin, or
needs four of them, builds a world of its own here: ``baton-server bootstrap --allow-additional`` (test profile)
creates an organization named Acme, as the criterion names it, under a slug of its own, with its first admin's
binding; that admin signs in and invites the others, who sign in to accept, exactly as ``build_acme`` does.
"""

from __future__ import annotations

import itertools
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from e2e.harness.api import Api
from e2e.harness.console import Console
from e2e.harness.keycloak import Keycloak, Person
from e2e.harness.server import ServerSettings, bootstrap
from e2e.harness.world import OrgRole

_numbers = itertools.count(1)


@dataclass
class SmallOrganization:
    server_url: str
    slug: str
    consoles: dict[str, Console] = field(default_factory=dict[str, Console])
    member_ids: dict[str, str] = field(default_factory=dict[str, str])

    def api(self, key: str) -> Api:
        return self.consoles[key].api

    def set_surface(self, admin: str, surface: str, *, on: bool, reason: str) -> None:
        api = self.api(admin)
        current = api.call("getOrganization").expect(200)
        surfaces = {**current.json()["surfaces"], surface: on}
        api.call(
            "updateOrganization",
            body={"surfaces": surfaces, "reason": reason},
            if_match=current.headers.get("etag"),
        ).expect(200)

    def set_contact(self, api: Api, contact: Mapping[str, Any], reason: str | None) -> Any:
        """``PATCH /v1/organization`` with the whom-to-ask setting, by any caller; the answer as it came."""
        etag = self.api(next(iter(self.consoles))).call("getOrganization").expect(200).headers.get("etag")
        body: dict[str, Any] = {"surface_contact": dict(contact)}
        if reason is not None:
            body["reason"] = reason
        return api.call("updateOrganization", body=body, if_match=etag)

    def contact(self) -> dict[str, Any]:
        return dict(self.api(next(iter(self.consoles))).call("getOrganization").expect(200).json()["surface_contact"])

    def journal(self, admin: str, entry_type: str) -> list[dict[str, Any]]:
        """Every entry of this organization's journal of one type: the organization is the scenario's own."""
        entries: list[dict[str, Any]] = []
        cursor: str | None = None
        while True:
            query = {"type": entry_type, "cursor": cursor, "limit": 200}
            page = self.api(admin).call("listJournalEntries", query=query).expect(200).json()
            entries.extend(page["items"])
            cursor = page["next_cursor"]
            if cursor is None:
                return entries


def small_organization(
    settings: ServerSettings,
    keycloak: Keycloak,
    realm: str,
    people: Mapping[str, tuple[str, OrgRole]],
    *,
    first_admin: str,
) -> SmallOrganization:
    """Acme under a new slug: ``people`` maps a key to a display name and an organization role; ``first_admin``
    holds the bootstrap binding and invites the rest."""
    slug = f"acme-{next(_numbers)}-{first_admin}"
    accounts = {
        key: keycloak.create_person(realm, Person(f"{slug}-{key}", display, f"{key}@{slug}.example"))
        for key, (display, _) in people.items()
    }
    bootstrap(
        settings,
        slug=slug,
        name="Acme",
        admin_issuer=keycloak.issuer(realm),
        admin_subject=accounts[first_admin].subject,
        allow_additional=True,
    )
    world = SmallOrganization(settings.public_url, slug)
    world.consoles[first_admin] = Console(world.server_url, accounts[first_admin]).sign_in()
    admin = world.api(first_admin)
    for key, (_, role) in people.items():
        if key != first_admin:
            admin.call("createInvitation", body={"email": accounts[key].email, "org_role": role}).expect(201)
            world.consoles[key] = Console(world.server_url, accounts[key]).sign_in()
    for key, console in world.consoles.items():
        me = console.api.call("getMe").expect(200).json()
        assert me["organization"]["slug"] == slug, f"{key} signed in to {me['organization']['slug']}, not {slug}"
        world.member_ids[key] = str(me["member"]["id"])
    return world
