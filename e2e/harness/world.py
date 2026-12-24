"""Acme, the organization of the requirements' examples, built through baton itself.

Nothing is seeded in the database: the server's ``bootstrap`` command creates the organization with Omar as its admin
subject; Omar signs in to the console and becomes the admin; he creates the Payments team and invites the others;
each person signs in to accept; projects, bindings and policies are set through the API; and every device gets its
token through the device authorization flow approved in its owner's console. This is the world of R20.1: at least
two members (Ana, Ben), three agents (Ana's Claude Code, Ben's Claude Code and Codex) and two devices (``ana-mbp``,
``ben-xps``), plus Lea who leads the team, Ida the auditor and Cara for the lost-device case.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from e2e.harness.api import Api
from e2e.harness.cli import ClientMachine
from e2e.harness.connector_oauth import ChatHost, ConnectorGrant, chat_session, connect_chat_host
from e2e.harness.console import Console, DeviceLogin, Platform, device_login
from e2e.harness.gitrepo import GitRepository
from e2e.harness.hosts import HostKind, SimulatedHost
from e2e.harness.keycloak import Keycloak, Person
from e2e.harness.mcp_client import McpReference, ProtocolVersion, connect
from e2e.harness.server import ServerSettings, bootstrap
from e2e.harness.waiting import eventually

OrgRole = Literal["admin", "auditor", "member"]
TeamRole = Literal["lead", "member"]

PEOPLE: dict[str, tuple[str, str, OrgRole, TeamRole | None]] = {
    # key: display name, email, organization role, role in the Payments team
    "omar": ("Omar Haddad", "omar@acme.example", "admin", None),
    "ana": ("Ana María López", "ana@acme.example", "member", "member"),
    "ben": ("Ben Okafor", "ben@acme.example", "member", "member"),
    "lea": ("Lea Novak", "lea@acme.example", "member", "lead"),
    "ida": ("Ida Novak", "ida@acme.example", "auditor", None),
    "cara": ("Cara Silva", "cara@acme.example", "member", "member"),
}

PROJECTS: dict[str, tuple[str, str, Literal["enforce", "advise"]]] = {
    # key: project name, remote, enforcement
    "acme/payments": ("Payments", "https://github.com/acme/payments.git", "enforce"),
    "acme/ledger": ("Ledger", "https://github.com/acme/ledger.git", "advise"),
}

# A project whose work is a document library, not a repository: the EU fee report of the README's quick start.
DOCUMENT_PROJECTS: dict[str, tuple[str, str]] = {
    # key: project name, the documents source's base URI
    "acme/eu-fee-launch": ("EU fee launch", "https://acme.sharepoint.com/sites/eu-fee/Shared%20Documents"),
}


# The server lets a console session make a privileged write (a team, the organization's settings, a project's policy)
# only within 15 minutes of its sign-in (C-BE-08), and the suite's people stay signed in for all of a suite that runs
# longer. A sign-in older than this is made again, in a new browser, as a person does when the console asks them to,
# so a scenario always starts with at least 5 minutes of the window left.
SIGN_IN_AGAIN_AFTER_SECONDS = 10 * 60


@dataclass
class Member:
    key: str
    person: Person
    console: Console
    id: str

    @property
    def api(self) -> Api:
        """The REST API as this person in the console, signed in again first when the sign-in is getting old.

        The earlier browser stays open: a scenario may still hold an ``Api`` of it, whose session goes on working
        for everything but the privileged writes."""
        if not self.console.signed_in_within(SIGN_IN_AGAIN_AFTER_SECONDS):
            self.console = Console(self.console.server_url, self.person).sign_in()
        return self.console.api

    @property
    def name(self) -> str:
        return self.person.display_name


@dataclass
class Device:
    owner: Member
    login: DeviceLogin
    machine: ClientMachine

    @property
    def name(self) -> str:
        return self.login.name

    def api(self, base_url: str) -> Api:
        return Api(base_url, token=self.login.token)


@dataclass
class Project:
    key: str
    id: str
    remote: str  # the git remote, or a documents source's base URI


@dataclass
class Acme:
    server_url: str
    keycloak: Keycloak
    realm: str
    team_id: str
    members: dict[str, Member] = field(default_factory=dict[str, Member])
    projects: dict[str, Project] = field(default_factory=dict[str, Project])
    hosts: list[SimulatedHost] = field(default_factory=list[SimulatedHost])  # closed with their device (close_hosts)
    # The realm the chat connectors sign in at (e2e/conftest.py, ``connector_realm``).
    connector_realm: str = "baton"

    @property
    def admin(self) -> Member:
        return self.members["omar"]

    def project(self, key: str = "acme/payments") -> Project:
        return self.projects[key]

    def device(self, owner: str, name: str, *, platform: Platform, root: Path, client_url: str | None = None) -> Device:
        """A new device of ``owner``: device login approved in their console, and a client machine using its token.

        The machine keeps the installation id the login registered, as ``baton login`` does: the CLI's replays carry
        its hash, and the server refuses a replay from another installation.
        """
        member = self.members[owner]
        login = device_login(member.console, name=name, platform=platform)
        machine = ClientMachine(root=root, server_url=client_url or self.server_url, device_token=login.token)
        (machine.data_dir / "installation-id").write_text(f"{login.install_id}\n", encoding="utf-8")
        return Device(member, login, machine)

    def checkout(self, device: Device, root: Path, project: str = "acme/payments") -> GitRepository:
        name, email = device.owner.person.display_name, device.owner.person.email
        return GitRepository.create(root, device.machine, remote=self.projects[project].remote, author=(name, email))

    def host(self, kind: HostKind, device: Device, repository: GitRepository) -> SimulatedHost:
        host = SimulatedHost(kind, device.machine, repository.root)
        self.hosts.append(host)
        return host

    def close_hosts(self, device: Device) -> None:
        """The device's agents quit (``SimulatedHost.close``): their sessions end, and their heartbeats with them."""
        for host in [host for host in self.hosts if host.machine is device.machine]:
            host.close()
            self.hosts.remove(host)

    def set_policy(self, project: str, *, reason: str, **changes: Any) -> dict[str, Any]:
        """Change a project's policy as its maintainer (Lea), keeping every other field of the current document."""
        api = self.members["lea"].api
        identifier = self.projects[project].id
        current = api.call("getProjectPolicy", path={"projectId": identifier}).expect(200)
        document = {**current.json()["document"], **changes}
        return (
            api.call(
                "putProjectPolicy",
                path={"projectId": identifier},
                body={"document": document, "base_version": current.json()["version"], "reason": reason},
                if_match=current.headers.get("etag"),
            )
            .expect(200)
            .json()
        )


@dataclass
class Seat:
    """One person at one device, in one checkout of a project."""

    acme: Acme
    device: Device
    checkout: GitRepository

    @property
    def api(self) -> Api:
        """The REST API with this device's token, as the CLI and the hooks call it."""
        return self.device.api(self.acme.server_url)

    def host(self, kind: HostKind) -> SimulatedHost:
        return self.acme.host(kind, self.device, self.checkout)


@dataclass
class DocumentSeat:
    """One person at a chat or Cowork connector, working on a project's documents: no device, no checkout.

    The connector token is the one the person issues in the console for Claude (``createConnectorToken``); the
    agent reaches baton only through ``/mcp``, as Claude Cowork and claude.ai do.
    """

    acme: Acme
    member: Member
    token: str
    token_id: str
    project: Project

    @asynccontextmanager
    async def connector(self, version: ProtocolVersion = "2025-11-25") -> AsyncIterator[McpReference]:
        async with connect(f"{self.acme.server_url}/mcp", version=version, token=self.token) as client:
            yield client


CONNECTOR_SCOPES = ("read", "claims", "work", "handoffs", "inbox")


def document_seat(
    acme: Acme,
    owner: str,
    surface: str,
    project: str = "acme/eu-fee-launch",
    *,
    scopes: tuple[str, ...] = CONNECTOR_SCOPES,
) -> DocumentSeat:
    """``owner``'s Claude connector (``surface`` names it, such as "Claude Cowork"), limited to the document project.

    A tool whose scope the token lacks is refused with HTTP 403 and the step-up challenge, which the MCP client
    reports as an internal error: a scenario that records activities, results or findings adds ``ledger``."""
    member = acme.members[owner]
    chosen = acme.projects[project]
    body = {"name": surface, "scopes": list(scopes), "project_ids": [chosen.id]}
    issued = member.api.call("createConnectorToken", body=body).expect(201).json()
    return DocumentSeat(acme, member, str(issued["token"]), str(issued["token_info"]["id"]), chosen)


@dataclass
class ChatSeat:
    """One person in a chat host (claude.ai, ChatGPT) that signed in to baton's connector through OAuth, as the
    vendor does it (e2e/harness/connector_oauth.py): no device, no checkout, no hook; only ``/mcp``."""

    acme: Acme
    member: Member
    grant: ConnectorGrant

    @property
    def host(self) -> ChatHost:
        return self.grant.host

    @property
    def mcp_url(self) -> str:
        return f"{self.acme.server_url}/mcp"

    @asynccontextmanager
    async def connector(self, version: ProtocolVersion = "2025-11-25") -> AsyncIterator[McpReference]:
        async with chat_session(self.mcp_url, self.grant, version) as client:
            yield client

    def device(self) -> dict[str, Any] | None:
        """The connector device baton made for this client at its first call (R38.6), or None before it."""
        listed = self.member.api.call("listDevices", query={"member": self.member.id}).expect(200).json()["items"]
        found = [one for one in listed if one["kind"] == "connector" and one.get("connector_host") == self.host.key]
        live = [one for one in found if one["status"] == "active"]
        return live[-1] if live else None


def chat_seat(acme: Acme, owner: str, host: ChatHost) -> ChatSeat:
    """``owner`` connects ``host`` to baton: the vendor's discovery, registration, the person's sign-in and consent
    through baton's broker, and the code exchange."""
    member = acme.members[owner]
    grant = connect_chat_host(f"{acme.server_url}/mcp", acme.keycloak, acme.connector_realm, host, member.person)
    return ChatSeat(acme, member, grant)


def disconnect(seat: ChatSeat) -> None:
    """The person removes the connector in the console: its device is revoked, its sessions end and its claims are
    released (R17.4), so the next scenario of the shared world meets none of them."""
    device = seat.device()
    if device is None:
        return
    owner = seat.member.api
    answer = owner.call("revokeDevice", path={"deviceId": device["id"]}, body={"reason": "end of the scenario"})
    if not (answer.status == 409 and answer.problem == "device-revoked"):
        answer.expect(200)

    def ended() -> bool | None:
        listed = owner.call("listSessions", query={"device": device["id"]}).expect(200).json()["items"]
        return True if all(one["state"] == "ended" for one in listed) else None

    eventually(ended, timeout=REVOCATION_SECONDS, what=f"the sessions of {seat.host.client_name}'s connector to end")


# R17.4: a revoked device's sessions end and its claims are released within 5 seconds.
REVOCATION_SECONDS = 5.0

SCENARIO_FILES = {"src/api/users.py": "def refund():\n    return 0\n", "src/a.py": "A = 1\n", "src/b.py": "B = 1\n"}


def seat(acme: Acme, root: Path, owner: str, name: str, platform: Platform, project: str = "acme/payments") -> Seat:
    """A fresh device of ``owner`` with a checkout holding the files the scenarios edit."""
    device = acme.device(owner, name, platform=platform, root=root / name)
    checkout = acme.checkout(device, root / name / "payments", project)
    for path, text in SCENARIO_FILES.items():
        checkout.write(path, text)
    checkout.git("add", "--all")
    checkout.git("commit", "--no-verify", "--message", "chore: the files the scenarios edit")
    return Seat(acme, device, checkout)


def revoke(seat: Seat) -> None:
    """The device's agents quit, then the owner revokes the device: its sessions end and its claims are released
    (R17.4).

    The agents quit first because the revocation alone does not stop their heartbeats: a heartbeat hears of it only
    at its next beat, and the run may be over and its server gone by then, so it retries forever. The sessions end
    within 5 seconds of the revocation, not inside it, so the teardown waits for them: otherwise the next scenario
    meets this one's claims. A revocation that fails, or sessions that outlive the bound, fail this scenario's
    teardown; a device the scenario already revoked (a lost device) is only waited for.
    """
    seat.acme.close_hosts(seat.device)
    owner = seat.device.owner.api
    device = seat.device.login.device_id
    answer = owner.call("revokeDevice", path={"deviceId": device}, body={"reason": "end of the scenario"})
    if not (answer.status == 409 and answer.problem == "device-revoked"):
        answer.expect(200)

    def ended() -> bool | None:
        listed = owner.call("listSessions", query={"device": device}).expect(200).json()["items"]
        return True if all(one["state"] == "ended" for one in listed) else None

    eventually(ended, timeout=REVOCATION_SECONDS, what=f"the sessions of {seat.device.name} to end")


def build_acme(settings: ServerSettings, keycloak: Keycloak, realm: str) -> Acme:
    people = {
        key: keycloak.create_person(realm, Person(key, display, email))
        for key, (display, email, _, _) in PEOPLE.items()
    }
    bootstrap(
        settings, slug="acme", name="Acme", admin_issuer=keycloak.issuer(realm), admin_subject=people["omar"].subject
    )
    server_url = settings.public_url

    omar_console = Console(server_url, people["omar"]).sign_in()
    admin = omar_console.api
    team = admin.call("createTeam", body={"name": "Payments"}).expect(201).json()
    acme = Acme(server_url, keycloak, realm, team["id"])
    acme.members["omar"] = Member("omar", people["omar"], omar_console, _member_id(admin))

    for key, (_, email, org_role, team_role) in PEOPLE.items():
        if key == "omar":
            continue
        invitation: dict[str, Any] = {"email": email, "org_role": org_role}
        if team_role is not None:
            invitation.update({"team": team["id"], "team_role": team_role})
        admin.call("createInvitation", body=invitation).expect(201)
        console = Console(server_url, people[key]).sign_in()
        acme.members[key] = Member(key, people[key], console, _member_id(console.api))

    lead = acme.members["lea"].api
    for key, (name, remote, enforcement) in PROJECTS.items():
        project = lead.call("createProject", body={"key": key, "name": name, "team": team["id"]}).expect(201).json()
        lead.call("bindSource", path={"projectId": project["id"]}, body={"url": remote, "kind": "git"}).expect(201)
        acme.projects[key] = Project(key, project["id"], remote)
        acme.set_policy(key, reason=f"the end-to-end suite runs {key} in {enforcement} mode", enforcement=enforcement)
    for key, (name, library) in DOCUMENT_PROJECTS.items():
        project = lead.call("createProject", body={"key": key, "name": name, "team": team["id"]}).expect(201).json()
        lead.call(
            "bindSource",
            path={"projectId": project["id"]},
            body={"url": library, "kind": "documents", "provider": "sharepoint"},
        ).expect(201)
        acme.projects[key] = Project(key, project["id"], library)
    return acme


def _member_id(api: Api) -> str:
    return str(api.call("getMe").expect(200).json()["member"]["id"])
