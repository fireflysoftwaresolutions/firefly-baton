"""The reports and a project's note as of a past moment on PostgreSQL 17 through the running server (ADR 0036, R51):
each answers what was true at a journal position, with the position and its commit time in the headers; who may read
is decided now.

The example is a pricing study: after the moment read, a field survey project is registered, the study's session
posts its status and writes its log line, a task goes to Now, and an initiative joins the two projects.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable
from typing import Any

import pytest

from baton_protocol.ids import encode
from baton_server.execution.application.sessions import SessionService, SessionStartRequest
from baton_server.execution.domain.sessions import PartKind, WorkPlace
from baton_server.identity.application.authentication import Authenticator
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_item_as_of import outsider
from packages.server.tests.integration.test_live_as_of import session_in_project
from packages.server.tests.mcp.conftest import (  # noqa: F401 - the running server's fixtures
    Running,
    add_member,
    application,
    issue,
    organization,
    port,
)
from packages.server.tests.mcp.support import http, path_claim
from packages.server.tests.mcp.test_reports import join_team

pytestmark = pytest.mark.asyncio(loop_scope="module")


async def sent(rest: Any, url: str, body: dict[str, Any]) -> dict[str, Any]:
    answer = await rest.post(url, json=body, headers={"Idempotency-Key": uuid.uuid4().hex})
    assert answer.status_code in (200, 201), (url, answer.status_code, answer.text[:300])
    return dict(answer.json())


async def item_in(rest: Any, url: str, project: str, title: str, *events: str) -> str:
    """A task of the project taken through ``events`` (``start``, ``done``); answers its human id."""
    item = await sent(rest, f"{url}/v1/items", {"type": "task", "title": title, "project": project})
    for event in events:
        await moved(rest, url, item["id"], event)
    return str(item["id"])


async def moved(rest: Any, url: str, human_id: str, event: str) -> None:
    await sent(rest, f"{url}/v1/items/{human_id}/transitions", {"event": event})


def rows_of(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {row["project"]["key"]: row for row in report["projects"]}


async def test_the_overview_reads_projects_statuses_log_lines_counts_and_initiatives_as_they_were(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
) -> None:
    token = await issue(organization)
    url, study = application.url, encode("prj", organization.project_id)
    overview = f"{url}/v1/reports/overview"
    field_key = f"{organization.slug}/field-survey"
    async with http(token) as rest:
        moment = (await rest.get(overview)).headers["Baton-Journal-Position"]
        field = await sent(
            rest,
            f"{url}/v1/projects",
            {"key": field_key, "name": "Field survey", "team": encode("team", organization.team_id)},
        )
        session = await session_in_project(application, token, organization)
        await sent(rest, f"{url}/v1/sessions/{session}/status", {"text": "- **Done:** the interview guide"})
        await sent(rest, f"{url}/v1/session-log", {"project": study, "outcome": "coded eight interviews"})
        await sent(
            rest,
            f"{url}/v1/items",
            {"type": "task", "title": "Code the last interviews", "project": study, "bucket": "now"},
        )
        initiative = await sent(
            rest,
            f"{url}/v1/initiatives",
            {"slug": f"pricing-{uuid.uuid4().hex[:6]}", "name": "Pricing review", "projects": [study, field["id"]]},
        )
        now = await rest.get(overview)
        then = await rest.get(overview, params={"as_of": moment})
    assert (now.status_code, then.status_code) == (200, 200), then.text
    assert then.headers["Baton-Journal-Position"] == moment
    assert then.headers.get("Baton-As-Of")
    current, past = rows_of(now.json()), rows_of(then.json())
    study_key = next(key for key, row in current.items() if row["project"]["id"] == study)
    assert field_key in current
    assert field_key not in past
    assert current[study_key]["latest_status"]["text"]["text"] == "- **Done:** the interview guide"
    assert past[study_key]["latest_status"] is None
    assert current[study_key]["last_session"]["outcome"]["text"] == "coded eight interviews"
    assert past[study_key]["last_session"] is None
    assert (current[study_key]["now_count"], past[study_key]["now_count"]) == (1, 0)
    assert initiative["id"] in [i["initiative"] for i in now.json()["initiatives"]]
    assert then.json()["initiatives"] == []


async def test_the_standup_reads_what_happened_in_its_window_up_to_the_moment(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    await join_team(baton, organization)
    token = await issue(organization)
    ben = await add_member(baton, organization, "Ben Ortiz")
    url, study = application.url, encode("prj", organization.project_id)
    standup = f"{url}/v1/reports/standup"
    window = {"since": (dt.datetime.now(dt.UTC) - dt.timedelta(hours=1)).isoformat(), "project": study}
    async with http(token) as rest:
        session = await session_in_project(application, token, organization)
        guide = await item_in(rest, url, study, "Write the interview guide", "start")
        moment = (await rest.get(standup, params=window)).headers["Baton-Journal-Position"]
        await moved(rest, url, guide, "done")
        coding = await item_in(rest, url, study, "Code the interviews", "start")
        result = await sent(
            rest,
            f"{url}/v1/results",
            {
                "kind": "dataset_version",
                "details": {
                    "dataset": {"namespace": "postgres://db.example:5432", "name": "survey.public.answers"},
                    "tool": "lakefs",
                    "tool_ref": "main@1a2b3c",
                    "row_count": 412,
                    "schema_digest": "a" * 64,
                },
                "project": study,
            },
        )
        handoff = await sent(
            rest,
            f"{url}/v1/handoffs",
            {
                "receiver": {"kind": "member", "member": encode("mbr", ben.member_id)},
                "project": study,
                "context": {"current_state": "The guide is done.", "next_steps": "Code the interviews."},
            },
        )
        await sent(rest, f"{url}/v1/session-log", {"project": study, "outcome": "finished the guide"})
        now = await rest.get(standup, params=window)
        then = await rest.get(standup, params={**window, "as_of": moment})
    assert (now.status_code, then.status_code) == (200, 200), then.text
    assert then.headers["Baton-Journal-Position"] == moment
    assert session
    current = {key: now.json()["entries"][0][key] for key in ("closed", "started", "results", "handoffs")}
    past = {key: then.json()["entries"][0][key] for key in ("closed", "started", "results", "handoffs")}
    assert current == {
        "closed": [guide],
        "started": [coding, guide],  # newest transition first
        "results": [result["id"]],
        "handoffs": [handoff["id"]],
    }
    assert past == {"closed": [], "started": [guide], "results": [], "handoffs": []}
    assert [line["outcome"]["text"] for line in now.json()["entries"][0]["session_lines"]] == ["finished the guide"]
    assert then.json()["entries"][0]["session_lines"] == []


async def test_the_standup_names_its_items_as_they_were_for_a_reader_who_may_read_them_now(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """The interview guide is renamed after the moment: the standup as of the moment names it as it was, the present
    one as it is, with the dataset version Ana records and her handoff of the guide to Ben, named by the guide. Ben
    could read the study then; once he leaves its team and the study is shown to its team only, his standup as of
    the same moment has no key for the guide, since who may read is decided now."""
    await join_team(baton, organization)
    token = await issue(organization)
    ben = await add_member(baton, organization, "Ben Ortiz")
    bens = await issue(organization, member=ben)
    url, study = application.url, encode("prj", organization.project_id)
    standup = f"{url}/v1/reports/standup"
    window = {"since": (dt.datetime.now(dt.UTC) - dt.timedelta(hours=1)).isoformat()}
    async with http(token) as rest:
        guide = await item_in(rest, url, study, "Write the interview guide", "start")
        moment = (await rest.get(standup, params=window)).headers["Baton-Journal-Position"]
        current = await rest.get(f"{url}/v1/items/{guide}")
        renamed = await rest.patch(
            f"{url}/v1/items/{guide}",
            json={"title": "Write the field guide", "reason": "The guide now covers field visits"},
            headers={"Idempotency-Key": uuid.uuid4().hex, "If-Match": current.headers["ETag"]},
        )
        assert renamed.status_code == 200, renamed.text
        answers = await sent(
            rest,
            f"{url}/v1/results",
            {
                "kind": "dataset_version",
                "details": {
                    "dataset": {"namespace": "postgres://db.example:5432", "name": "survey.public.answers"},
                    "tool": "lakefs",
                    "tool_ref": "main@1a2b3c",
                    "row_count": 412,
                    "schema_digest": "a" * 64,
                },
                "project": study,
            },
        )
        handoff = await sent(
            rest,
            f"{url}/v1/handoffs",
            {
                "receiver": {"kind": "member", "member": encode("mbr", ben.member_id)},
                "project": study,
                "items": [guide],
                "context": {"current_state": "The guide is drafted.", "next_steps": "Pilot it with two people."},
            },
        )
        now = (await rest.get(standup, params=window)).json()["titles"]
        then = (await rest.get(standup, params={**window, "as_of": moment})).json()["titles"]
    async with http(bens) as rest:
        bens_before = (await rest.get(standup, params={**window, "as_of": moment})).json()["titles"]
    async with baton.transaction("baton_app", organization.id) as connection:
        await connection.execute(
            "DELETE FROM team_members WHERE org_id = $1 AND member_id = $2", organization.id, ben.member_id
        )
        await connection.execute("UPDATE projects SET visibility = 'team' WHERE id = $1", organization.project_id)
    async with http(bens) as rest:
        bens_after = await rest.get(standup, params={**window, "as_of": moment})

    assert (now[guide]["title"], then[guide]["title"]) == ("Write the field guide", "Write the interview guide")
    assert now[answers["id"]] == {"kind": "result", "title": "survey.public.answers", "result_kind": "dataset_version"}
    assert {key: now[handoff["id"]][key] for key in ("kind", "title", "handoff_state", "receiver_team")} == {
        "kind": "handoff",
        "title": "Write the field guide",
        "handoff_state": "proposed",
        "receiver_team": None,
    }
    assert (now[handoff["id"]]["sender"]["id"], now[handoff["id"]]["receiver"]["id"]) == (
        encode("mbr", organization.member_id),
        encode("mbr", ben.member_id),
    )
    assert (then[guide]["kind"], then[guide]["item_state"]) == ("item", "in_progress")
    assert bens_before[guide]["title"] == "Write the interview guide"
    assert bens_after.status_code == 200, bens_after.text
    assert guide not in bens_after.json()["titles"]


async def test_the_project_report_reads_its_items_and_window_as_they_were(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    await join_team(baton, organization)
    token = await issue(organization)
    url, study = application.url, encode("prj", organization.project_id)
    report = f"{url}/v1/reports/project"
    scope = {"project": study, "days": 7}
    async with http(token) as rest:
        guide = await item_in(rest, url, study, "Write the interview guide", "start")
        moment = (await rest.get(report, params=scope)).headers["Baton-Journal-Position"]
        await moved(rest, url, guide, "done")
        coding = await item_in(rest, url, study, "Code the interviews", "start")
        now = await rest.get(report, params=scope)
        then = await rest.get(report, params={**scope, "as_of": moment})
    assert (now.status_code, then.status_code) == (200, 200), then.text
    assert then.headers["Baton-Journal-Position"] == moment
    assert (now.json()["done"], now.json()["in_progress"]) == ([guide], [coding])
    assert (then.json()["done"], then.json()["in_progress"]) == ([], [guide])


async def test_an_initiatives_report_reads_its_risks_as_they_were_and_not_before_it_existed(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
) -> None:
    token = await issue(organization)
    url, study = application.url, encode("prj", organization.project_id)
    report = f"{url}/v1/reports/project"
    async with http(token) as rest:
        before = (await rest.get(report, params={"project": study, "days": 7})).headers["Baton-Journal-Position"]
        initiative = await sent(
            rest,
            f"{url}/v1/initiatives",
            {"slug": f"pricing-{uuid.uuid4().hex[:6]}", "name": "Pricing review", "projects": [study]},
        )
        scope = {"initiative": initiative["id"], "days": 7}
        moment = (await rest.get(report, params=scope)).headers["Baton-Journal-Position"]
        risk = await sent(
            rest,
            f"{url}/v1/initiatives/{initiative['id']}/risks",
            {"title": "Stores refuse visits", "likelihood": "medium", "impact": "high"},
        )
        now = await rest.get(report, params=scope)
        then = await rest.get(report, params={**scope, "as_of": moment})
        not_yet = await rest.get(report, params={**scope, "as_of": before})
    assert (now.status_code, then.status_code) == (200, 200), then.text
    assert ([r["id"] for r in now.json()["risks"]], then.json()["risks"]) == ([risk["id"]], [])
    assert not_yet.status_code == 404, not_yet.text
    assert "did_not_exist_as_of" in not_yet.json()


async def test_a_projects_reports_as_of_a_moment_before_it_existed_answer_that_it_did_not_exist_then(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
) -> None:
    """The field survey is registered after the moment: its project report, standup and who's working, as of the
    moment, answer 404 with the moment's commit time instead of an empty report; read now, they answer."""
    token = await issue(organization)
    url = application.url
    since = (dt.datetime.now(dt.UTC) - dt.timedelta(hours=1)).isoformat()
    async with http(token) as rest:
        moment = (await rest.get(f"{url}/v1/reports/overview")).headers["Baton-Journal-Position"]
        field = await sent(
            rest,
            f"{url}/v1/projects",
            {
                "key": f"{organization.slug}/field-survey",
                "name": "Field survey",
                "team": encode("team", organization.team_id),
            },
        )
        reads = {
            "project": (f"{url}/v1/reports/project", {"project": field["id"], "days": 7}),
            "standup": (f"{url}/v1/reports/standup", {"project": field["id"], "since": since}),
            "who": (f"{url}/v1/reports/who", {"project": field["id"]}),
        }
        then = {name: await rest.get(path, params={**query, "as_of": moment}) for name, (path, query) in reads.items()}
        now = {name: await rest.get(path, params=query) for name, (path, query) in reads.items()}
    assert {name: answer.status_code for name, answer in now.items()} == {"project": 200, "standup": 200, "who": 200}
    assert {name: answer.status_code for name, answer in then.items()} == {"project": 404, "standup": 404, "who": 404}
    assert all("did_not_exist_as_of" in answer.json() for answer in then.values()), [a.text for a in then.values()]


async def test_a_hidden_or_unknown_projects_reports_as_of_a_moment_answer_the_plain_not_found(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """Who may see a project is decided now, before anything about its past: a person outside the team reads the
    project report, the standup and who's working as of a moment, for the team's field survey registered after it and
    for an id no project has, and each answers the plain 404, never ``did_not_exist_as_of``, so the reader learns
    nothing of whether a project hidden from them existed then."""
    token = await issue(organization)
    stranger = await issue(organization, member=await outsider(baton, organization))
    url = application.url
    since = (dt.datetime.now(dt.UTC) - dt.timedelta(hours=1)).isoformat()
    async with http(token) as rest:
        moment = (await rest.get(f"{url}/v1/reports/overview")).headers["Baton-Journal-Position"]
        field = await sent(
            rest,
            f"{url}/v1/projects",
            {
                "key": f"{organization.slug}/field-survey",
                "name": "Field survey",
                "team": encode("team", organization.team_id),
                "visibility": "team",
            },
        )
    answers = {}
    async with http(stranger) as rest:
        for project in (field["id"], encode("prj", uuid.uuid4())):
            reads = {
                "project": (f"{url}/v1/reports/project", {"project": project, "days": 7}),
                "standup": (f"{url}/v1/reports/standup", {"project": project, "since": since}),
                "who": (f"{url}/v1/reports/who", {"project": project}),
            }
            for name, (path, query) in reads.items():
                answers[name, project] = await rest.get(path, params={**query, "as_of": moment})
    assert {key: answer.status_code for key, answer in answers.items()} == dict.fromkeys(answers, 404)
    assert [key for key, answer in answers.items() if "did_not_exist_as_of" in answer.json()] == []
    assert {answer.json()["slug"] for answer in answers.values()} == {"not-found"}


async def session_at(running: Running, token: str, org: Organization, folder: str) -> str:
    """A Claude Code session of the token's person in the study's project, working in a folder of its source."""
    principal = await running.bean(Authenticator).authenticate_bearer(token, "req-note-as-of")
    place = WorkPlace(source_id=org.source_id, part_kind=PartKind.FOLDER, part_label=folder)
    request = SessionStartRequest(
        host_kind="claude-code", host_session_id=uuid.uuid4().hex, project_id=org.project_id, place=place
    )
    sessions = running.bean(SessionService)
    begun = await running.in_unit(org.id, principal.member_id, lambda: sessions.start(principal, request))
    return encode("ses", begun.session.id)


async def test_the_note_reads_its_sections_and_generated_facts_as_they_were(
    application: Running,  # noqa: F811 - the fixtures imported above
    organization: Organization,  # noqa: F811
    issue: Callable[..., Any],  # noqa: F811
    baton: Any,
) -> None:
    """AC-489 (in part: no count after a close): A note's generated part comes from the records."""
    await join_team(baton, organization)
    token = await issue(organization)
    url, study = application.url, encode("prj", organization.project_id)
    note, section = f"{url}/v1/projects/{study}/note", f"{url}/v1/projects/{study}/note/sections/current_state"
    async with http(token) as rest:
        written = await rest.put(
            section,
            json={"text": "Eight interviews to code.", "reason": "The state after the first round."},
            headers={"Idempotency-Key": uuid.uuid4().hex},
        )
        assert written.status_code in (200, 201), written.text
        moment = (await rest.get(note)).headers["Baton-Journal-Position"]
        revised = await rest.put(
            section,
            json={"text": "Four interviews left.", "reason": "Coding went faster.", "base_version": 1},
            headers={"Idempotency-Key": uuid.uuid4().hex},
        )
        assert revised.status_code == 200, revised.text
        await sent(
            rest, f"{url}/v1/items", {"type": "task", "title": "Code the rest", "project": study, "bucket": "now"}
        )
        coding = await sent(rest, f"{url}/v1/items", {"type": "task", "title": "Write the codebook", "project": study})
        await sent(rest, f"{url}/v1/items/{coding['id']}/transitions", {"event": "start", "branch": "survey/codebook"})
        session = await session_at(application, token, organization, "interviews")
        await sent(rest, f"{url}/v1/claims", path_claim(organization, "interviews/**", session=session))
        await sent(
            rest,
            f"{url}/v1/results",
            {
                "kind": "commit",
                "details": {"repository": encode("src", organization.source_id), "sha": "c" * 40, "branch": "main"},
                "project": study,
            },
        )
        field = await sent(
            rest,
            f"{url}/v1/projects",
            {
                "key": f"{organization.slug}/field-survey",
                "name": "Field survey",
                "team": encode("team", organization.team_id),
            },
        )
        now = await rest.get(note)
        then = await rest.get(note, params={"as_of": moment})
        not_yet = await rest.get(f"{url}/v1/projects/{field['id']}/note", params={"as_of": moment})
    assert (now.status_code, then.status_code) == (200, 200), then.text
    assert then.headers["Baton-Journal-Position"] == moment
    assert not_yet.status_code == 404, not_yet.text
    assert "did_not_exist_as_of" in not_yet.json()
    texts = {
        name: {s["section"]: s["text"]["text"] for s in answer.json()["sections"]}
        for name, answer in (("now", now), ("then", then))
    }
    assert texts["now"]["current_state"] == "Four interviews left."
    assert texts["then"]["current_state"] == "Eight interviews to code."
    generated = {name: answer.json()["generated"] for name, answer in (("now", now), ("then", then))}
    facts = ("open_items", "now_items", "live_sessions", "active_claims", "branches", "latest_commits")
    assert {fact: generated["now"][fact] for fact in facts} == {
        "open_items": 2,
        "now_items": 2,  # a started item goes to Now
        "live_sessions": 1,
        "active_claims": 2,  # the session's claim and the started item's lock
        "branches": ["survey/codebook"],
        "latest_commits": ["c" * 40],
    }
    assert {fact: generated["then"][fact] for fact in facts} == {
        "open_items": 0,
        "now_items": 0,
        "live_sessions": 0,
        "active_claims": 0,
        "branches": [],
        "latest_commits": [],
    }
    assert [place["part"]["label"] for place in generated["now"]["places"]] == ["interviews"]
    assert generated["then"]["places"] == []
