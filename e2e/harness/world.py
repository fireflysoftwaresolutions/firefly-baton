"""Acme, the organization of the requirements' examples, built through baton itself.

Nothing is seeded in the database: the server's ``bootstrap`` command creates the organization with Omar as its admin
subject; Omar signs in to the console and becomes the admin; he creates the Payments team and invites the others;
each person signs in to accept; projects, bindings and policies are set through the API; and every device gets its
token through the device authorization flow approved in its owner's console. This is the world of R20.1: at least
two members (Ana, Ben), three agents (Ana's Claude Code, Ben's Claude Code and Codex) and two devices (``ana-mbp``,
``ben-xps``), plus Lea who leads the team, Ida the auditor and Cara for the lost-device case.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from e2e.harness.api import Api
from e2e.harness.cli import ClientMachine
from e2e.harness.console import Console, DeviceLogin, Platform, device_login
from e2e.harness.gitrepo import GitRepository
from e2e.harness.hosts import HostKind, SimulatedHost
from e2e.harness.keycloak import Keycloak, Person
from e2e.harness.server import ServerSettings, bootstrap

OrgRole = Literal["admin", "auditor", "member"]
TeamRole = Literal["lead", "member"]

PEOPLE: dict[str, tuple[str, str, OrgRole, TeamRole | None]] = {
    # key: display name, email, organization role, role in the Payments team
    "omar": ("Omar Haddad", "omar@acme.example", "admin", None),
    "ana": ("Ana María López", "ana@acme.example", "member", "member"),
    "ben": ("Ben Okafor", "ben@acme.example", "member", "member"),
    "lea": ("Lea Novak", "lea@acme.example", "member", "lead"),
    "ida": ("Ida Berg", "ida@acme.example", "auditor", None),
    "cara": ("Cara Silva", "cara@acme.example", "member", "member"),
}

PROJECTS: dict[str, tuple[str, str, Literal["enforce", "advise"]]] = {
    # key: project name, remote, enforcement
    "acme/payments": ("Payments", "https://github.com/acme/payments.git", "enforce"),
    "acme/ledger": ("Ledger", "https://github.com/acme/ledger.git", "advise"),
}


@dataclass
class Member:
    key: str
    person: Person
    console: Console
    id: str

    @property
    def api(self) -> Api:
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
    remote: str


@dataclass
class Acme:
    server_url: str
    keycloak: Keycloak
    realm: str
    team_id: str
    members: dict[str, Member] = field(default_factory=dict[str, Member])
    projects: dict[str, Project] = field(default_factory=dict[str, Project])

    @property
    def admin(self) -> Member:
        return self.members["omar"]

    def project(self, key: str = "acme/payments") -> Project:
        return self.projects[key]

    def device(self, owner: str, name: str, *, platform: Platform, root: Path, client_url: str | None = None) -> Device:
        """A new device of ``owner``: device login approved in their console, and a client machine using its token."""
        member = self.members[owner]
        login = device_login(member.console, name=name, platform=platform)
        machine = ClientMachine(root=root, server_url=client_url or self.server_url, device_token=login.token)
        return Device(member, login, machine)

    def checkout(self, device: Device, root: Path, project: str = "acme/payments") -> GitRepository:
        name, email = device.owner.person.display_name, device.owner.person.email
        return GitRepository.create(root, device.machine, remote=self.projects[project].remote, author=(name, email))

    def host(self, kind: HostKind, device: Device, repository: GitRepository) -> SimulatedHost:
        return SimulatedHost(kind, device.machine, repository.root)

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
    """The owner revokes the device: its sessions end and its claims are released (R17.4)."""
    seat.device.owner.api.call(
        "revokeDevice", path={"deviceId": seat.device.login.device_id}, body={"reason": "end of the scenario"}
    )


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
    return acme


def _member_id(api: Api) -> str:
    return str(api.call("getMe").expect(200).json()["member"]["id"])
