"""Decisions asked in an initiative, through the running server on PostgreSQL 17 (AC-135, R37.5, R37.3,
contracts/openapi.yaml ``createDecision``): a decision is asked in a run, a project or an initiative, never in two;
asking in an initiative takes a contributor role in one of its member projects, and its addressee reads one of them;
it is read by its addressee and by whoever reads one of its member projects now; its journal entries go to the
initiative's chain; and the addressee's inbox marks it with the initiative, beside the items marked with their
projects. Taking or withdrawing one refuses a viewer of every member project, as a project's decision refuses a
viewer of its project (``decide``, ``withdrawDecision``).

The organization: Ana and Ben work in Payments and Ledger, the refunds initiative's two member projects, which only
their teams see; Dee views Payments; Cy works in neither.
"""

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx
import pytest

from baton_protocol.ids import decode, encode
from baton_server.identity.domain.tokens import TokenKind
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_console_claim_release import console_headers
from packages.server.tests.integration.test_direct_record import checked
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Member,
    Running,
    add_member,
    application,
    issue,
    organization,
    port,
    start_session,
)
from packages.server.tests.mcp.support import http

pytestmark = pytest.mark.asyncio(loop_scope="module")

ONE_PLACE = "A decision is asked in a run, a project or an initiative."
VIEWS_THE_PROJECTS = "You view this initiative's projects, so you cannot change it."


@dataclass(frozen=True)
class Refunds:
    """The refunds initiative, its member projects and the people around them."""

    initiative: uuid.UUID
    payments: uuid.UUID
    ledger: uuid.UUID
    ben: Member
    cy: Member
    dee: Member


async def team(connection: Any, org: Organization, name: str, roles: dict[uuid.UUID, str]) -> uuid.UUID:
    team_id = uuid.uuid4()
    await connection.execute("INSERT INTO baton.teams (org_id, id, name) VALUES ($1, $2, $3)", org.id, team_id, name)
    for member_id, role in roles.items():
        await connection.execute(
            "INSERT INTO baton.team_members (org_id, team_id, member_id, role) VALUES ($1, $2, $3, $4)",
            org.id,
            team_id,
            member_id,
            role,
        )
    return team_id


async def team_project(connection: Any, org: Organization, name: str, team_id: uuid.UUID) -> uuid.UUID:
    """A project only its team sees."""
    project_id = uuid.uuid4()
    await connection.execute(
        "INSERT INTO baton.projects (org_id, id, key, name, team_id, visibility) VALUES ($1, $2, $3, $4, $5, 'team')",
        org.id,
        project_id,
        f"{org.slug}/{name.lower()}",
        name,
        team_id,
    )
    return project_id


async def refunds(baton: Any, org: Organization) -> Refunds:
    """Ana (a member, no longer the organization's admin) and Ben work in Payments and Ledger; Dee views Payments;
    Cy works in neither. The refunds initiative's member projects are Payments and Ledger."""
    ben, cy, dee = [await add_member(baton, org, name) for name in ("Ben", "Cy", "Dee")]
    ana = org.member_id
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "UPDATE baton.members SET org_role = 'member' WHERE org_id = $1 AND id = $2", org.id, ana
        )
        payments_team = await team(
            connection, org, "Payments", {ana: "member", ben.member_id: "member", dee.member_id: "viewer"}
        )
        ledger_team = await team(connection, org, "Ledger", {ana: "member", ben.member_id: "member"})
        payments = await team_project(connection, org, "Payments", payments_team)
        ledger = await team_project(connection, org, "Ledger", ledger_team)
        initiative = uuid.uuid4()
        await connection.execute(
            "INSERT INTO baton.initiatives (org_id, id, slug, name) VALUES ($1, $2, 'refunds', 'Refunds')",
            org.id,
            initiative,
        )
        for member_project in (payments, ledger):
            await connection.execute(
                "INSERT INTO baton.initiative_projects (org_id, initiative_id, project_id) VALUES ($1, $2, $3)",
                org.id,
                initiative,
                member_project,
            )
    return Refunds(initiative, payments, ledger, ben, cy, dee)


def asked(**place: Any) -> dict[str, Any]:
    """A decision's body, asked where ``place`` says (run, project or initiative), with ``mode`` and ``addressee``
    when given."""
    return {
        "question": "Do we refund the card fee on a partial refund?",
        "options": [{"letter": "A", "text": "Refund it"}, {"letter": "B", "text": "Keep it"}],
        "recommended": "B",
        **place,
    }


def keyed() -> dict[str, str]:
    return {"Idempotency-Key": uuid.uuid4().hex}


async def stored_decisions(baton: Any, org: Organization) -> int:
    async with baton.transaction("baton_app", org.id) as connection:
        return int(await connection.fetchval("SELECT count(*) FROM baton.decisions WHERE org_id = $1", org.id))


def ids(page: dict[str, Any]) -> list[str]:
    return [decision["id"] for decision in page["items"]]


async def test_a_decision_is_asked_in_a_run_a_project_or_an_initiative_and_never_in_two(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """An initiative with a project, or with a run (an unknown one: the place is checked before anything is read),
    answers 422 at /initiative and stores nothing."""
    place = await refunds(baton, organization)
    bens, initiative = await issue(organization, member=place.ben), encode("ini", place.initiative)
    async with http(bens) as rest:
        with_project = await rest.post(
            f"{application.url}/v1/decisions",
            json=asked(initiative=initiative, project=encode("prj", place.payments)),
            headers=keyed(),
        )
        with_run = await rest.post(
            f"{application.url}/v1/decisions",
            json=asked(initiative=initiative, run=encode("run", uuid.uuid4())),
            headers=keyed(),
        )

    for refused in (with_project, with_run):
        problem = checked(refused, "createDecision", 422)
        assert (problem["slug"], problem["detail"]) == ("validation", ONE_PLACE), problem
        assert [error["pointer"] for error in problem["errors"]] == ["/initiative"], problem
    assert await stored_decisions(baton, organization) == 0


async def test_asking_in_an_initiative_takes_a_contributor_role_in_one_of_its_member_projects(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """Cy, who reads no member project, meets the initiative as an unknown one (404); Dee, who views Payments, sees
    it but may not ask in it (403); neither stores a decision."""
    place = await refunds(baton, organization)
    initiative = encode("ini", place.initiative)
    cys, dees, bens = [await issue(organization, member=member) for member in (place.cy, place.dee, place.ben)]
    async with http(cys) as rest:
        unseen = await rest.post(f"{application.url}/v1/decisions", json=asked(initiative=initiative), headers=keyed())
    async with http(dees) as rest:
        viewed = await rest.post(f"{application.url}/v1/decisions", json=asked(initiative=initiative), headers=keyed())
    async with http(bens) as rest:
        unknown = await rest.post(
            f"{application.url}/v1/decisions", json=asked(initiative=encode("ini", uuid.uuid4())), headers=keyed()
        )

    assert checked(unseen, "createDecision", 404)["slug"] == "not-found"
    assert checked(unknown, "createDecision", 404)["slug"] == "not-found"
    assert checked(viewed, "createDecision", 403)["slug"] == "forbidden"
    assert await stored_decisions(baton, organization) == 0


async def test_the_addressee_of_a_decision_asked_in_an_initiative_reads_one_of_its_member_projects(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """Asked of Cy, who reads neither member project, it answers 422 at /addressee and stores nothing; asked of Dee,
    who views Payments, it waits for her."""
    place = await refunds(baton, organization)
    bens, initiative = await issue(organization, member=place.ben), encode("ini", place.initiative)
    async with http(bens) as rest:
        to_cy = await rest.post(
            f"{application.url}/v1/decisions",
            json=asked(initiative=initiative, mode="guided", addressee=encode("mbr", place.cy.member_id)),
            headers=keyed(),
        )
        to_dee = await rest.post(
            f"{application.url}/v1/decisions",
            json=asked(initiative=initiative, mode="guided", addressee=encode("mbr", place.dee.member_id)),
            headers=keyed(),
        )

    problem = checked(to_cy, "createDecision", 422)
    assert (problem["slug"], [error["pointer"] for error in problem["errors"]]) == ("validation", ["/addressee"])
    waiting = checked(to_dee, "createDecision", 201)
    assert (waiting["state"], waiting["addressee"]["id"]) == ("open", encode("mbr", place.dee.member_id))
    assert await stored_decisions(baton, organization) == 1


async def test_one_inbox_across_projects_marks_each_item_with_its_project_or_initiative(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """AC-135: Ana has a mention in Payments, a decision in the refunds initiative and a handoff in Ledger; when she
    opens her inbox, all three are there, newest first, each marked with its project or initiative; the decision
    shows its options and the recommendation, and when Ana answers it, it records her option and Ana."""
    place = await refunds(baton, organization)
    bens, ana, url = await issue(organization, member=place.ben), encode("mbr", organization.member_id), application.url
    async with http(bens) as rest:
        item = checked(
            await rest.post(
                f"{url}/v1/items",
                json={"project": encode("prj", place.payments), "type": "task", "title": "Refund order 1042"},
                headers=keyed(),
            ),
            "createItem",
            201,
        )
        comment = checked(
            await rest.post(
                f"{url}/v1/items/{item['id']}/comments",
                json={"text": "@ana the fee rule decides this one"},
                headers=keyed(),
            ),
            "createComment",
            201,
        )
        decision = checked(
            await rest.post(
                f"{url}/v1/decisions",
                json=asked(initiative=encode("ini", place.initiative), mode="guided", addressee=ana),
                headers=keyed(),
            ),
            "createDecision",
            201,
        )
        handoff = checked(
            await rest.post(
                f"{url}/v1/handoffs",
                json={
                    "receiver": {"kind": "member", "member": ana},
                    "project": encode("prj", place.ledger),
                    "context": {"current_state": "Half of the refunds are in the ledger export."},
                },
                headers=keyed(),
            ),
            "createHandoff",
            201,
        )
    headers = await console_headers(application, organization)
    async with httpx.AsyncClient(base_url=url) as console:
        inbox = checked(await console.get("/v1/inbox", headers=headers), "listInbox", 200)
        shown = checked(await console.get(f"/v1/decisions/{decision['id']}", headers=headers), "getDecision", 200)
        answered = checked(
            await console.post(
                f"/v1/decisions/{decision['id']}:decide",
                json={"chosen": "A", "base_version": shown["version"]},
                headers={**headers, **keyed()},
            ),
            "decide",
            200,
        )

    def project(project_id: uuid.UUID, name: str) -> dict[str, str]:
        return {"id": encode("prj", project_id), "key": f"{organization.slug}/{name}"}

    refunds_mark = {"id": encode("ini", place.initiative), "slug": "refunds", "name": "Refunds"}
    assert [(i["kind"], i["ref"], i["project"], i.get("initiative")) for i in inbox["items"]] == [
        ("handoff", handoff["id"], project(place.ledger, "ledger"), None),
        ("decision", decision["id"], None, refunds_mark),
        ("mention", f"{item['id']}#{comment['id']}", project(place.payments, "payments"), None),
    ]
    assert [(option["letter"], option["text"]) for option in shown["options"]] == [("A", "Refund it"), ("B", "Keep it")]
    assert (shown["recommended"], shown["initiative"], shown["project"], shown["run"]) == (
        "B",
        encode("ini", place.initiative),
        None,
        None,
    )
    assert (answered["state"], answered["chosen"], answered["decided_by"]["id"]) == ("taken", "A", ana)


async def test_a_decision_asked_in_an_initiative_is_journaled_in_the_initiatives_chain_naming_it(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """``decision.opened`` names the initiative and, with the automatic ``decision.taken``, goes to the
    initiative's chain with no project (contracts/events.md)."""
    place = await refunds(baton, organization)
    bens = await issue(organization, member=place.ben)
    async with http(bens) as rest:
        decision = checked(
            await rest.post(
                f"{application.url}/v1/decisions",
                json=asked(initiative=encode("ini", place.initiative)),
                headers=keyed(),
            ),
            "createDecision",
            201,
        )
    async with baton.transaction("baton_app", organization.id) as connection:
        rows = await connection.fetch(
            "SELECT e.type, c.kind, c.initiative_id, e.project_id, e.payload->>'initiative' AS initiative "
            "FROM baton.journal_entries e JOIN baton.journal_chains c ON c.org_id = e.org_id AND c.id = e.chain_id "
            "WHERE e.org_id = $1 AND e.subject_type = 'decision' AND e.subject_id = $2 ORDER BY e.seq",
            organization.id,
            str(decode(decision["id"], "dec")),
        )

    assert [tuple(row) for row in rows] == [
        ("decision.opened", "initiative", place.initiative, None, str(place.initiative)),
        ("decision.taken", "initiative", place.initiative, None, None),
    ]


async def test_a_decision_asked_in_an_initiative_is_read_by_its_addressee_and_the_readers_of_a_member_project(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """Dee, who views Payments, reads and lists it; Cy, who reads no member project, meets it as an unknown one and
    lists none; Ana, its addressee, still reads and lists it after she leaves both member projects."""
    place = await refunds(baton, organization)
    anas = await issue(organization)
    bens, cys, dees = [await issue(organization, member=member) for member in (place.ben, place.cy, place.dee)]
    url = application.url
    async with http(bens) as rest:
        decision = checked(
            await rest.post(
                f"{url}/v1/decisions",
                json=asked(
                    initiative=encode("ini", place.initiative),
                    mode="guided",
                    addressee=encode("mbr", organization.member_id),
                ),
                headers=keyed(),
            ),
            "createDecision",
            201,
        )
    address = f"{url}/v1/decisions/{decision['id']}"
    async with http(dees) as rest:
        dee_reads, dee_lists = await rest.get(address), await rest.get(f"{url}/v1/decisions")
    async with http(cys) as rest:
        cy_reads, cy_lists = await rest.get(address), await rest.get(f"{url}/v1/decisions")
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "DELETE FROM baton.team_members WHERE org_id = $1 AND member_id = $2 AND team_id <> $3",
            organization.id,
            organization.member_id,
            organization.team_id,
        )
    async with http(anas) as rest:
        ana_reads, ana_lists = await rest.get(address), await rest.get(f"{url}/v1/decisions")

    assert checked(dee_reads, "getDecision", 200)["initiative"] == encode("ini", place.initiative)
    assert ids(checked(dee_lists, "listDecisions", 200)) == [decision["id"]]
    assert checked(cy_reads, "getDecision", 404)["slug"] == "not-found"
    assert ids(checked(cy_lists, "listDecisions", 200)) == []
    assert checked(ana_reads, "getDecision", 200)["id"] == decision["id"]
    assert ids(checked(ana_lists, "listDecisions", 200)) == [decision["id"]]


async def test_decisions_of_projects_and_of_an_initiative_list_in_one_order_across_pages(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """Ben's five decisions, asked in Payments, refunds, Ledger, refunds and Payments, list newest first two a page,
    each once, now and as of the moment after the last one."""
    place = await refunds(baton, organization)
    bens, url = await issue(organization, member=place.ben), application.url
    places = [
        {"project": encode("prj", place.payments)},
        {"initiative": encode("ini", place.initiative)},
        {"project": encode("prj", place.ledger)},
        {"initiative": encode("ini", place.initiative)},
        {"project": encode("prj", place.payments)},
    ]
    async with http(bens) as rest:
        made = [
            checked(
                await rest.post(f"{url}/v1/decisions", json=asked(**where), headers=keyed()), "createDecision", 201
            )["id"]
            for where in places
        ]
        position = (await rest.get(f"{url}/v1/decisions")).headers["Baton-Journal-Position"]

        async def paged(**moment: str) -> list[list[str]]:
            pages: list[list[str]] = []
            cursor: str | None = None
            while len(pages) < len(places):
                params = {"limit": "2", **moment, **({"cursor": cursor} if cursor else {})}
                page = checked(await rest.get(f"{url}/v1/decisions", params=params), "listDecisions", 200)
                pages.append(ids(page))
                cursor = page["next_cursor"]
                if cursor is None:
                    break
            return pages

        now, then = await paged(), await paged(as_of=position)

    newest_first = made[::-1]
    assert now == [newest_first[0:2], newest_first[2:4], newest_first[4:]]
    assert then == now


async def test_decisions_of_one_project_that_fill_a_page_point_to_the_next_while_the_initiative_has_none(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """Ben's three decisions, all asked in Payments, list two a page: the first page holds the newest two and a
    cursor to the third, though the refunds initiative he reads has none and none is addressed to him, now and as of
    the moment after the last one."""
    place = await refunds(baton, organization)
    bens, url = await issue(organization, member=place.ben), application.url
    async with http(bens) as rest:
        made = [
            checked(
                await rest.post(
                    f"{url}/v1/decisions", json=asked(project=encode("prj", place.payments)), headers=keyed()
                ),
                "createDecision",
                201,
            )["id"]
            for _ in range(3)
        ]
        position = (await rest.get(f"{url}/v1/decisions")).headers["Baton-Journal-Position"]
        newest_first = made[::-1]
        for moment in ({}, {"as_of": position}):
            first = checked(
                await rest.get(f"{url}/v1/decisions", params={"limit": "2", **moment}), "listDecisions", 200
            )
            assert ids(first) == newest_first[:2]
            assert first["next_cursor"] is not None, moment
            params = {"limit": "2", "cursor": first["next_cursor"], **moment}
            last = checked(await rest.get(f"{url}/v1/decisions", params=params), "listDecisions", 200)
            assert (ids(last), last["next_cursor"]) == (newest_first[2:], None)


async def journaled(baton: Any, org: Organization, decision: dict[str, Any]) -> list[str]:
    """The types of the decision's entries in the initiative's chain, in order."""
    async with baton.transaction("baton_app", org.id) as connection:
        return [
            row["type"]
            for row in await connection.fetch(
                "SELECT e.type FROM baton.journal_entries e "
                "JOIN baton.journal_chains c ON c.org_id = e.org_id AND c.id = e.chain_id "
                "WHERE e.org_id = $1 AND c.kind = 'initiative' AND e.subject_type = 'decision' AND e.subject_id = $2 "
                "ORDER BY e.seq",
                org.id,
                str(decode(decision["id"], "dec")),
            )
        ]


def refused_as_viewer(response: Any, operation_id: str) -> None:
    problem = checked(response, operation_id, 403)
    assert (problem["slug"], problem["role"], problem["detail"]) == ("forbidden", "viewer", VIEWS_THE_PROJECTS)


async def test_a_viewer_of_every_member_project_takes_no_decision_asked_in_an_initiative(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """Dee, who only views Payments, is refused the decision Ben addressed to her, from her own console, and it stays
    open with no ``decision.taken``; Ana, who works in both member projects, takes the one addressed to her."""
    place = await refunds(baton, organization)
    bens, url = await issue(organization, member=place.ben), application.url
    async with http(bens) as rest:
        to_dee, to_ana = [
            checked(
                await rest.post(
                    f"{url}/v1/decisions",
                    json=asked(
                        initiative=encode("ini", place.initiative), mode="guided", addressee=encode("mbr", member)
                    ),
                    headers=keyed(),
                ),
                "createDecision",
                201,
            )
            for member in (place.dee.member_id, organization.member_id)
        ]
    dees = await console_headers(application, dataclasses.replace(organization, member_id=place.dee.member_id))
    anas = await console_headers(application, organization)
    async with httpx.AsyncClient(base_url=url) as console:
        dee_decides = await console.post(
            f"/v1/decisions/{to_dee['id']}:decide",
            json={"chosen": "A", "base_version": to_dee["version"]},
            headers={**dees, **keyed()},
        )
        ana_decides = await console.post(
            f"/v1/decisions/{to_ana['id']}:decide",
            json={"chosen": "A", "base_version": to_ana["version"]},
            headers={**anas, **keyed()},
        )
        still = checked(await console.get(f"/v1/decisions/{to_dee['id']}", headers=dees), "getDecision", 200)

    refused_as_viewer(dee_decides, "decide")
    assert (still["state"], still["chosen"]) == ("open", None)
    assert await journaled(baton, organization, to_dee) == ["decision.opened"]
    assert checked(ana_decides, "decide", 200)["state"] == "taken"
    assert await journaled(baton, organization, to_ana) == ["decision.opened", "decision.taken"]


async def test_an_asking_session_lowered_to_viewer_of_every_member_project_withdraws_no_decision_of_the_initiative(
    application: Running,  # noqa: F811
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    start_session: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """Ben's session asks a decision in the refunds initiative; once Ben only views Payments and Ledger, the same
    session cannot withdraw it and it stays open; Cy, the organization's admin, withdraws it from the console."""
    place = await refunds(baton, organization)
    bens = await issue(organization, member=place.ben)
    session = await start_session(bens, organization)
    bens_session = await issue(organization, kind=TokenKind.SESSION, session_id=session, member=place.ben)
    url = application.url
    async with http(bens_session) as rest:
        decision = checked(
            await rest.post(
                f"{url}/v1/decisions",
                json=asked(
                    initiative=encode("ini", place.initiative),
                    mode="guided",
                    addressee=encode("mbr", organization.member_id),
                ),
                headers=keyed(),
            ),
            "createDecision",
            201,
        )
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "UPDATE baton.team_members SET role = 'viewer' WHERE org_id = $1 AND member_id = $2 AND team_id <> $3",
            organization.id,
            place.ben.member_id,
            organization.team_id,
        )
        await connection.execute(
            "UPDATE baton.members SET org_role = 'admin' WHERE org_id = $1 AND id = $2",
            organization.id,
            place.cy.member_id,
        )
    reason = {"reason": "The fee rule moved to the card team."}
    async with http(bens_session) as rest:
        ben_withdraws = await rest.post(f"{url}/v1/decisions/{decision['id']}:withdraw", json=reason, headers=keyed())
        still = checked(await rest.get(f"{url}/v1/decisions/{decision['id']}"), "getDecision", 200)
    cys = await console_headers(application, dataclasses.replace(organization, member_id=place.cy.member_id))
    async with httpx.AsyncClient(base_url=url) as console:
        cy_withdraws = await console.post(
            f"/v1/decisions/{decision['id']}:withdraw", json=reason, headers={**cys, **keyed()}
        )

    refused_as_viewer(ben_withdraws, "withdrawDecision")
    assert still["state"] == "open"
    assert checked(cy_withdraws, "withdrawDecision", 200)["state"] == "withdrawn"
    assert await journaled(baton, organization, decision) == ["decision.opened", "decision.withdrawn"]
