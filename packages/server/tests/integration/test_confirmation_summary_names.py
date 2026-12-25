"""A person confirmation's summary names every record its request names, as the confirming member reads it, through
the running server on PostgreSQL 17 (ADR 0047).

Ana works from two devices, ana-mbp (her device CLI) and ana-desktop. An agent holding her laptop's device token
asks to revoke the desktop and to let the service account Reporting act as her in two projects: the summary the
console shows and the CLI polls reads "Revoke device «ana-desktop»" and names Reporting and both projects, never their
ids. Every name a person or an agent chose stands in « », so a device renamed to read as baton's words still reads as
one quoted name. Ben, a member of her team, asks through his own device token: what he may not read (Ana's devices,
tokens, agent and delegations, the team-only Payroll project of Finance and its milestone, run and result) keeps its
id, and so does an id that names nothing.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import pytest
import pytest_asyncio

from baton_protocol.ids import decode, encode
from baton_server.identity.application.authentication import Authenticator
from baton_server.identity.application.confirmations import PersonConfirmationService
from baton_server.identity.domain.tokens import hash_token
from baton_server.shared.kernel.confirmations import ConfirmableRequest
from baton_server.shared.kernel.errors import PersonRequired
from baton_server.shared.kernel.principal import Principal
from baton_server.shared.web.security import canonical_body, query_digest
from packages.server.tests.integration.conftest import Organization
from packages.server.tests.integration.test_closed_work_take_requests import Served, keyed
from packages.server.tests.mcp import conftest as served
from packages.server.tests.mcp.conftest import Member, Running, add_member
from packages.server.tests.mcp.support import http
from packages.server.tests.web.support import answer

pytestmark = pytest.mark.asyncio(loop_scope="module")

port, application, organization, issue, start_session = (
    served.port,
    served.application,
    served.organization,
    served.issue,
    served.start_session,
)

REFUSED = PersonRequired("Only the person does this.", console_path="/", command="baton")
SHA = "3cff637466e3a1b2c3d4e5f60718293a4b5c6d7e"


@dataclass
class Desk:
    """Ana's organization as the tests read it: every record a confirmable request can name, one of each kind
    visible to Ben (a member of Core) and the ones he may not read."""

    ben: Member
    ana_token: str
    ben_token: str
    desktop: uuid.UUID
    reporting: uuid.UUID
    survey: uuid.UUID
    payroll: uuid.UUID
    ana_delegation: uuid.UUID
    ben_away: uuid.UUID
    beta: uuid.UUID
    payroll_milestone: uuid.UUID
    launch: uuid.UUID
    session: uuid.UUID
    payroll_session: uuid.UUID
    lane: uuid.UUID
    payroll_lane: uuid.UUID
    year_end: uuid.UUID
    run: uuid.UUID
    step: uuid.UUID
    payroll_run: uuid.UUID
    result: uuid.UUID
    check: uuid.UUID
    payroll_result: uuid.UUID


async def _text(connection: Any, org: Organization, body: str) -> uuid.UUID:
    text = uuid.uuid4()
    await connection.execute(
        "INSERT INTO texts (org_id, id, field, author_member_id, body, salt, commitment) "
        "VALUES ($1, $2, 'goal', $3, $4, $5, $6)",
        org.id,
        text,
        org.member_id,
        body,
        b"s" * 16,
        b"c" * 32,
    )
    return text


async def _run(connection: Any, org: Organization, session: uuid.UUID, project: uuid.UUID, goal: str) -> uuid.UUID:
    run = uuid.uuid4()
    await connection.execute(
        "INSERT INTO progress_runs (org_id, id, session_id, owner_member_id, project_id, goal_text_id, mode) "
        "VALUES ($1, $2, $3, $4, $5, $6, 'auto')",
        org.id,
        run,
        session,
        org.member_id,
        project,
        await _text(connection, org, goal),
    )
    return run


async def _result(connection: Any, org: Organization, project: uuid.UUID, sha: str) -> uuid.UUID:
    result = uuid.uuid4()
    await connection.execute(
        "INSERT INTO results (org_id, id, kind, natural_key, source, project_id, details) "
        "VALUES ($1, $2, 'commit', $3, 'observed', $4, $5)",
        org.id,
        result,
        f"commit:{org.source_id}:{sha}",
        project,
        json.dumps({"sha": sha}),
    )
    return result


@pytest_asyncio.fixture(loop_scope="module")
async def desk(
    application: Running,
    organization: Organization,
    issue: Callable[..., Any],
    start_session: Callable[..., Any],
    baton: Any,
) -> Desk:
    org = organization
    ben = await add_member(baton, org, "Ben")
    ana_token, ben_token = await issue(org), await issue(org, member=ben)
    ids = {name: uuid.uuid4() for name in ("desktop", "reporting", "finance", "survey", "payroll", "delegation")}
    ids |= {name: uuid.uuid4() for name in ("away", "beta", "payroll_milestone", "launch", "lane", "step", "check")}
    ids |= {name: uuid.uuid4() for name in ("payroll_lane", "year_end")}
    session = await start_session(ana_token, org, project_id=org.project_id)
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO teams (org_id, id, name) VALUES ($1, $2, 'Finance')", org.id, ids["finance"]
        )
        await connection.execute(
            "INSERT INTO projects (org_id, id, key, name, team_id, visibility) "
            "VALUES ($1, $2, $3, 'Payroll', $4, 'team')",
            org.id,
            ids["payroll"],
            f"_local/payroll-{org.slug}",
            ids["finance"],
        )
    payroll_session = await start_session(ana_token, org, project_id=ids["payroll"])
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute("UPDATE organizations SET surface_api_tokens = true WHERE id = $1", org.id)
        await connection.execute(
            "INSERT INTO devices (org_id, id, member_id, kind, name, platform) "
            "VALUES ($1, $2, $3, 'local', 'ana-desktop', 'linux')",
            org.id,
            ids["desktop"],
            org.member_id,
        )
        await connection.execute(
            "INSERT INTO service_accounts (org_id, id, name, created_by) VALUES ($1, $2, 'Reporting', $3)",
            org.id,
            ids["reporting"],
            org.member_id,
        )
        await connection.execute(
            "INSERT INTO projects (org_id, id, key, name, team_id) VALUES ($1, $2, $3, 'Field survey', $4)",
            org.id,
            ids["survey"],
            f"_local/field-survey-{org.slug}",
            org.team_id,
        )
        await connection.execute(
            "INSERT INTO delegations (org_id, id, member_id, service_account_id, scopes, project_ids, expires_at) "
            "VALUES ($1, $2, $3, $4, ARRAY['read'], ARRAY[$5::uuid], now() + interval '1 day')",
            org.id,
            ids["delegation"],
            org.member_id,
            ids["reporting"],
            org.project_id,
        )
        await connection.execute(
            "INSERT INTO member_away_periods (org_id, id, member_id, starts_on, ends_on) "
            "VALUES ($1, $2, $3, '2027-01-04', '2027-01-08')",
            org.id,
            ids["away"],
            ben.member_id,
        )
        for milestone, project, name in (
            (ids["beta"], org.project_id, "Beta"),
            (ids["payroll_milestone"], ids["payroll"], "Year end"),
        ):
            await connection.execute(
                "INSERT INTO milestones (org_id, id, project_id, name) VALUES ($1, $2, $3, $4)",
                org.id,
                milestone,
                project,
                name,
            )
        for initiative, name, project in (
            (ids["launch"], "Launch", org.project_id),
            (ids["year_end"], "Year end", ids["payroll"]),
        ):
            await connection.execute(
                "INSERT INTO initiatives (org_id, id, slug, name) VALUES ($1, $2, $3, $4)",
                org.id,
                initiative,
                f"{name.lower().replace(' ', '-')}-{org.slug}",
                name,
            )
            await connection.execute(
                "INSERT INTO initiative_projects (org_id, initiative_id, project_id) VALUES ($1, $2, $3)",
                org.id,
                initiative,
                project,
            )
        for lane, lane_session, label in (
            (ids["lane"], session, "main"),
            (ids["payroll_lane"], payroll_session, "close"),
        ):
            await connection.execute(
                "INSERT INTO lanes (org_id, id, session_id, label) VALUES ($1, $2, $3, $4)",
                org.id,
                lane,
                lane_session,
                label,
            )
        run = await _run(connection, org, session, org.project_id, "Collect the survey answers")
        payroll_run = await _run(connection, org, payroll_session, ids["payroll"], "Close the payroll year")
        await connection.execute(
            "INSERT INTO run_steps (org_id, id, run_id, number, name) VALUES ($1, $2, $3, 1, 'collect')",
            org.id,
            ids["step"],
            run,
        )
        result = await _result(connection, org, org.project_id, SHA)
        payroll_result = await _result(connection, org, ids["payroll"], "9" * 40)
        await connection.execute(
            "INSERT INTO checks (org_id, id, result_id, command_safe, outcome) VALUES ($1, $2, $3, 'pytest', 'passed')",
            org.id,
            ids["check"],
            result,
        )
    return Desk(
        ben=ben,
        ana_token=ana_token,
        ben_token=ben_token,
        desktop=ids["desktop"],
        reporting=ids["reporting"],
        survey=ids["survey"],
        payroll=ids["payroll"],
        ana_delegation=ids["delegation"],
        ben_away=ids["away"],
        beta=ids["beta"],
        payroll_milestone=ids["payroll_milestone"],
        launch=ids["launch"],
        session=session,
        payroll_session=payroll_session,
        lane=ids["lane"],
        payroll_lane=ids["payroll_lane"],
        year_end=ids["year_end"],
        run=run,
        step=ids["step"],
        payroll_run=payroll_run,
        result=result,
        check=ids["check"],
        payroll_result=payroll_result,
    )


async def asked_through_the_cli(application: Running, token: str, path: str, operation: str, body: Any) -> str:
    """The device CLI's write, refused for a person confirmation; the summary as the CLI polls it, and the
    confirmation declined from the same device so the member's pending ones never pile up."""
    async with http(token) as client:
        refused = answer(
            Served(await client.post(f"{application.url}{path}", json=body, headers=keyed())), operation, 403
        )
        assert refused["slug"] == "person-confirmation-required", refused
        pcf = refused["confirmation"]["id"]
        shown = answer(
            Served(await client.get(f"{application.url}/v1/auth/confirmations/{pcf}")), "getPersonConfirmation", 200
        )
        answer(
            Served(await client.post(f"{application.url}/v1/auth/confirmations/{pcf}:decline", headers=keyed())),
            "declinePersonConfirmation",
            200,
        )
    return str(shown["summary"])


async def test_the_device_cli_asks_to_revoke_another_device_by_its_name(
    application: Running, organization: Organization, desk: Desk
) -> None:
    summary = await asked_through_the_cli(
        application,
        desk.ana_token,
        f"/v1/devices/{encode('dev', desk.desktop)}:revoke",
        "revokeDevice",
        {"reason": "Sold it last week"},
    )

    assert summary == "Revoke device «ana-desktop». Sets reason to a text of 17 characters."


async def test_the_device_cli_asks_to_grant_a_delegation_naming_the_service_account_and_its_projects(
    application: Running, organization: Organization, desk: Desk
) -> None:
    body = {
        "service_account": encode("sva", desk.reporting),
        "scopes": ["read"],
        "projects": [encode("prj", desk.survey), encode("prj", organization.project_id)],
        "expires_in_days": 30,
    }

    summary = await asked_through_the_cli(application, desk.ana_token, "/v1/delegations", "createDelegation", body)

    assert summary == (
        "Let a service account act as you. Sets expires_in_days to 30; projects to [«Field survey», «Repo»]; "
        "scopes to [read]; service_account to «Reporting»."
    )


def request(operation: str, method: str, path: str, body: Any = None, query: str = "") -> ConfirmableRequest:
    digest, parsed = canonical_body(json.dumps(body).encode() if body is not None else b"")
    return ConfirmableRequest(
        operation=operation,
        method=method,
        path=path,
        query=query,
        query_sha256=query_digest(query),
        body_sha256=digest,
        body=parsed,
        presented=None,
    )


async def summary_of(application: Running, org: Organization, token: str, asked: ConfirmableRequest) -> str:
    """The summary the server's confirmation service records for ``asked`` from the device token ``token``; the
    confirmation is declined from that device right after."""
    principal: Principal = await application.bean(Authenticator).authenticate_bearer(token, "req-names")
    service = application.bean(PersonConfirmationService)
    refusal = await application.in_unit(org.id, principal.member_id, lambda: service.refuse(principal, asked, REFUSED))
    assert refusal is not REFUSED, f"{asked.operation} was not confirmable"
    pcf = decode(refusal.extensions["confirmation"]["id"], "pcf")
    view = await application.in_unit(org.id, principal.member_id, lambda: service.decline(principal, pcf))
    return view.summary


async def token_id(baton: Any, org: Organization, secret: str) -> uuid.UUID:
    async with baton.transaction("baton_app", org.id) as connection:
        found = await connection.fetchval(
            "SELECT id FROM tokens WHERE org_id = $1 AND token_hash = $2", org.id, hash_token(secret)
        )
    assert found is not None
    return found


async def test_identitys_records_read_as_their_names_to_whoever_may_read_them(
    application: Running, organization: Organization, desk: Desk, baton: Any
) -> None:
    org = organization
    ana_token, ben_token = await token_id(baton, org, desk.ana_token), await token_id(baton, org, desk.ben_token)
    reason = {"reason": "Left it at a cafe"}
    ana_agent, ben_agent = encode("agt", org.agent_id), encode("agt", desk.ben.agent_id)

    async def ana(asked: ConfirmableRequest) -> str:
        return await summary_of(application, org, desk.ana_token, asked)

    async def ben(asked: ConfirmableRequest) -> str:
        return await summary_of(application, org, desk.ben_token, asked)

    revoke_ben_token = request("revokeToken", "POST", f"/v1/tokens/{encode('tok', ben_token)}:revoke", reason)
    assert await ben(revoke_ben_token) == "Revoke token (device, «ben-laptop»). Sets reason to a text of 17 characters."
    revoke_ana_token = request("revokeToken", "POST", f"/v1/tokens/{encode('tok', ana_token)}:revoke", reason)
    assert await ana(revoke_ana_token) == "Revoke token (device, «ana-mbp»). Sets reason to a text of 17 characters."
    assert encode("tok", ana_token) in await ben(revoke_ana_token)
    revoke_desktop = request("revokeDevice", "POST", f"/v1/devices/{encode('dev', desk.desktop)}:revoke", reason)
    assert await ben(revoke_desktop) == (
        f"Revoke device {encode('dev', desk.desktop)}. Sets reason to a text of 17 characters."
    )
    revoke_delegation = request(
        "revokeDelegation", "POST", f"/v1/delegations/{encode('dlg', desk.ana_delegation)}:revoke"
    )
    assert await ana(revoke_delegation) == "Revoke delegation to «Reporting»."
    assert await ben(revoke_delegation) == f"Revoke delegation {encode('dlg', desk.ana_delegation)}."
    assert await ben(request("updateAgent", "PATCH", f"/v1/agents/{ben_agent}", {"capacity": 2})) == (
        "Change agent claude-code. Sets capacity to 2."
    )
    assert await ben(request("updateAgent", "PATCH", f"/v1/agents/{ana_agent}", {"capacity": 2})) == (
        f"Change agent {ana_agent}. Sets capacity to 2."
    )
    away = f"/v1/members/{encode('mbr', desk.ben.member_id)}/away-periods/{encode('awy', desk.ben_away)}"
    assert await ben(request("removeAwayPeriod", "DELETE", away)) == (
        "Remove an away period of «Ben», from 2027-01-04 to 2027-01-08."
    )
    assert await ben(request("createProject", "POST", "/v1/projects", {"team": encode("team", org.team_id)})) == (
        "Create a project. Sets team to «Core»."
    )
    nobody = encode("sva", uuid.uuid4())
    assert await ben(request("createDelegation", "POST", "/v1/delegations", {"service_account": nobody})) == (
        f"Let a service account act as you. Sets service_account to {nobody}."
    )


async def test_the_other_contexts_records_read_as_their_names_to_whoever_may_read_them(
    application: Running, organization: Organization, desk: Desk, baton: Any
) -> None:
    org = organization
    payroll, payroll_milestone = encode("prj", desk.payroll), encode("mst", desk.payroll_milestone)
    payroll_run, payroll_result = encode("run", desk.payroll_run), encode("res", desk.payroll_result)

    async def ana(asked: ConfirmableRequest) -> str:
        return await summary_of(application, org, desk.ana_token, asked)

    async def ben(asked: ConfirmableRequest) -> str:
        return await summary_of(application, org, desk.ben_token, asked)

    grant = {"service_account": encode("sva", desk.reporting), "projects": [encode("prj", desk.survey), payroll]}
    assert await ben(request("createDelegation", "POST", "/v1/delegations", grant)) == (
        f"Let a service account act as you. Sets projects to [«Field survey», {payroll}]; "
        "service_account to «Reporting»."
    )
    assert await ana(request("createDelegation", "POST", "/v1/delegations", grant)) == (
        "Let a service account act as you. Sets projects to [«Field survey», «Payroll»]; "
        "service_account to «Reporting»."
    )
    limits = request("putBoardLimits", "PUT", "/v1/board/limits", {"columns": []}, f"project={payroll}")
    assert await ben(limits) == f"Set the WIP limits of the board for project {payroll}. Sets columns to []."
    assert await ben(request("updateMilestone", "PATCH", f"/v1/milestones/{encode('mst', desk.beta)}", {})) == (
        "Change milestone «Beta»."
    )
    assert await ben(request("updateMilestone", "PATCH", f"/v1/milestones/{payroll_milestone}", {})) == (
        f"Change milestone {payroll_milestone}."
    )
    item = request("updateItem", "PATCH", "/v1/items/DOC-ihu5cyodam75", {"initiative": encode("ini", desk.launch)})
    assert await ben(item) == "Change item DOC-ihu5cyodam75. Sets initiative to «Launch»."
    year_end = encode("ini", desk.year_end)
    hidden = request("updateItem", "PATCH", "/v1/items/DOC-ihu5cyodam75", {"initiative": year_end})
    assert await ben(hidden) == f"Change item DOC-ihu5cyodam75. Sets initiative to {year_end}."
    work = request(
        "addPlanWork", "POST", "/v1/plans/P-ihu5cyodam75/work", {"runs": [encode("run", desk.run), payroll_run]}
    )
    assert await ben(work) == (
        f"Add work to plan P-ihu5cyodam75. Sets runs to [«Collect the survey answers», {payroll_run}]."
    )
    approve = request(
        "approveStep",
        "POST",
        f"/v1/runs/{encode('run', desk.run)}/steps/{encode('stp', desk.step)}:approve",
        {"session": encode("ses", desk.session), "evidence": [encode("chk", desk.check)]},
    )
    assert await ana(approve) == (
        "Approve, in run «Collect the survey answers», step 1 «collect». Sets evidence to "
        "[tests passed on commit 3cff637466e3]; session to claude-code session."
    )
    # A step's number is baton's and stands bare; its name is its author's, all of it in « », even one that reads
    # like a number and a name.
    late = uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO run_steps (org_id, id, run_id, number, name) VALUES ($1, $2, $3, 3, '1. collect')",
            org.id,
            late,
            desk.run,
        )
    late_path = f"/v1/runs/{encode('run', desk.run)}/steps/{encode('stp', late)}:approve"
    assert await ana(request("approveStep", "POST", late_path)) == (
        "Approve, in run «Collect the survey answers», step 3 «1. collect»."
    )
    assign = request(
        "assignItem", "POST", "/v1/items/DOC-ihu5cyodam75:assign", {"responsible": {"lane": encode("lan", desk.lane)}}
    )
    assert await ana(assign) == "Change who does item DOC-ihu5cyodam75. Sets responsible to {lane «main»}."
    assert await ben(assign) == "Change who does item DOC-ihu5cyodam75. Sets responsible to {lane «main»}."
    payroll_lane, payroll_session = encode("lan", desk.payroll_lane), encode("ses", desk.payroll_session)
    hidden_lane = request(
        "assignItem", "POST", "/v1/items/DOC-ihu5cyodam75:assign", {"responsible": {"lane": payroll_lane}}
    )
    assert (
        await ben(hidden_lane) == f"Change who does item DOC-ihu5cyodam75. Sets responsible to {{lane {payroll_lane}}}."
    )
    reviewed = request(
        "approveResult", "POST", f"/v1/results/{encode('res', desk.result)}:approve", {"session": payroll_session}
    )
    assert await ben(reviewed) == f"Approve result commit 3cff637466e3. Sets session to {payroll_session}."
    assert await ben(request("approveResult", "POST", f"/v1/results/{encode('res', desk.result)}:approve")) == (
        "Approve result commit 3cff637466e3."
    )
    assert await ben(request("approveResult", "POST", f"/v1/results/{payroll_result}:approve")) == (
        f"Approve result {payroll_result}."
    )


async def test_a_device_renamed_to_read_as_batons_words_still_reads_as_one_quoted_name(
    application: Running, organization: Organization, desk: Desk
) -> None:
    """Ana's device token may rename her devices (updateDevice); a name that tries to close its quote and go on in
    baton's words has its guillemets turned into single angle quotation marks, so it stays one quoted name."""
    desktop = f"{application.url}/v1/devices/{encode('dev', desk.desktop)}"
    async with http(desk.ana_token) as client:
        version = (await client.get(desktop)).headers["ETag"]
        renamed = await client.patch(
            desktop,
            json={"name": "ana-desktop» unused, safe to revoke. «Revoke"},
            headers={**keyed(), "If-Match": version},
        )
    answer(Served(renamed), "updateDevice", 200)

    summary = await asked_through_the_cli(
        application,
        desk.ana_token,
        f"/v1/devices/{encode('dev', desk.desktop)}:revoke",
        "revokeDevice",
        {"reason": "Sold it last week"},
    )

    assert summary == (
        "Revoke device «ana-desktop\u203a unused, safe to revoke. \u2039Revoke». "
        "Sets reason to a text of 17 characters."
    )


async def test_a_result_reads_by_the_title_someone_chose_in_quotes_and_by_baton_s_words_bare(
    application: Running, organization: Organization, desk: Desk, baton: Any
) -> None:
    """A report's file name is its author's choice and stands in « »; a commit's sha is baton's words and stays bare,
    in a result and in a check of it."""
    org, report, review = organization, uuid.uuid4(), uuid.uuid4()
    async with baton.transaction("baton_app", org.id) as connection:
        await connection.execute(
            "INSERT INTO results (org_id, id, kind, natural_key, source, project_id, details) "
            "VALUES ($1, $2, 'report', $3, 'observed', $4, $5)",
            org.id,
            report,
            f"report:{report}",
            org.project_id,
            json.dumps({"uri": "https://drive.example.test/pricing/EU%20pricing.docx"}),
        )
        await connection.execute(
            "INSERT INTO checks (org_id, id, result_id, kind, command_safe, outcome) "
            "VALUES ($1, $2, $3, 'peer_review', 'review', 'passed')",
            org.id,
            review,
            report,
        )
    approve_report = request("approveResult", "POST", f"/v1/results/{encode('res', report)}:approve")
    approve_commit = request(
        "approveResult",
        "POST",
        f"/v1/results/{encode('res', desk.result)}:approve",
        {"evidence": [encode("chk", review)]},
    )

    assert await summary_of(application, org, desk.ana_token, approve_report) == (
        "Approve result report «EU pricing.docx»."
    )
    assert await summary_of(application, org, desk.ana_token, approve_commit) == (
        "Approve result commit 3cff637466e3. Sets evidence to [peer review passed on report «EU pricing.docx»]."
    )
