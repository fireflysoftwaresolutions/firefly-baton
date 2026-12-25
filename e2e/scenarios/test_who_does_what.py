"""Who does what (ADR 0044): replacing a responsible needs a reason, is journaled with both holders and tells everyone
involved; a lead changes a team's members only as a person, never through a token an agent holds.

The work is a document's section, not code: the people of the Payments team write a market report together.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest

from baton_protocol.ids import decode
from e2e.harness.api import Api
from e2e.harness.world import Acme, Member, Seat
from e2e.scenarios.steps import journal, only

REASON = "Ben is on the DE section until Friday"
NOTE = "I wrote the FR one"
STAFFING = "Interim readout staffing"
# The built-in document type (contracts/schemas/item-types/document.v1.json) asks for its audience and purpose.
SECTION_FIELDS = {"audience": "The pricing board", "purpose": "A section of the EU fee market report"}


def uuid_of(member: Member) -> str:
    return str(decode(member.id, "mbr"))


def inbox_about(api: Api, item_id: str) -> list[dict[str, Any]]:
    """The caller's open inbox entries that point at one item."""
    return [entry for entry in api.call("listInbox").expect(200).json()["items"] if item_id in entry["ref"]]


def cards_of(board: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The cards of a board's first page of each cell, by item id, with the lane each one is in."""
    return {
        card["id"]: {**card, "lane": lane["label"]}
        for lane in board["lanes"]
        for cell in lane["cells"]
        for card in cell["cards"]
    }


def document_section(acme: Acme, title: str) -> dict[str, Any]:
    """A ready document item of Payments: Ben responsible, Lea accountable, Cara informed."""
    lea, ben, cara = (acme.members[key] for key in ("lea", "ben", "cara"))
    item = (
        lea.api.call(
            "createItem",
            body={
                "type": "document",
                "fields": SECTION_FIELDS,
                "title": title,
                "project": acme.project().id,
                "state": "ready",
                "assignee_member": ben.id,
                "accountable": lea.id,
            },
        )
        .expect(201)
        .json()
    )
    informed = lea.api.call(
        "assignItem", path={"itemId": item["id"]}, body={"informed_add": [{"member": cara.id}]}
    ).expect(200)
    return dict(informed.json()["item"])


@pytest.mark.criteria("AC-294")
def test_replacing_a_responsible_needs_a_reason_is_journaled_and_tells_everyone(acme: Acme) -> None:
    lea, ana, ben, cara = (acme.members[key] for key in ("lea", "ana", "ben", "cara"))
    item = document_section(acme, "Market report: the DE section")
    assert item["assignee"]["member"]["id"] == ben.id

    bare = lea.api.call("assignItem", path={"itemId": item["id"]}, body={"responsible": {"member": ana.id}})
    assert (bare.status, bare.problem) == (422, "reason-required")
    unchanged = lea.api.call("getItem", path={"itemId": item["id"]}).expect(200).json()
    assert (unchanged["assignee"]["member"]["id"], unchanged["version"]) == (ben.id, item["version"])

    lea.api.call(
        "assignItem", path={"itemId": item["id"]}, body={"responsible": {"member": ana.id}, "reason": REASON}
    ).expect(200)
    now = lea.api.call("getItem", path={"itemId": item["id"]}).expect(200).json()
    assert now["assignee"]["member"]["id"] == ana.id

    entries = journal(lea.api, item=item["id"], type="item.assigned")
    moved = only([e for e in entries if e["payload"].get("to_member") == uuid_of(ana)], "assignment to Ana")
    assert moved["payload"]["from_member"] == uuid_of(ben)
    assert moved["attribution"]["member"]["id"] == lea.id
    assert any(text.get("field") == "reason" and REASON in str(text) for text in moved["texts"])

    for told in (ana, ben, cara):
        about = inbox_about(told.api, item["id"])
        assert about, f"{told.name} was not told about the new responsible"
        # The reason is Lea's text: it comes beside baton's own summary, with its author, never inside it (D258).
        given = [entry["reason"] for entry in about if entry["reason"] is not None]
        assert any(r["text"] == REASON and r["author"]["id"] == lea.id for r in given), f"{told.name}: {about}"
        assert not any(REASON in entry["summary"] for entry in about)
    assert any(entry["kind"] == "assignment" for entry in inbox_about(ana.api, item["id"]))


@pytest.mark.criteria("AC-324")
def test_a_lead_adds_a_member_from_the_console_and_her_agent_cannot(acme: Acme, lea: Seat) -> None:
    admin, ben, cara = acme.admin, acme.members["ben"], acme.members["cara"]
    research = admin.api.call("createTeam", body={"name": "Research"}).expect(201).json()
    admin.api.call(
        "addTeamMember", path={"teamId": research["id"], "memberId": lea.device.owner.id}, body={"role": "lead"}
    ).expect(200)

    added = lea.device.owner.api.call(
        "addTeamMember", path={"teamId": research["id"], "memberId": ben.id}, body={"role": "member"}
    ).expect(200)
    refused = lea.api.call(
        "addTeamMember", path={"teamId": research["id"], "memberId": cara.id}, body={"role": "member"}
    )

    assert added.json()["role"] == "member"
    assert refused.status == 403
    members = {
        row["member"]["id"] for row in admin.api.call("getTeam", path={"teamId": research["id"]}).json()["members"]
    }
    assert (ben.id in members, cara.id in members) == (True, False)
    joined = journal(admin.api, type="team.member_added")
    assert any(entry["attribution"]["member"]["id"] == lea.device.owner.id for entry in joined)


def readout_plan(acme: Acme, title: str, sections: dict[str, Member]) -> tuple[str, dict[str, dict[str, Any]]]:
    """A plan of Lea's that holds one ready document item per section, each with its responsible."""
    lea = acme.members["lea"]
    plan = lea.api.call(
        "createPlan",
        body={
            "kind": "plan",
            "project": acme.project().id,
            "title": title,
            "body": "The report's sections first.",
            "reason": "Staff the interim readout",
        },
    ).expect(201)
    plan_id = str(plan.json()["id"])
    items = {
        section: lea.api.call(
            "createItem",
            body={
                "type": "document",
                "fields": SECTION_FIELDS,
                "title": section,
                "project": acme.project().id,
                "state": "ready",
                "assignee_member": responsible.id,
                "accountable": lea.id,
            },
        )
        .expect(201)
        .json()
        for section, responsible in sections.items()
    }
    if items:
        lea.api.call(
            "addPlanWork",
            path={"planId": plan_id},
            body={"items": [item["id"] for item in items.values()], "reason": "The readout's sections"},
        ).expect(200)
    return plan_id, items


def start_on_the_board(member: Member, item: dict[str, Any], plan_id: str) -> dict[str, Any]:
    """The responsible drags their card from Ready to In progress on the plan's board."""
    moved = member.api.call(
        "moveItem", path={"itemId": item["id"]}, body={"event": "start", "board": {"kind": "plan", "id": plan_id}}
    )
    return dict(moved.expect(200).json())


@pytest.mark.criteria("AC-311")
def test_a_wip_limit_warns_and_never_blocks(acme: Acme) -> None:
    lea, ana, ben, cara = (acme.members[key] for key in ("lea", "ana", "ben", "cara"))
    plan_id, items = readout_plan(
        acme,
        "Interim readout: WIP",
        {"FR section": ana, "UK section": cara, "Summary": lea, "DE section": ben},
    )
    lea.api.call(
        "putBoardLimits", query={"plan_board": plan_id}, body={"columns": [{"state": "in_progress", "limit": 3}]}
    ).expect(200)
    for section, member in (("FR section", ana), ("UK section", cara), ("Summary", lea)):
        assert start_on_the_board(member, items[section], plan_id)["warnings"] == []

    moved = start_on_the_board(ben, items["DE section"], plan_id)

    assert moved["item"]["state"] == "in_progress"
    assert moved["item"]["lock"]["holder"]["id"] == ben.id
    assert [(w["code"], w["text"]) for w in moved["warnings"]] == [
        ("over_wip_limit", "In progress is over its limit of 3.")
    ]
    board = lea.api.call("getBoard", query={"plan_board": plan_id}).expect(200).json()
    column = next(c for c in board["columns"] if c["state"] == "in_progress")
    assert (column["count"], column["limit"], column["over_limit"]) == (4, 3, True)
    transitions = journal(lea.api, item=items["DE section"]["id"], type="item.transitioned")
    started = only([e for e in transitions if e["payload"]["to"] == "in_progress"], "start of the DE section")
    assert started["payload"]["wip"] == {"limit": 3, "count": 4}


@pytest.mark.criteria("AC-309")
def test_the_board_shows_a_plans_items_by_state_with_a_lane_per_person(acme: Acme) -> None:
    lea, ana, ben, cara = (acme.members[key] for key in ("lea", "ana", "ben", "cara"))
    plan_id, items = readout_plan(
        acme,
        "Interim readout: board",
        {"Sources": ana, "Interviews": ben, "Survey": cara, "Old draft": lea},
    )
    start_on_the_board(ben, items["Interviews"], plan_id)
    lea.api.call(
        "transitionItem",
        path={"itemId": items["Old draft"]["id"]},
        body={"event": "cancel", "reason": "Merged into the summary"},
    ).expect(200)
    loose = lea.api.call(
        "createItem",
        body={
            "type": "document",
            "fields": SECTION_FIELDS,
            "title": "Glossary",
            "project": acme.project().id,
            "state": "ready",
        },
    ).expect(201)
    lea.api.call(
        "addPlanWork", path={"planId": plan_id}, body={"items": [loose.json()["id"]], "reason": "Nobody has it yet"}
    ).expect(200)

    board = lea.api.call("getBoard", query={"plan_board": plan_id, "by": "person"}).expect(200).json()

    assert [c["state"] for c in board["columns"]] == ["backlog", "ready", "in_progress", "blocked", "in_review", "done"]
    lanes = [(lane["kind"], lane["label"]) for lane in board["lanes"]]
    assert lanes[0] == ("unassigned", "Nobody yet"), lanes
    people = [label for kind, label in lanes[1:]]
    assert people == sorted(people), lanes  # then one lane per person, by name
    cards = cards_of(board)
    assert items["Old draft"]["id"] not in cards  # canceled is hidden
    interviews = cards[items["Interviews"]["id"]]
    assert (interviews["state"], interviews["lane"], interviews["responsible"]["member"]["id"]) == (
        "in_progress",
        ben.name,
        ben.id,
    )
    assert (cards[loose.json()["id"]]["lane"], cards[loose.json()["id"]]["responsible"]) == ("Nobody yet", None)
    assert {cards[items[s]["id"]]["lane"] for s in ("Sources", "Survey")} == {ana.name, cara.name}


@pytest.mark.criteria("AC-302")
def test_a_member_asks_to_take_work_and_the_accountable_accepts(acme: Acme) -> None:
    lea, ben = acme.members["lea"], acme.members["ben"]
    plan_id, _ = readout_plan(acme, "Interim readout: takes", {})
    unassigned = (
        lea.api.call(
            "createItem",
            body={
                "type": "document",
                "fields": SECTION_FIELDS,
                "title": "Draft the DE section",
                "project": acme.project().id,
                "state": "ready",
                "accountable": lea.id,
            },
        )
        .expect(201)
        .json()
    )
    lea.api.call(
        "addPlanWork", path={"planId": plan_id}, body={"items": [unassigned["id"]], "reason": "The DE section's draft"}
    ).expect(200)

    asked = ben.api.call("takeItem", path={"itemId": unassigned["id"]}, body={"note": NOTE}).expect(200).json()

    assert (asked["outcome"], asked["decider"]["id"]) == ("requested", lea.id)
    request = asked["request"]
    shown = lea.api.call("getRequest", path={"requestId": request["id"]}).expect(200).json()
    assert (shown["from"]["member"]["id"], shown["text"]["text"]) == (ben.id, NOTE)
    assert shown["take"]["unit"] == f"item:{unassigned['id']}"
    assert any(entry["ref"] == request["id"] for entry in lea.api.call("listInbox").expect(200).json()["items"])

    lea.api.call("answerRequest", path={"requestId": request["id"]}, body={"accept": True}).expect(200)

    taken = lea.api.call("getItem", path={"itemId": unassigned["id"]}).expect(200).json()
    assert taken["assignee"]["member"]["id"] == ben.id
    moved = only(journal(lea.api, item=unassigned["id"], type="item.assigned"), "assignment by the take request")
    assert (moved["payload"]["via"], moved["payload"]["to_member"]) == ("take", uuid_of(ben))
    assert inbox_about(ben.api, unassigned["id"]), "Ben was not told his request was accepted"
    # The decider sees the requester's load with the request (R56.9).
    assert (shown["take"].get("requester_load") or {}).get("capacity") == 5, shown["take"]


def team_row(api: Api, team_id: str, member: Member) -> dict[str, Any]:
    """The team view's row of one person, as the caller reads it."""
    rows = api.call("reportTeam", query={"team": team_id}).expect(200).json()["rows"]
    return dict(only([row for row in rows if row["member"]["id"] == member.id], f"the team row of {member.name}"))


@contextmanager
def work_profile(member: Member, **profile: Any) -> Iterator[None]:
    """The person sets their own capacity and capabilities for one scenario, and gets the old ones back after it."""

    def put(body: dict[str, Any]) -> None:
        current = member.api.call("getMember", path={"memberId": member.id}).expect(200).json()
        member.api.call(
            "setMemberWork", path={"memberId": member.id}, body={**body, "base_version": current["version"]}
        ).expect(200)

    before = member.api.call("getMember", path={"memberId": member.id}).expect(200).json()
    put(profile)
    try:
        yield
    finally:
        put({"capacity": before["capacity"], "capabilities": list(before.get("capabilities") or [])})


@contextmanager
def away(member: Member, days: int) -> Iterator[dt.date]:
    """The person is away from today for ``days`` more days; the period is removed after the scenario."""
    today = dt.datetime.now(dt.UTC).date()
    until = today + dt.timedelta(days=days)
    period = (
        member.api.call(
            "addAwayPeriod",
            path={"memberId": member.id},
            body={"starts_on": today.isoformat(), "ends_on": until.isoformat(), "note": "Family visit"},
        )
        .expect(201)
        .json()
    )
    try:
        yield until
    finally:
        member.api.call("removeAwayPeriod", path={"memberId": member.id, "awayPeriodId": period["id"]}).expect(200, 204)


def unassigned_unit(acme: Acme, title: str, capability: str) -> dict[str, Any]:
    """A ready document item of Payments that names a capability and has no responsible yet."""
    return dict(
        acme.members["lea"]
        .api.call(
            "createItem",
            body={
                "type": "document",
                "fields": SECTION_FIELDS,
                "title": title,
                "project": acme.project().id,
                "state": "ready",
                "accountable": acme.members["lea"].id,
                "capability": capability,
            },
        )
        .expect(201)
        .json()
    )


@pytest.mark.criteria("AC-298")
def test_a_distribution_by_capability_and_load_is_previewed_before_it_applies(acme: Acme) -> None:
    lea, ana, ben, cara = (acme.members[key] for key in ("lea", "ana", "ben", "cara"))
    plan_id, _ = readout_plan(acme, "Interim readout: staffing", {})
    units = [
        unassigned_unit(acme, "Collect sources", "research"),
        unassigned_unit(acme, "Screen sources", "research"),
        unassigned_unit(acme, "Price the fee model", "code"),
    ]
    lea.api.call(
        "addPlanWork", path={"planId": plan_id}, body={"items": [u["id"] for u in units], "reason": STAFFING}
    ).expect(200)
    # Free capacity 3 for Ana and 1 for Ben, whatever the earlier scenarios left on them.
    ana_open = team_row(lea.api, acme.team_id, ana)["load"]["open"]
    ben_open = team_row(lea.api, acme.team_id, ben)["load"]["open"]

    with (
        work_profile(ana, capacity=ana_open + 3, capabilities=["research"]),
        work_profile(ben, capacity=ben_open + 1, capabilities=["research"]),
        work_profile(cara, capabilities=["code"]),
        away(cara, days=5) as back,
    ):
        preview = lea.api.call("previewDistribution", path={"planId": plan_id}, query={"by": "capability,load"})
        shown = preview.expect(200).json()
        proposals = {u["unit"]["id"]: u for u in shown["units"]}

        collect, screen, price = (proposals[u["id"]] for u in units)
        assert (collect["proposed"]["member"]["id"], collect["why"]) == (ana.id, "has research; free capacity 3")
        assert (screen["proposed"]["member"]["id"], screen["why"]) == (ana.id, "has research; free capacity 2")
        assert (price["proposed"], price["why"]) == (
            None,
            f"No one with code has free capacity: {cara.name} is away until {back.strftime('%b')} {back.day}.",
        )
        for unit in units:  # the preview changed nothing
            assert lea.api.call("getItem", path={"itemId": unit["id"]}).expect(200).json()["assignee"] is None
        ana_inbox = {entry["id"] for entry in ana.api.call("listInbox").expect(200).json()["items"]}

        applied = (
            lea.api.call(
                "applyDistribution",
                path={"planId": plan_id},
                body={
                    "basis": shown["basis"],
                    "changes": [
                        {"unit": u["unit"]["unit"], "responsible": {"member": u["proposed"]["member"]["id"]}}
                        for u in (collect, screen)
                    ],
                    "reason": STAFFING,
                },
            )
            .expect(200)
            .json()
        )

    assert applied["applied"] == 2
    for unit in units[:2]:
        assert lea.api.call("getItem", path={"itemId": unit["id"]}).expect(200).json()["assignee"]["member"]["id"] == (
            ana.id
        )
        moved = only(journal(lea.api, item=unit["id"], type="item.assigned"), f"assignment of {unit['title']}")
        assert (moved["payload"]["via"], moved["payload"]["distribution"]) == (
            "distribution",
            str(decode(applied["distribution"], "dst")),
        )
    assert lea.api.call("getItem", path={"itemId": units[2]["id"]}).expect(200).json()["assignee"] is None
    told = [e for e in ana.api.call("listInbox").expect(200).json()["items"] if e["id"] not in ana_inbox]
    assert len(told) == 1, told  # one inbox entry that lists both steps (R55.5)

    empty, _ = readout_plan(acme, "Interim readout: nothing to staff", {})
    nothing = lea.api.call("previewDistribution", path={"planId": empty}, query={"by": "capability,load"})
    assert (nothing.expect(200).json()["units"], nothing.json()["message"]) == ([], "This plan has no work to assign.")


@pytest.mark.criteria("AC-327")
def test_the_team_view_shows_each_person_with_availability_and_load_the_reader_may_see(acme: Acme) -> None:
    admin, lea, ana, cara = acme.admin, acme.members["lea"], acme.members["ana"], acme.members["cara"]
    before = team_row(lea.api, acme.team_id, ana)["load"]["open"]
    # Ana's own team, with a team-visible project Lea is not in: its work is Ana's load, but not for Lea to see.
    hr = admin.api.call("createTeam", body={"name": "HR survey", "leads": [ana.id]}).expect(201).json()
    hidden = ana.api.call(
        "createProject", body={"key": "acme/hr-survey", "name": "HR survey", "team": hr["id"], "visibility": "team"}
    ).expect(201)
    for project, title in ((hidden.json()["id"], "Survey questions"), (acme.project().id, "Fee table")):
        ana.api.call(
            "createItem",
            body={
                "type": "document",
                "fields": SECTION_FIELDS,
                "title": title,
                "project": project,
                "state": "ready",
                "assignee_member": ana.id,
            },
        ).expect(201)

    with work_profile(ana, capacity=before + 3), away(cara, days=12) as back:
        view = lea.api.call("reportTeam", query={"team": acme.team_id}).expect(200).json()
        own = team_row(ana.api, acme.team_id, ana)

    rows = view["rows"]
    names = [row["member"]["display_name"] for row in rows]
    assert names == sorted(names, key=str.casefold), names  # name order, never by load
    by_id = {row["member"]["id"]: row for row in rows}
    assert by_id[ana.id]["load"] == {**by_id[ana.id]["load"], "open": before + 1, "capacity": before + 3}
    assert own["load"]["open"] == before + 2  # Ana sees her HR survey work; Lea's view leaves it out
    assert (by_id[cara.id]["availability"]["away"], by_id[cara.id]["availability"]["until"]) == (
        True,
        back.isoformat(),
    )
    assert not by_id[ana.id]["availability"]["away"]
    assert all("time" not in key for row in rows for key in (*row, *row["load"]) if key != "remaining_estimate_minutes")
