# ruff: noqa: F811 - the fixtures of test_sign_in_settings, imported by name
"""A link for a member already linked to the organization's provider, on PostgreSQL 17 (D458, AC-401).

A person who left and came back often has a new account at the organization's provider. An admin names them in
createIdentityLinks; following the link adds the identity they sign in with now and keeps the old one until an admin
unlinks it, so they sign in as their old member, with their work. ``all_unlinked`` still leaves linked people out.
"""

from __future__ import annotations

from typing import Any

from baton_server.identity.application.ports import LinkState
from packages.server.tests.integration.test_sign_in_links import _follow, another_member, links_of
from packages.server.tests.integration.test_sign_in_settings import (  # noqa: F401 - the fixtures
    REASON,
    World,
    context,
    journaled,
    on_provider,
    unit,
    world,
)
from packages.server.tests.integration.test_sign_in_through_provider import linked
from packages.server.tests.integration.units import in_unit


async def test_a_named_member_already_linked_gets_a_link_that_adds_the_new_identity_and_keeps_the_old(
    baton: Any, context: Any, world: World, organization: Any
) -> None:
    principal, provider_id = await on_provider(baton, world, organization)
    await linked(baton, organization, provider_id, organization.member_id, "raj-before-he-left")
    service = links_of(world)

    made = await in_unit(
        unit(organization),
        lambda: service.create(principal, members=[organization.member_id], all_unlinked=False, reason=REASON),
    )
    signed = await _follow(
        baton, world, organization, service, principal, made.links[0].link.id, sub="raj-after-he-came-back"
    )

    assert made.skipped == []
    assert [view.link.member_id for view in made.links] == [organization.member_id]
    assert signed.session.member_id == organization.member_id
    async with baton.transaction("baton_app", organization.id, journaled=False) as connection:
        identities = await connection.fetch(
            "SELECT id, member_id, subject FROM baton.member_identities WHERE org_id = $1 AND provider_id = $2 "
            "ORDER BY subject",
            organization.id,
            provider_id,
        )
        link = await connection.fetchrow(
            "SELECT state, identity_id FROM baton.identity_links WHERE org_id = $1 AND id = $2",
            organization.id,
            made.links[0].link.id,
        )
    assert [(row["member_id"], row["subject"]) for row in identities] == [
        (organization.member_id, "raj-after-he-came-back"),
        (organization.member_id, "raj-before-he-left"),
    ]
    new_identity = next(row["id"] for row in identities if row["subject"] == "raj-after-he-came-back")
    assert (link["state"], link["identity_id"], signed.session.identity_id) == (
        LinkState.USED.value,
        new_identity,
        new_identity,
    )
    kinds = [kind for kind, _ in await journaled(baton, organization)]
    assert kinds[-2:] == ["member.identity_linked", "identity_link.used"]


async def test_every_unlinked_person_still_leaves_out_the_linked_ones(
    baton: Any, context: Any, world: World, organization: Any
) -> None:
    principal, provider_id = await on_provider(baton, world, organization)
    await linked(baton, organization, provider_id, organization.member_id, "ana-at-acme")
    ben = await another_member(organization)
    service = links_of(world)

    made = await in_unit(
        unit(organization), lambda: service.create(principal, members=None, all_unlinked=True, reason=REASON)
    )

    assert [view.link.member_id for view in made.links] == [ben]
    assert made.skipped == []
