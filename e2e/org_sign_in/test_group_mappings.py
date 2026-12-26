"""Provider groups map to teams at each sign-in through the provider, from the ID token only (R61.7; ADR 0049
decision 6).

Acme's Entra groups are object ids: ``sg-payments`` maps to Payments as member and ``sg-ledger`` to Ledger as lead.
Lea leads Payments by hand and is in no mapped group; a person's group changes at the provider are the realm's
account attribute ``entra_groups``, changed for the scenario and restored after it.
"""

from __future__ import annotations

from typing import Any

import pytest

from baton_protocol.ids import decode
from e2e.org_sign_in.realms import SG_LEDGER, SG_PAYMENTS, EmulationRealm
from e2e.org_sign_in.txt_dns import TxtServer
from e2e.org_sign_in.world import Organization, OrgConsole, entra_on, entries, map_groups

SECTION_FIELDS = {"audience": "The pricing board", "purpose": "A section of the EU fee market report"}


def mapped_acme(organization: Organization, realm: EmulationRealm, dns: TxtServer) -> dict[str, Any]:
    provider = entra_on(organization, realm, dns)
    map_groups(
        organization.admin,
        provider,
        (SG_PAYMENTS, "sg-payments", organization.teams["Payments"], "member"),
        (SG_LEDGER, "sg-ledger", organization.teams["Ledger"], "lead"),
    )
    return provider


def member_id(console: OrgConsole) -> str:
    return str(console.api.call("getMe").expect(200).json()["member"]["id"])


@pytest.mark.criteria("AC-378")
def test_mapped_groups_move_a_person_between_teams_and_hand_off_their_open_work(
    acme_org: Organization, entra_acme_realm: EmulationRealm, dns: TxtServer
) -> None:
    mapped_acme(acme_org, entra_acme_realm, dns)
    lea = acme_org.members["lea"]

    joined, nora_console = acme_org.sign_in(entra_acme_realm, "nora.kim@acme.example", route="email")
    assert joined.signed_in, joined.landing
    nora = member_id(nora_console)
    assert acme_org.team_roles("Payments").get(nora) == "member"

    project = (
        lea.api.call(
            "createProject",
            body={"key": f"{acme_org.slug}/eu-fee-launch", "name": "EU fee launch", "team": acme_org.teams["Payments"]},
        )
        .expect(201)
        .json()
    )
    items = [
        lea.api.call(
            "createItem",
            body={
                "type": "document",
                "fields": SECTION_FIELDS,
                "title": title,
                "project": project["id"],
                "state": "ready",
                "assignee_member": nora,
            },
        )
        .expect(201)
        .json()["id"]
        for title in ("Fee table", "Competitor fees")
    ]

    with entra_acme_realm.attribute_changed("nora.kim@acme.example", "entra_groups", [SG_LEDGER]):
        moved, _ = acme_org.sign_in(entra_acme_realm, "nora.kim@acme.example", route="email")

    assert moved.signed_in, moved.landing
    assert acme_org.team_roles("Ledger").get(nora) == "lead"
    assert nora not in acme_org.team_roles("Payments")
    assert acme_org.team_roles("Payments")[lea.id] == "lead"  # set by hand, never by a mapping
    # D440: her open work goes to the team's first other active lead by when they joined it, as removeTeamMember
    # does: Omar, who created Payments and leads it since (createTeam makes the creating admin a lead).
    handoffs = acme_org.admin.api.call("listHandoffs", query={"project": project["id"]}).expect(200).json()["items"]
    assert [(h["receiver"]["kind"], h["receiver"]["member"]["id"], sorted(h["items"])) for h in handoffs] == [
        ("member", acme_org.admin.id, sorted(items))
    ]


@pytest.mark.criteria("AC-378")
def test_a_mapping_never_takes_out_a_teams_last_lead(
    acme_org: Organization, entra_acme_realm: EmulationRealm, dns: TxtServer
) -> None:
    """Cara joins Ledger as a lead through ``sg-ledger``; Omar, who created Ledger and so led it (createTeam), leaves
    it, so Cara is its only lead; then she moves from ``sg-ledger`` to ``sg-payments`` at the provider."""
    mapped_acme(acme_org, entra_acme_realm, dns)
    joined, cara_console = acme_org.sign_in(entra_acme_realm, "cara@acme.example", route="email")
    assert joined.signed_in, joined.landing
    cara = member_id(cara_console)
    omar = acme_org.admin
    assert acme_org.team_roles("Ledger") == {omar.id: "lead", cara: "lead"}
    omar.api.call(
        "removeTeamMember",
        path={"teamId": acme_org.teams["Ledger"], "memberId": omar.id},
        body={"reason": "Cara leads Ledger from now on", "work_to": cara},
    ).expect(204)
    assert acme_org.team_roles("Ledger") == {cara: "lead"}

    # She moves to sg-payments: a token with no groups claim at all would change no team (decision 6), so the
    # claim stays and only names another group.
    with entra_acme_realm.attribute_changed("cara@acme.example", "entra_groups", [SG_PAYMENTS]):
        again, _ = acme_org.sign_in(entra_acme_realm, "cara@acme.example", route="email")

    assert again.signed_in, again.landing
    assert acme_org.team_roles("Ledger") == {cara: "lead"}
    kept = [entry for entry in entries(acme_org.admin.api) if entry["type"] == "team.mapping_kept_lead"]
    assert [(entry["subject"]["id"], entry["payload"]["member"]) for entry in kept] == [
        (acme_org.teams["Ledger"], str(decode(cara, "mbr")))  # payloads carry ids as uuids
    ]
    notices = acme_org.admin.api.call("listInbox", query={"limit": 200}).expect(200).json()["items"]
    assert any("Ledger" in notice["summary"] and "lead" in notice["summary"] for notice in notices)


@pytest.mark.criteria("AC-379")
def test_an_entra_overage_changes_no_team(
    acme_org: Organization, entra_acme_realm: EmulationRealm, dns: TxtServer
) -> None:
    """R61.7 and AC-379: Raj's token says he has too many groups to send (``_claim_names``) and carries none."""
    mapped_acme(acme_org, entra_acme_realm, dns)
    # First a sign-in with his groups, so he joins Payments through sg-payments; then the overage.
    with (
        entra_acme_realm.attribute_changed("raj@acme.example", "entra_groups", [SG_PAYMENTS]),
        entra_acme_realm.attribute_changed("raj@acme.example", "entra_claim_names", None),
    ):
        first, raj_console = acme_org.sign_in(entra_acme_realm, "raj@acme.example", route="email")
    assert first.signed_in, first.landing
    raj = member_id(raj_console)
    teams_before = (acme_org.team_roles("Payments").get(raj), acme_org.team_roles("Ledger").get(raj))

    overage, _ = acme_org.sign_in(entra_acme_realm, "raj@acme.example", route="email")

    assert overage.signed_in, overage.landing
    assert teams_before == ("member", None)
    assert (acme_org.team_roles("Payments").get(raj), acme_org.team_roles("Ledger").get(raj)) == teams_before
    notices = acme_org.admin.api.call("getSignInSettings").expect(200).json()["notices"]
    assert [notice["kind"] for notice in notices if notice["kind"] == "groups_overage"] == ["groups_overage"]
