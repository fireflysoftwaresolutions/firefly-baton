"""Organizations that sign their people in through their own provider, built through baton itself (ADR 0049).

Every scenario gets its own deployment and its organizations: ``baton-server bootstrap`` creates each with its admin's
identity at the deployment provider (the ``operator`` realm); the admin signs in, creates the teams and invites the
others, and each person accepts with a sign-in. Nothing is seeded in the database.

The steps an admin takes on the Sign-in page (add a provider, test it, turn it on, verify a domain, map groups, send
links, require the provider) are the functions below, each through the REST contract.
"""

from __future__ import annotations

import hashlib
import secrets
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import parse_qs, urljoin, urlsplit

import httpx

from baton_protocol.ids import decode
from e2e.harness.api import Api
from e2e.harness.console import CSRF_COOKIES, SESSION_COOKIES, own_browser
from e2e.harness.errors import FeatureMissingError
from e2e.harness.keycloak import Person
from e2e.harness.postgres import BatonDatabase
from e2e.harness.server import ServerSettings, bootstrap
from e2e.org_sign_in.realms import EmulationRealm, provider_sign_in
from e2e.org_sign_in.txt_dns import TxtServer

OrgRole = Literal["admin", "auditor", "member"]
TeamRole = Literal["lead", "member"]
_NOT_SERVED = {404, 405, 501}


@dataclass(frozen=True)
class SignInOutcome:
    """One trip through ``/auth/login``, the provider and ``/auth/callback``."""

    provider_url: str  # where /auth/login sent the browser (the provider's authorization endpoint, with its query)
    landing: str  # where /auth/callback sent the browser (a console path, /sign-in?problem=…, /choose-organization)
    signed_in: bool  # the callback set a console session cookie

    @property
    def problem(self) -> str | None:
        """The ``problem`` slug of a refused sign-in (``/sign-in?problem=provider-required``), else ``None``."""
        parts = urlsplit(self.landing)
        if parts.path != "/sign-in":
            return None
        return parse_qs(parts.query).get("problem", [None])[0]


def routed_to(server_url: str, **login: str) -> str:
    """The provider ``/auth/login`` sends a browser to for these parameters, as an issuer-prefixed URL."""
    with own_browser() as client:
        start = client.get(f"{server_url}/auth/login", params=login)
    _served(start)
    return urljoin(str(start.url), start.headers["location"])


def _served(start: httpx.Response) -> None:
    if start.status_code in _NOT_SERVED:
        raise FeatureMissingError("consoleLogin (GET /auth/login) is not served yet")
    if start.status_code != 302:
        raise AssertionError(f"/auth/login answered {start.status_code}, not a redirect: {start.text[:300]}")


@dataclass
class OrgConsole:
    """One browser at the console: cookies kept the way a browser keeps them on loopback."""

    server_url: str
    client: httpx.Client = field(default_factory=own_browser)

    def sign_in(
        self,
        realm: EmulationRealm,
        person: Person,
        *,
        otp: bool = False,
        rewrite: Callable[[str], str] | None = None,
        **login: str,
    ) -> SignInOutcome:
        """Start at ``/auth/login`` with ``login`` (``organization``, ``login_hint``, ``link``, ``provider``,
        ``step_up``), sign in at ``realm`` as ``person`` (with the OTP form when ``otp``), and follow the callback.

        ``rewrite`` changes the authorization URL before the browser follows it, as an attacker in the middle would
        (another tenant's endpoint, another nonce). The provider must be ``realm``: a sign-in that baton routes
        elsewhere fails here, naming where it went.
        """
        start = self.client.get(f"{self.server_url}/auth/login", params=login)
        _served(start)
        return self.through_provider(
            realm, person, urljoin(str(start.url), start.headers["location"]), otp=otp, rewrite=rewrite
        )

    def through_provider(
        self,
        realm: EmulationRealm,
        person: Person,
        authorization_url: str,
        *,
        otp: bool = False,
        rewrite: Callable[[str], str] | None = None,
    ) -> SignInOutcome:
        """Follow an authorization URL baton answered (a test sign-in, a link) at ``realm``, then the callback."""
        target = rewrite(authorization_url) if rewrite is not None else authorization_url
        if not target.startswith(f"{realm.issuer}/"):
            raise AssertionError(f"baton sent {person.username} to {target.split('?')[0]}, not to {realm.issuer}")
        arrival = provider_sign_in(
            self.client,
            target,
            person,
            stop_at=f"{self.server_url}/auth/callback",
            otp_secret=realm.otp_secret if otp else None,
        )
        landing = self.client.get(arrival.url)
        if landing.status_code not in {302, 303}:
            raise AssertionError(f"/auth/callback answered {landing.status_code}: {landing.text[:300]}")
        names = {cookie.name for cookie in self.client.cookies.jar}
        return SignInOutcome(
            provider_url=target,
            landing=landing.headers.get("location", ""),
            signed_in=any(name in names for name in SESSION_COOKIES)
            and "problem=" not in landing.headers.get("location", ""),
        )

    @property
    def api(self) -> Api:
        cookies = {cookie.name: cookie.value for cookie in self.client.cookies.jar}
        csrf = next((cookies[name] for name in CSRF_COOKIES if name in cookies), None)
        if csrf is None:
            raise AssertionError("this browser holds no console session")
        return Api(self.server_url, csrf=csrf, client=self.client)

    def close(self) -> None:
        self.client.close()


@dataclass
class OrgMember:
    key: str
    person: Person
    console: OrgConsole
    id: str

    @property
    def api(self) -> Api:
        return self.console.api

    @property
    def name(self) -> str:
        return self.person.display_name


@dataclass(frozen=True)
class Invitee:
    """Someone the admin invites: their account at the deployment provider and where they belong."""

    key: str
    username: str
    org_role: OrgRole = "member"
    team: str | None = None
    team_role: TeamRole | None = None


@dataclass
class Organization:
    slug: str
    name: str
    settings: ServerSettings
    operator: EmulationRealm
    admin_key: str
    members: dict[str, OrgMember] = field(default_factory=dict[str, OrgMember])
    teams: dict[str, str] = field(default_factory=dict[str, str])
    # Domains this scenario verified, by name, as addVerifiedDomain answered them.
    domains: dict[str, dict[str, Any]] = field(default_factory=dict[str, dict[str, Any]])

    @property
    def server_url(self) -> str:
        return self.settings.public_url

    @property
    def admin(self) -> OrgMember:
        return self.members[self.admin_key]

    def sign_in(
        self,
        realm: EmulationRealm,
        username: str,
        *,
        route: Literal["organization", "email", "none"] = "none",
        otp: bool = False,
        rewrite: Callable[[str], str] | None = None,
        **login: str,
    ) -> tuple[SignInOutcome, OrgConsole]:
        """A new browser signs ``username`` of ``realm`` in, routed by nothing (the deployment's only organization or
        the person's one membership), by the person's email (``login_hint``) or by this organization's address
        (``organization=<slug>``); answers the outcome and the browser, which holds the console session when there is
        one."""
        console = OrgConsole(self.server_url)
        person = realm.person(username)
        if route == "organization":
            login = {"organization": self.slug, **login}
        elif route == "email":
            login = {"login_hint": person.email, **login}
        return console.sign_in(realm, person, otp=otp, rewrite=rewrite, **login), console

    def team(self, name: str) -> dict[str, Any]:
        return self.admin.api.call("getTeam", path={"teamId": self.teams[name]}).expect(200).json()

    def team_roles(self, name: str) -> dict[str, str]:
        """The team's members by member id, with their roles."""
        return {entry["member"]["id"]: entry["role"] for entry in self.team(name).get("members", [])}

    def member_ids(self) -> set[str]:
        """Every member of the organization, by id, as its admin lists them."""
        found: set[str] = set()
        cursor: str | None = None
        while True:
            page = self.admin.api.call("listMembers", query={"cursor": cursor, "limit": 200}).expect(200).json()
            found |= {str(item["id"]) for item in page["items"]}
            cursor = page.get("next_cursor")
            if cursor is None:
                return found

    def identities(self, key: str) -> list[dict[str, Any]]:
        """The provider identities linked to a member (``listMemberIdentities``)."""
        member = self.members[key]
        answer = self.admin.api.call("listMemberIdentities", path={"memberId": member.id}).expect(200)
        items: list[dict[str, Any]] = answer.json()["items"]
        return items

    def links_of(self, key: str) -> list[tuple[str, str, str, str]]:
        """Which identities reach the member, and how each was linked: ``identities`` without ``last_sign_in_at``,
        which every accepted sign-in through that identity moves (R61.10)."""
        return [(item["id"], item["issuer"], item["subject"], item["linked_via"]) for item in self.identities(key)]


def build_organization(
    settings: ServerSettings,
    operator: EmulationRealm,
    *,
    name: str,
    admin: tuple[str, str],
    teams: tuple[str, ...],
    invitees: tuple[Invitee, ...],
) -> Organization:
    """An organization with its admin, its teams and its invited people, every one signed in once through the
    deployment provider."""
    slug = "-".join(name.lower().split())
    admin_key, admin_username = admin
    bootstrap(
        settings,
        slug=slug,
        name=name,
        admin_issuer=operator.issuer,
        admin_subject=operator.person(admin_username).subject,
        allow_additional=True,
    )
    organization = Organization(slug, name, settings, operator, admin_key)
    organization.members[admin_key] = _signed_in(organization, admin_key, admin_username)
    api = organization.admin.api
    for team in teams:
        organization.teams[team] = api.call("createTeam", body={"name": team}).expect(201).json()["id"]
    for invitee in invitees:
        invitation: dict[str, Any] = {"email": operator.person(invitee.username).email, "org_role": invitee.org_role}
        if invitee.team is not None:
            invitation.update({"team": organization.teams[invitee.team], "team_role": invitee.team_role or "member"})
        api.call("createInvitation", body=invitation).expect(201)
        organization.members[invitee.key] = _signed_in(organization, invitee.key, invitee.username)
    return organization


def _signed_in(organization: Organization, key: str, username: str) -> OrgMember:
    console = OrgConsole(organization.server_url)
    person = organization.operator.person(username)
    # No organization named: an invitation or the admin binding admits the person to the one that holds it.
    outcome = console.sign_in(organization.operator, person)
    if not outcome.signed_in:
        raise AssertionError(f"{username} did not sign in to {organization.slug}: {outcome.landing}")
    member = console.api.call("getMe").expect(200).json()["member"]
    return OrgMember(key, person, console, str(member["id"]))


# -- the admin's steps on the Sign-in page ------------------------------------------------------------------------

REASON = "the end-to-end suite sets up the organization's sign-in"


def add_provider(admin: OrgMember, **settings: Any) -> dict[str, Any]:
    """``createIdentityProvider`` with ``settings`` (kind, name, tenant_id or workspace_domain or issuer, client…)."""
    body = {"reason": REASON, **settings}
    return admin.api.call("createIdentityProvider", body=body).expect(201).json()


def entra_settings(realm: EmulationRealm, *, secret: str | None = None, groups_from: str = "groups") -> dict[str, Any]:
    return {
        "kind": "entra_id",
        "name": "Microsoft Entra ID",
        "tenant_id": realm.name,
        "client_id": realm.client_id,
        "client_secret": secret if secret is not None else realm.client_secret,
        "client_secret_ends_on": "2027-03-01",
        "groups_from": groups_from,
    }


def google_settings(realm: EmulationRealm, domain: str) -> dict[str, Any]:
    return {
        "kind": "google_workspace",
        "name": "Google Workspace",
        "workspace_domain": domain,
        "client_id": realm.client_id,
        "client_secret": realm.client_secret,
        "client_secret_ends_on": None,
        "groups_from": "none",
    }


def oidc_settings(realm: EmulationRealm) -> dict[str, Any]:
    return {
        "kind": "oidc",
        "name": "Acme ID",
        "issuer": realm.issuer,
        "client_id": realm.client_id,
        "client_secret": realm.client_secret,
        "client_secret_ends_on": None,
        "groups_from": "claim",
        "groups_claim": "groups",
    }


def start_test(admin: OrgMember, provider: Mapping[str, Any]) -> dict[str, Any]:
    """``testIdentityProvider``. The contract allows one discovery and key set fetch per provider per minute, so a
    second test within the minute (a wrong secret corrected at once, as AC-373 does) answers 429 with the seconds
    to wait: the admin waits exactly those seconds, once, and tests again."""
    path = {"providerId": str(provider["id"])}
    answer = admin.api.call("testIdentityProvider", path=path)
    if answer.status == 429 and answer.problem == "rate-limited":
        time.sleep(float(answer.json().get("retry_after") or 60) + 0.5)  # the server's own wait, not a guess
        answer = admin.api.call("testIdentityProvider", path=path)
    return answer.expect(201).json()


def provider_test(
    admin: OrgMember, provider: Mapping[str, Any], realm: EmulationRealm, username: str
) -> dict[str, Any]:
    """Test sign-in: the admin's browser signs ``username`` in at ``realm`` through the test's authorization URL;
    answers the test's result as ``getIdentityProviderTest`` reads it."""
    started = start_test(admin, provider)
    if started["state"] == "failed" or started.get("authorization_url") is None:
        return started
    admin.console.through_provider(realm, realm.person(username), str(started["authorization_url"]))
    return (
        admin.api.call(
            "getIdentityProviderTest", path={"providerId": str(provider["id"]), "testId": str(started["id"])}
        )
        .expect(200)
        .json()
    )


def turn_on(
    admin: OrgMember, provider: Mapping[str, Any], reason: str = "Acme signs in with Entra ID"
) -> dict[str, Any]:
    current = admin.api.call("getIdentityProvider", path={"providerId": str(provider["id"])}).expect(200)
    return (
        admin.api.call(
            "enableIdentityProvider",
            path={"providerId": str(provider["id"])},
            body={"reason": reason},
            if_match=current.headers.get("etag"),
        )
        .expect(200)
        .json()
    )


def verify_domain(organization: Organization, dns: TxtServer, domain: str, *, join: bool = False) -> dict[str, Any]:
    """Claim ``domain``, publish the TXT record baton gives in the organization's DNS, and verify it."""
    api = organization.admin.api
    added = api.call("addVerifiedDomain", body={"domain": domain, "join": join, "reason": REASON}).expect(201).json()
    organization.domains[domain] = added
    dns.publish(added["record"]["name"], added["record"]["value"])
    return api.call("verifyDomain", path={"domainId": str(added["id"])}).expect(200).json()


def set_domain_join(organization: Organization, domain: str, *, join: bool) -> dict[str, Any]:
    """Turn "Anyone with a verified email in <domain> joins" on or off."""
    identifier = str(organization.domains[domain]["id"])
    api = organization.admin.api
    settings = api.call("getSignInSettings").expect(200).json()
    current = next(item for item in settings["domains"] if item["id"] == identifier)
    return (
        api.call(
            "updateVerifiedDomain",
            path={"domainId": identifier},
            body={"join": join, "reason": "the end-to-end suite changes who joins by domain"},
            if_match=f'"{current["version"]}"',
        )
        .expect(200)
        .json()
    )


def map_groups(admin: OrgMember, provider: Mapping[str, Any], *mappings: tuple[str, str, str, str]) -> None:
    """``putGroupMappings``: each mapping is (group value, group name, team id, role)."""
    items = [{"group": group, "group_name": name, "team": team, "role": role} for group, name, team, role in mappings]
    current = admin.api.call("listGroupMappings", path={"providerId": str(provider["id"])}).expect(200)
    admin.api.call(
        "putGroupMappings",
        path={"providerId": str(provider["id"])},
        body={"items": items, "reason": REASON},
        if_match=current.headers.get("etag"),
    ).expect(200)


def put_policy(admin: OrgMember, *, required: bool, break_glass: tuple[str, ...] = (), days: int = 7) -> Any:
    """``putSignInPolicy`` as ``admin``; answers the call's ``Answer`` so a scenario reads a refusal too."""
    settings = admin.api.call("getSignInSettings").expect(200)
    return admin.api.call(
        "putSignInPolicy",
        body={
            "required": required,
            "break_glass_admins": list(break_glass),
            "suspend_after_days": days,
            "reason": "the end-to-end suite changes the sign-in policy",
        },
        if_match=settings.headers.get("etag"),
    )


def entra_on(
    organization: Organization, realm: EmulationRealm, dns: TxtServer, *, domain: str = "acme.example"
) -> dict[str, Any]:
    """The organization's Entra ID set up, tested by its admin and turned on, with ``domain`` verified."""
    admin = organization.admin
    provider = add_provider(admin, **entra_settings(realm))
    result = provider_test(admin, provider, realm, admin.person.email)
    if result["state"] != "passed":
        raise AssertionError(f"the test sign-in of {organization.slug}'s Entra ID did not pass: {result}")
    turned_on = turn_on(admin, provider)
    verify_domain(organization, dns, domain)
    return turned_on


def send_links(organization: Organization, *keys: str) -> dict[str, dict[str, Any]]:
    """The admin sends each member a link to move to the provider; answers the links by member key."""
    by_id = {organization.members[key].id: key for key in keys}
    created = (
        organization.admin.api.call(
            "createIdentityLinks", body={"members": list(by_id), "reason": "Acme moves its people to Entra ID"}
        )
        .expect(201)
        .json()
    )
    return {by_id[str(link["member"]["id"])]: link for link in created["items"]}


def follow_link(
    organization: Organization,
    key: str,
    link: Mapping[str, Any],
    realm: EmulationRealm,
    *,
    as_username: str | None = None,
) -> SignInOutcome:
    """The member opens their link, signs in the old way (the deployment provider), then through the provider as
    their account there (``as_username`` names another account: someone else's identity). On success the member's
    browser becomes the console session through the provider."""
    member = organization.members[key]
    console = OrgConsole(organization.server_url)
    old_way = console.sign_in(organization.operator, member.person, link=str(link["id"]))
    if not old_way.signed_in:
        raise AssertionError(f"{key} could not sign in the old way to follow the link: {old_way.landing}")
    started = console.api.call("startMyIdentityLink", path={"linkId": str(link["id"])}).expect(200).json()
    username = as_username or account_of(realm, member.person.email)
    outcome = console.through_provider(realm, realm.person(username), str(started["authorization_url"]))
    if outcome.signed_in:
        organization.members[key] = OrgMember(key, member.person, console, member.id)
    return outcome


def account_of(realm: EmulationRealm, email: str) -> str:
    """The username of the person's own account with ``email`` at ``realm``: the one whose username is the email
    when there is one (a second identity of the tenant may carry the same email, as lea.park@acme.example does)."""
    if email in realm.usernames:
        return email
    found = [name for name in realm.usernames if realm.account(name)["email"] == email]
    if len(found) != 1:
        raise AssertionError(f"realm {realm.name} has {len(found)} accounts with {email}")
    return found[0]


def device_token(console: OrgConsole, *, name: str, platform: str = "linux") -> dict[str, Any]:
    """What ``baton login`` does, approved in ``console``'s session: answers the token answer of pollDeviceToken."""
    anonymous = Api(console.server_url)
    install = hashlib.sha256(secrets.token_bytes(16)).hexdigest()
    code = (
        anonymous.call(
            "requestDeviceCode",
            form={"client_id": "baton-cli", "device_name": name, "platform": platform, "install_id_hash": install},
        )
        .expect(200)
        .json()
    )
    console.api.call("getDeviceApproval", path={"userCode": code["user_code"]}).expect(200)
    console.api.call(
        "approveDevice", body={"user_code": code["user_code"], "approve": True, "device_name": name}
    ).expect(204)
    return (
        anonymous.call(
            "pollDeviceToken",
            form={
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                "device_code": code["device_code"],
                "client_id": "baton-cli",
            },
        )
        .expect(200)
        .json()
    )


HISTORY_REASON = "the end-to-end suite checks how this member joined"


def entries(
    api: Api, *, chain: str | None = None, member: str | None = None, reason: str | None = None
) -> list[dict[str, Any]]:
    """Every journal entry the caller may read, oldest first, following the cursor to the end: listJournalEntries
    answers newest first (R9.6), so the pages are read whole and turned around. A ``member`` filter that names
    another member needs the admin's ``reason`` (D51: the X-Baton-Access-Reason header, 422 reason-required without
    it, journaled as access.member_history_read)."""
    found: list[dict[str, Any]] = []
    cursor: str | None = None
    headers = {"X-Baton-Access-Reason": reason} if reason is not None else None
    while True:
        query = {"chain": chain, "member": member, "cursor": cursor, "limit": 200}
        page = api.call("listJournalEntries", query=query, headers=headers).expect(200).json()
        found.extend(page["items"])
        cursor = page.get("next_cursor")
        if cursor is None:
            return found[::-1]


# -- time a scenario cannot wait for -------------------------------------------------------------------------------
# Windows are days long and follow the database clock, which a scenario cannot advance. These move the times baton
# reads back, computed with the database's own ``now()``, to what the quiet days would have left there.


def quiet_for(database: BatonDatabase, member: OrgMember, *, hours: int) -> None:
    """The member's last accepted sign-in, through every identity they hold (the organization's provider and the
    deployment provider, which counts too while the provider is not required), ``hours`` ago: what that many quiet
    hours leave. ``last_sign_in_at`` is outside history (each sign-in moves it with no entry), so no trigger stops
    it."""
    changed = database.execute(
        "UPDATE baton.member_identities SET last_sign_in_at = now() - make_interval(hours => $2)"
        " WHERE member_id = $1::uuid AND unlinked_at IS NULL AND last_sign_in_at IS NOT NULL",
        str(decode(member.id, "mbr")),
        hours,
    )
    assert changed not in {"UPDATE 0", None}, f"{member.key} holds no identity that signed in: {changed}"


def provider_on_for(database: BatonDatabase, *, days: int) -> None:
    """The deployment's one organization provider that is on was turned on ``days`` ago. ``turned_on_at`` is
    tracked in history, whose row-level security admits only a unit bound to the organization, so the change goes
    in with no trigger (``change_by_hand``): no history row claims a turn on that never happened."""
    database.change_by_hand(
        "UPDATE baton.identity_providers SET turned_on_at = now() - make_interval(days => $1)"
        " WHERE turned_on_at IS NOT NULL",
        days,
    )


PRINCIPAL_CACHE_SECONDS = 2.0  # authentication.py: a resolved token is cached for 2 seconds per replica


def past_the_principal_cache() -> None:
    """Let every token's cached principal expire, so the next call reads the member's window anew. A time the
    server documents, not a guess: within it a token answers as it did, whatever the database says now."""
    time.sleep(PRINCIPAL_CACHE_SECONDS + 0.2)
