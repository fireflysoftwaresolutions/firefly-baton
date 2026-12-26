"""Apply again the revocations a restore lost (ADR 0037, the backups threat; docs/operations/runbooks/restore.md).

A restore to a moment before the end of the WAL archive brings back what was revoked after that moment: tokens revoked
or rotated (compromised ones too) work again, revoked devices and delegations come back, members deactivated after it
are active again, a role lowered after it is back, and the revocation watermark of an OAuth connector client (C-SE-04)
is back at its earlier moment. ``deploy/postgres/revocations.sql`` lists them, with ids only, from a database that
still holds the later journal (the replaced one, or a copy of it restored to the end of the archive), one JSON line
each::

    {"kind": "token", "org": "…", "id": "…", "seq": 1042, "recorded_at": "…", "reason": "compromised"}
    {"kind": "device", "org": "…", "id": "…", "seq": 1043, "recorded_at": "…", "lost": true}
    {"kind": "delegation", "org": "…", "id": "…", "seq": 1044, "recorded_at": "…"}
    {"kind": "member", "org": "…", "id": "…", "seq": 1045, "recorded_at": "…", "successor": "…"}
    {"kind": "role", "org": "…", "id": "…", "seq": 1046, "recorded_at": "…", "org_role": "member"}
    {"kind": "provider", "org": "…", "id": "…", "seq": 1047, "recorded_at": "…", "removed": false}
    {"kind": "identity_link", "org": "…", "id": "…", "seq": 1048, "recorded_at": "…"}
    {"kind": "domain", "org": "…", "id": "…", "seq": 1049, "recorded_at": "…"}
    {"kind": "service_account", "org": "…", "id": "…", "seq": 1050, "recorded_at": "…"}
    {"kind": "legal_hold", "org": "…", "id": "<the organization>", "seq": 1051, "recorded_at": "…", "legal_hold": true}
    {"kind": "watermark", "org": "…", "member": "…", "client": "…", "not_before": "…"}
    {"kind": "grant", "org": "…", "id": "<the project>", "seq": 12, "recorded_at": "…", "member": "…",
     "project_role": "viewer", "receiver": "…"}
    {"kind": "team", "org": "…", "id": "<the team>", "seq": 1052, "recorded_at": "…", "member": "…",
     "team_role": null, "receiver": "…"}

and ``baton-server revocations reapply <file>`` (``identity/adapters/revocations_command.py``) hands them to
``RevocationReapplication``, which applies each in a unit of its own as ``system``, then ends every console session
(sign-outs are never journaled). A sign-in provider turned off or removed, an identity link revoked, a verified domain
removed and a service account disabled are applied again as their services do; nothing is ever turned on or raised.
A legal hold set or released after the restored moment is applied again too, before the erasures of the next step of
the runbook look at it. Without a database that holds the later journal, ``--all-tokens`` revokes every token
instead. Running it twice is safe: a revocation applied already answers ``already revoked``, and an admin who still
holds the open notice of a line left as it is (``still required``, ``last lead``) is not told it again.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum

from pyfly.container import service
from pyfly.logging import get_logger

from baton_protocol.canonical import format_time
from baton_protocol.ids import encode
from baton_server.identity.application.accounts import revoked_events
from baton_server.identity.application.authentication import Authenticator, _in_unit
from baton_server.identity.application.connector_revocations import oauth_client_of
from baton_server.identity.application.people import MemberService
from baton_server.identity.application.ports import (
    AccessRestored,
    ConnectorRevocationStore,
    ConsoleSessionStore,
    DelegationRepository,
    DeviceRepository,
    IdentityLinkRepository,
    MemberNotices,
    MemberRepository,
    OpenNotices,
    OrganizationRepository,
    RestoredGrants,
    ServiceAccountRepository,
    TokenRevocationNotifier,
    TokenStore,
    VerifiedDomainRepository,
)
from baton_server.identity.application.sign_in_settings import SignInSettingsService, TurnedOffAfterRestore
from baton_server.identity.application.teams import TeamService
from baton_server.identity.domain.events import DeviceRevoked
from baton_server.identity.domain.teams import TeamRole
from baton_server.identity.domain.tokens import RevocationReason, Token
from baton_server.journal.application.api import Journal
from baton_server.shared.kernel.attribution import Attribution
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.events import ChainRef, EntryDraft
from baton_server.shared.kernel.facts import FactPublisher
from baton_server.shared.kernel.pagination import PageRequest
from baton_server.shared.kernel.principal import OrgRole, ProjectRole
from baton_server.shared.kernel.transactions import TransactionSettings
from baton_server.shared.persistence.retryable import retry_transient, sqlstate

CLIENT_ID_MAX = 200
REQUEST_ID = "revocation-reapply"
PAGE = 200
WATERMARK_KIND = "connector_watermark_set"
"""``operation.reported`` of a watermark a restore set again, or set to now for ``--all-tokens``; target the client."""
CONSOLE_KIND = "console_sessions_ended"
"""``operation.reported`` of the console sessions a restore ended in an organization."""
ROLE_RANK = {OrgRole.MEMBER: 0, OrgRole.AUDITOR: 1, OrgRole.ADMIN: 2}
"""A role ranks above another when it can do more: an admin above an auditor, who reads all, above a member."""
NO_SUCCESSOR_NOTICE = (
    "a member was deactivated again after a restore, with no successor: their open work (items, claims and runs) "
    "stays with them until you hand it to another member."
)
REQUIRED_NOTICE = (
    "A sign-in provider was turned off after the moment a restore went back to, but the organization requires it, "
    "so it stays on: check the organization's sign-in settings."
)
HOLD_REASONS = {
    True: "the legal hold was set after the restored moment and is set again after the restore",
    False: "the legal hold was released after the restored moment and is released again after the restore",
}
"""The fixed text of a legal hold applied again, followed by the replaced database's entry it applies: the reason the
admin gave went with that database."""
RELEASED_NOTICE = (
    "A restore released the organization's legal hold again, as journal entry {seq} of the replaced database, "
    "recorded {recorded}, left it: the erasures applied again next can remove members it kept. If the hold must "
    "stay, set it again in the organization's settings."
)
"""Told to every active admin when a release is applied again, so a release nobody expected is seen before erasures."""
GRANT_NO_RECEIVER_NOTICE = (
    "A restore removed or lowered a member's rights on project {project} again, and nobody the restored database "
    "holds can take their open work there: it stays with them until you hand it to another member."
)
TEAM_NO_RECEIVER_NOTICE = (
    "A restore removed a member from team {team} again, or made them its viewer, and nobody the restored database "
    "holds can take their open work in its projects: it stays with them until you hand it to another member."
)
LAST_LEAD_NOTICE = (
    "A restore would remove member {member} from this team again, or lower their role, but they are its only lead "
    "in the restored database: make another person a lead, then change their role again."
)

_log = get_logger(__name__)


class RevocationKind(StrEnum):
    TOKEN = "token"  # noqa: S105 - a kind of line of the list, not a secret
    DEVICE = "device"
    DELEGATION = "delegation"
    MEMBER = "member"
    ROLE = "role"
    PROVIDER = "provider"
    IDENTITY_LINK = "identity_link"
    DOMAIN = "domain"
    SERVICE_ACCOUNT = "service_account"
    LEGAL_HOLD = "legal_hold"
    WATERMARK = "watermark"
    GRANT = "grant"
    TEAM = "team"


@dataclass(frozen=True, slots=True)
class ListedRevocation:
    """One line of the list: its kind, organization and subject (the token, device, delegation, member, provider,
    identity link, domain or service account; for a legal hold, the organization; for a watermark, its member), its
    place in the organization's chain and when it was recorded (a watermark has no entry: ``seq`` is None and ``at`` is
    its moment), and what the kind needs: the token's reason, whether the device was lost, the successor the member's
    deactivation named, the role a role change set, whether the provider was removed, whether the legal hold was set,
    the watermark's client. A grant (subject: the project) or a team membership (subject: the team) names its member,
    the role the later journal left (None: removed) and who took the member's open work then (``receiver_id``, None
    when nothing was handed over)."""

    kind: RevocationKind
    org_id: uuid.UUID
    subject_id: uuid.UUID
    seq: int | None
    at: dt.datetime
    reason: RevocationReason | None = None
    lost: bool = False
    successor_id: uuid.UUID | None = None
    org_role: OrgRole | None = None
    removed: bool = False
    legal_hold: bool | None = None
    client_id: str | None = None
    member_id: uuid.UUID | None = None
    project_role: ProjectRole | None = None
    team_role: TeamRole | None = None
    receiver_id: uuid.UUID | None = None

    @property
    def order(self) -> tuple[uuid.UUID, bool, int, uuid.UUID, str, str]:
        """Each organization's journal order, its watermarks last."""
        member = str(self.member_id or "")
        return (self.org_id, self.seq is None, self.seq or 0, self.subject_id, member, self.client_id or "")


class RevocationListError(ValueError):
    """A line of the revocation list that is not one revocation; the message names the line and the field, never the
    field's value."""


class _Fields(dict[str, object]):
    """A line's fields, remembering the last one read: a refused line is named by its field, since the error's own text
    can quote the value (an enum's, ``fromisoformat``'s), an email among them."""

    reading: str = ""

    def __getitem__(self, name: str, /) -> object:
        self.reading = name
        return super().__getitem__(name)


def parse_revocations(lines: Iterable[str]) -> list[ListedRevocation]:
    """The revocations of a list ``revocations.sql`` wrote, in each organization's journal order with its watermarks
    last; blank lines are skipped and the same line twice counts once. Raises ``RevocationListError`` for the first
    line that is not an object of a known kind with an organization and a subject id, a sequence number of at least 1
    and an ISO 8601 time with a zone (a watermark: its member, a client id and its moment), and what its kind needs: a
    token's revocation reason, a device's ``lost`` as true or false, a member's successor id or null, a role's
    organization role, a provider's ``removed`` as true or false, a legal hold's ``legal_hold`` as true or false with
    the organization for its subject, a grant's or a team membership's member id, its role or null, and its receiver
    id or null."""
    found: set[ListedRevocation] = set()
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        fields = _Fields()
        try:
            value = json.loads(line)
            if not isinstance(value, dict):
                raise TypeError("not an object")
            fields = _Fields(value)
            found.add(_listed(fields))
        except (KeyError, TypeError, ValueError):
            raise RevocationListError(
                f"line {number} is not a revocation ({fields.reading or 'not a JSON object'})"
            ) from None
    return sorted(found, key=lambda item: item.order)


def _listed(fields: dict[str, object]) -> ListedRevocation:
    kind = RevocationKind(str(fields["kind"]))
    org_id = uuid.UUID(str(fields["org"]))
    if kind is RevocationKind.WATERMARK:
        client = fields["client"]
        if not isinstance(client, str) or not 1 <= len(client) <= CLIENT_ID_MAX:
            raise ValueError("client is not a client id")
        return ListedRevocation(
            kind, org_id, uuid.UUID(str(fields["member"])), None, _time(fields["not_before"]), client_id=client
        )
    seq = fields["seq"]
    if not isinstance(seq, int) or isinstance(seq, bool) or seq < 1:
        raise ValueError("seq is not a positive integer")
    found = ListedRevocation(kind, org_id, uuid.UUID(str(fields["id"])), seq, _time(fields["recorded_at"]))
    if kind is RevocationKind.TOKEN:
        return replace(found, reason=RevocationReason(str(fields["reason"])))
    if kind is RevocationKind.DEVICE:
        lost = fields["lost"]
        if not isinstance(lost, bool):
            raise ValueError("lost is not true or false")
        return replace(found, lost=lost)
    if kind is RevocationKind.MEMBER:
        successor = fields["successor"]
        return replace(found, successor_id=uuid.UUID(str(successor)) if successor is not None else None)
    if kind is RevocationKind.ROLE:
        return replace(found, org_role=OrgRole(str(fields["org_role"])))
    if kind is RevocationKind.PROVIDER:
        return replace(found, removed=_flag(fields, "removed"))
    if kind is RevocationKind.LEGAL_HOLD:
        if uuid.UUID(str(fields["id"])) != org_id:
            raise ValueError("a legal hold's subject is its organization")
        return replace(found, legal_hold=_flag(fields, "legal_hold"))
    if kind is RevocationKind.GRANT:
        role = fields["project_role"]
        chosen = ProjectRole(str(role)) if role is not None else None
        return replace(found, member_id=uuid.UUID(str(fields["member"])), project_role=chosen, receiver_id=_id(fields))
    if kind is RevocationKind.TEAM:
        role = fields["team_role"]
        chosen_team = TeamRole(str(role)) if role is not None else None
        return replace(
            found, member_id=uuid.UUID(str(fields["member"])), team_role=chosen_team, receiver_id=_id(fields)
        )
    return found


def _id(fields: dict[str, object]) -> uuid.UUID | None:
    receiver = fields["receiver"]
    return uuid.UUID(str(receiver)) if receiver is not None else None


def _flag(fields: dict[str, object], name: str) -> bool:
    value = fields[name]
    if not isinstance(value, bool):
        raise ValueError(f"{name} is not true or false")
    return value


def _time(value: object) -> dt.datetime:
    moment = dt.datetime.fromisoformat(str(value))
    if moment.tzinfo is None:
        raise ValueError("the time has no time zone")
    return moment


class Revoked(StrEnum):
    REVOKED = "revoked again"
    NO_SUCCESSOR = "revoked again with no successor"
    APPLIED = "applied again"
    """A legal hold set or released again."""
    ALREADY = "already revoked"
    ALREADY_APPLIED = "already applied"
    ABSENT = "absent"
    REQUIRED = "still required"
    """A provider the organization requires in the restored database: it stays on, and every admin is told once."""
    LAST_ADMIN = "last admin"
    LAST_LEAD = "last lead"
    """A team's only lead in the restored database: left as they are, and every admin is told once."""
    FAILED = "failed"


ACCESS_OUTCOMES = {
    AccessRestored.APPLIED: Revoked.REVOKED,
    AccessRestored.NO_RECEIVER: Revoked.NO_SUCCESSOR,
    AccessRestored.ALREADY: Revoked.ALREADY,
    AccessRestored.ABSENT: Revoked.ABSENT,
    AccessRestored.LAST_LEAD: Revoked.LAST_LEAD,
}
"""A grant's or a team line's outcome: work nobody can take is said as for a member with no successor."""


@dataclass(frozen=True, slots=True)
class RevokedLine:
    listed: ListedRevocation
    outcome: Revoked


@dataclass(frozen=True, slots=True)
class RevocationReport:
    lines: list[RevokedLine]
    console_sessions: int


@dataclass(frozen=True, slots=True)
class EverythingRevoked:
    organizations: int
    tokens: int
    clients: int
    console_sessions: int


@service
class RevocationReapplication:
    """Each listed revocation applied again in a unit of its own, as ``system``, then every console session ended; or,
    with no list, every token revoked (``revoke_everything``)."""

    def __init__(
        self,
        organizations: OrganizationRepository,
        members: MemberRepository,
        people: MemberService,
        tokens: TokenStore,
        devices: DeviceRepository,
        delegations: DelegationRepository,
        service_accounts: ServiceAccountRepository,
        sign_in: SignInSettingsService,
        teams: TeamService,
        grants: RestoredGrants,
        links: IdentityLinkRepository,
        domains: VerifiedDomainRepository,
        console_sessions: ConsoleSessionStore,
        watermarks: ConnectorRevocationStore,
        notifier: TokenRevocationNotifier,
        notices: MemberNotices,
        open_notices: OpenNotices,
        authenticator: Authenticator,
        journal: Journal,
        facts: FactPublisher,
        clock: DatabaseClock,
    ) -> None:
        self._organizations = organizations
        self._members = members
        self._people = people
        self._tokens = tokens
        self._devices = devices
        self._delegations = delegations
        self._service_accounts = service_accounts
        self._sign_in = sign_in
        self._teams = teams
        self._grants = grants
        self._links = links
        self._domains = domains
        self._console_sessions = console_sessions
        self._watermarks = watermarks
        self._notifier = notifier
        self._notices = notices
        self._open_notices = open_notices
        self._authenticator = authenticator
        self._journal = journal
        self._facts = facts
        self._clock = clock

    async def reapply(self, revocations: Sequence[ListedRevocation]) -> RevocationReport:
        """Each revocation in the order given, with what it needed; one that fails is logged, by its error's class and
        SQLSTATE only, and the next goes on.
        Then every console session of every organization ends: sign-outs are never journaled, so none is listed."""
        lines: list[RevokedLine] = []
        for listed in revocations:
            try:
                outcome = await self._one(listed)
            except Exception as error:
                # The class and the SQLSTATE only: a message or a traceback can quote column values (D816).
                _log.error(
                    "revocation re-application failed",
                    kind=listed.kind.value,
                    org_id=str(listed.org_id),
                    subject_id=str(listed.subject_id),
                    error=type(error).__name__,
                    sqlstate=sqlstate(error),
                )
                outcome = Revoked.FAILED
            lines.append(RevokedLine(listed, outcome))
        ended = 0
        for org_id in await self._organization_ids():
            ended += await self._end_console_sessions(org_id)
        return RevocationReport(lines, ended)

    async def revoke_everything(self) -> EverythingRevoked:
        """With no database that holds the journal after the restored moment, nothing says what was revoked after it:
        every live token of every organization is revoked (reason ``admin``), the watermark of every active OAuth
        connector client moves to now, and every console session ends. Every device, agent, runner and service
        account enrolls again: an availability cost, where a revocation left undone would be a security failure."""
        organizations = await self._organization_ids()
        tokens = clients = ended = 0
        for org_id in organizations:
            revoked, watermarked = await self._revoke_all(org_id)
            tokens, clients = tokens + revoked, clients + watermarked
            ended += await self._end_console_sessions(org_id)
        return EverythingRevoked(len(organizations), tokens, clients, ended)

    async def _organization_ids(self) -> Sequence[uuid.UUID]:
        return await _in_unit(TransactionSettings.resolver(REQUEST_ID), self._organizations.list_ids, read_only=True)

    @retry_transient
    async def _one(self, listed: ListedRevocation) -> Revoked:
        apply = {
            RevocationKind.TOKEN: self._token,
            RevocationKind.DEVICE: self._device,
            RevocationKind.DELEGATION: self._delegation,
            RevocationKind.MEMBER: self._member,
            RevocationKind.ROLE: self._role,
            RevocationKind.PROVIDER: self._provider,
            RevocationKind.IDENTITY_LINK: self._identity_link,
            RevocationKind.DOMAIN: self._domain,
            RevocationKind.SERVICE_ACCOUNT: self._service_account,
            RevocationKind.LEGAL_HOLD: self._legal_hold,
            RevocationKind.WATERMARK: self._watermark,
            RevocationKind.GRANT: self._grant,
            RevocationKind.TEAM: self._team,
        }[listed.kind]
        return await _in_unit(TransactionSettings.system(listed.org_id, REQUEST_ID), lambda: apply(listed))

    async def _token(self, listed: ListedRevocation) -> Revoked:
        """The token revoked again with the reason the list names; one rotated before the restored moment and still
        in its grace loses the grace. Its work session, if any, ended at its lease during the restore's downtime."""
        token = await self._tokens.get(listed.org_id, listed.subject_id)
        if token is None:
            return Revoked.ABSENT
        if token.revoked_at is not None and token.grace_until is None:
            return Revoked.ALREADY
        if listed.reason is None:
            raise ValueError("a token line names its reason")
        events = token.revoke(await self._clock.now(), listed.reason)
        await self._tokens.save(token)
        await self._notifier.token_revoked(listed.org_id, [token.id])
        await self._record(listed.org_id, events)
        return Revoked.REVOKED

    async def _device(self, listed: ListedRevocation) -> Revoked:
        """As ``DeviceService.revoke`` does, with no reason text (the admin's went with the replaced database): the
        device's tokens, then its sessions and their claims (``DeviceRevoked``). A connector's watermark is a line of
        its own in the list."""
        org_id = listed.org_id
        device = await self._devices.lock(org_id, listed.subject_id)
        if device is None:
            return Revoked.ABSENT
        if not device.active:
            return Revoked.ALREADY
        now = await self._clock.now()
        reason = RevocationReason.LOST_DEVICE if listed.lost else RevocationReason.ADMIN
        revoked = await self._tokens.revoke_where(org_id, now, reason, device_id=device.id)
        if revoked:
            await self._notifier.token_revoked(org_id, [token.id for token in revoked])
        fact = DeviceRevoked(org_id=org_id, device_id=device.id, lost=listed.lost)
        await self._facts.publish(fact)
        previous = device.version
        events = device.revoke(
            now=now,
            lost=listed.lost,
            tokens_revoked=len(revoked),
            sessions_ended=fact.ended.sessions_ended,
            claims_released=fact.ended.claims_released,
        )
        await self._devices.save(device, previous)
        await self._record(org_id, [*revoked_events(revoked, reason), *events])
        return Revoked.REVOKED

    async def _delegation(self, listed: ListedRevocation) -> Revoked:
        """As ``DelegationService.revoke`` does: the delegation and its delegated tokens."""
        org_id = listed.org_id
        delegation = await self._delegations.get(org_id, listed.subject_id)
        if delegation is None:
            return Revoked.ABSENT
        now = await self._clock.now()
        events = delegation.revoke(now)
        if not events:
            return Revoked.ALREADY
        await self._delegations.revoke(org_id, delegation.id, now)
        revoked = await self._tokens.revoke_where(org_id, now, RevocationReason.ADMIN, delegation_id=delegation.id)
        if revoked:
            await self._notifier.token_revoked(org_id, [token.id for token in revoked])
        await self._record(org_id, [*events, *revoked_events(revoked, RevocationReason.ADMIN)])
        return Revoked.REVOKED

    async def _member(self, listed: ListedRevocation) -> Revoked:
        """A member the restored database holds active, deactivated again (``deactivate_after_restore``): their work
        goes to the successor their deactivation named, or, when the restored database does not hold that one as an
        active person, to nobody, and every other active admin is told. The organization's only active admin is left
        as they are (``last admin``)."""
        org_id = listed.org_id
        member = await self._members.lock(org_id, listed.subject_id)
        if member is None:
            return Revoked.ABSENT
        if not member.active:
            return Revoked.ALREADY
        if member.org_role is OrgRole.ADMIN and await self._members.count_active_admins(org_id) <= 1:
            return Revoked.LAST_ADMIN
        if await self._people.deactivate_after_restore(org_id, member.id, listed.successor_id) is not None:
            return Revoked.REVOKED
        admins = [admin for admin in await self._members.active_admin_ids(org_id) if admin != member.id]
        await self._notices.tell(
            org_id, admins, summary=NO_SUCCESSOR_NOTICE, ref_type="member", ref_id=encode("mbr", member.id)
        )
        return Revoked.NO_SUCCESSOR

    async def _role(self, listed: ListedRevocation) -> Revoked:
        """The role the list names, only when the restored database holds a higher one (``ROLE_RANK``): a role is
        never raised. Lowering the organization's only active admin is left undone (``last admin``)."""
        org_id = listed.org_id
        member = await self._members.lock(org_id, listed.subject_id)
        if member is None:
            return Revoked.ABSENT
        if listed.org_role is None:
            raise ValueError("a role line names its role")
        if ROLE_RANK[member.org_role] <= ROLE_RANK[listed.org_role]:
            return Revoked.ALREADY
        active_admins = await self._members.count_active_admins(org_id)
        if member.active and member.org_role is OrgRole.ADMIN and active_admins <= 1:
            return Revoked.LAST_ADMIN
        previous = member.version
        # A member who is not active is no active admin: lowering one leaves the count of active admins as it is,
        # which the last-admin rule counts with the member it changes.
        events = member.change_role(listed.org_role, active_admins=active_admins + (0 if member.active else 1))
        await self._members.save(member, previous)
        await self._record(org_id, events)
        self._authenticator.evict_member(org_id, member.id)
        return Revoked.REVOKED

    async def _provider(self, listed: ListedRevocation) -> Revoked:
        """The provider turned off, or removed (``SignInSettingsService.turn_off_after_restore``); one the
        organization requires stays on, and every active admin is told to check the sign-in settings."""
        org_id = listed.org_id
        done = await self._sign_in.turn_off_after_restore(org_id, listed.subject_id, remove=listed.removed)
        if done is TurnedOffAfterRestore.REQUIRED:
            await self._tell_admins(org_id, REQUIRED_NOTICE, "identity_provider", encode("idp", listed.subject_id))
        return {
            TurnedOffAfterRestore.APPLIED: Revoked.REVOKED,
            TurnedOffAfterRestore.ALREADY: Revoked.ALREADY,
            TurnedOffAfterRestore.ABSENT: Revoked.ABSENT,
            TurnedOffAfterRestore.REQUIRED: Revoked.REQUIRED,
        }[done]

    async def _identity_link(self, listed: ListedRevocation) -> Revoked:
        """As ``IdentityLinkService.revoke`` does: an open link only; one used, expired or revoked is left."""
        org_id = listed.org_id
        link = await self._links.get(org_id, listed.subject_id)
        if link is None:
            return Revoked.ABSENT
        if not await self._links.revoke(org_id, link.id):
            return Revoked.ALREADY
        payload = {"member": str(link.member_id), "provider": str(link.provider_id)}
        await self._record(org_id, [EntryDraft("identity_link.revoked", "identity_link", link.id, payload)])
        return Revoked.REVOKED

    async def _domain(self, listed: ListedRevocation) -> Revoked:
        """As ``VerifiedDomainService.remove`` does: the domain stops routing and joining."""
        org_id = listed.org_id
        domain = await self._domains.get(org_id, listed.subject_id)
        if domain is None:
            return Revoked.ABSENT
        if domain.removed_at is not None:
            return Revoked.ALREADY
        removed = replace(domain, removed_at=await self._clock.now(), join=False, version=domain.version + 1)
        await self._domains.save(removed, domain.version)
        entry = EntryDraft("domain.removed", "domain", domain.id, {"domain": domain.domain})
        await self._record(org_id, [entry])
        return Revoked.REVOKED

    async def _service_account(self, listed: ListedRevocation) -> Revoked:
        """As ``ServiceAccountService.update`` disabling it does: the account and every token it holds or acts with."""
        org_id = listed.org_id
        account = await self._service_accounts.get(org_id, listed.subject_id)
        if account is None:
            return Revoked.ABSENT
        previous = account.version
        events = account.set_active(False, None)
        if not events:
            return Revoked.ALREADY
        await self._service_accounts.save(account, previous)
        now = await self._clock.now()
        revoked = await self._tokens.revoke_where(org_id, now, RevocationReason.ADMIN, service_account_id=account.id)
        if revoked:
            await self._notifier.token_revoked(org_id, [token.id for token in revoked])
        await self._record(org_id, [*events, *revoked_events(revoked, RevocationReason.ADMIN)])
        return Revoked.REVOKED

    async def _legal_hold(self, listed: ListedRevocation) -> Revoked:
        """The organization's legal hold set or released as the later journal last left it, with a fixed reason that
        cites the replaced database's entry. A
        release applied again tells every active admin (``RELEASED_NOTICE``): the erasures of the runbook's next step
        can then remove members the hold was keeping."""
        org_id, hold = listed.org_id, listed.legal_hold
        if hold is None:
            raise ValueError("a legal hold line says whether the hold is set")
        organization = await self._organizations.get(org_id)
        if organization is None:
            return Revoked.ABSENT
        previous = organization.version
        cited = f"journal entry {listed.seq} of the replaced database, recorded {format_time(listed.at)}"
        events = organization.change(reason=f"{HOLD_REASONS[hold]}: {cited}", legal_hold=hold)
        if not events:
            return Revoked.ALREADY_APPLIED
        await self._organizations.save(organization, previous)
        await self._record(org_id, events)
        if not hold:
            await self._notices.tell(
                org_id,
                sorted(await self._members.active_admin_ids(org_id), key=str),
                summary=RELEASED_NOTICE.format(seq=listed.seq, recorded=format_time(listed.at)),
                ref_type="org",
                ref_id=encode("org", org_id),
            )
        return Revoked.APPLIED

    async def _watermark(self, listed: ListedRevocation) -> Revoked:
        """The client's watermark moved forward to the listed moment, a JWT signed in before it refused at ``/mcp``."""
        org_id, client_id = listed.org_id, listed.client_id
        if client_id is None:
            raise ValueError("a watermark line names its client")
        if await self._members.get(org_id, listed.subject_id) is None:
            return Revoked.ABSENT
        current = await self._watermarks.not_before(org_id, listed.subject_id, client_id)
        if current is not None and current >= listed.at:
            return Revoked.ALREADY
        await self._watermarks.put(org_id, listed.subject_id, client_id, listed.at)
        await self._record(org_id, [_reported(org_id, WATERMARK_KIND, client_id)])
        return Revoked.REVOKED

    async def _grant(self, listed: ListedRevocation) -> Revoked:
        """The grant removed or lowered to the role the list names, never added or raised
        (``PortfolioApi.lower_grant_after_restore``); when nobody in the restored database can take the member's work,
        every active admin is told."""
        org_id, member_id = listed.org_id, listed.member_id
        if member_id is None:
            raise ValueError("a grant line names its member")
        done = await self._grants.lower_after_restore(
            org_id, listed.subject_id, member_id, listed.project_role, listed.receiver_id
        )
        if done is AccessRestored.NO_RECEIVER:
            summary = GRANT_NO_RECEIVER_NOTICE.format(project=encode("prj", listed.subject_id))
            await self._tell_admins(org_id, summary, "member", encode("mbr", member_id))
        return ACCESS_OUTCOMES[done]

    async def _team(self, listed: ListedRevocation) -> Revoked:
        """The member removed from the team or lowered to the role the list names, never added or raised
        (``TeamService.lower_member_after_restore``); every active admin is told of a team's only lead, left as they
        are, and of work nobody in the restored database can take."""
        org_id, member_id = listed.org_id, listed.member_id
        if member_id is None:
            raise ValueError("a team line names its member")
        done = await self._teams.lower_member_after_restore(
            org_id, listed.subject_id, member_id, listed.team_role, listed.receiver_id
        )
        team = encode("team", listed.subject_id)
        if done is AccessRestored.NO_RECEIVER:
            await self._tell_admins(
                org_id, TEAM_NO_RECEIVER_NOTICE.format(team=team), "member", encode("mbr", member_id)
            )
        if done is AccessRestored.LAST_LEAD:
            await self._tell_admins(org_id, LAST_LEAD_NOTICE.format(member=encode("mbr", member_id)), "team", team)
        return ACCESS_OUTCOMES[done]

    async def _tell_admins(self, org_id: uuid.UUID, summary: str, ref_type: str, ref_id: str) -> None:
        """Every active admin who does not hold this notice open already: a line left as it is (``still required``,
        ``last lead``) comes back on each run of the list, and its admins are told once."""
        told = await self._open_notices.holders(org_id, summary=summary, ref_type=ref_type, ref_id=ref_id)
        admins = sorted((admin for admin in await self._members.active_admin_ids(org_id) if admin not in told), key=str)
        await self._notices.tell(org_id, admins, summary=summary, ref_type=ref_type, ref_id=ref_id)

    @retry_transient
    async def _end_console_sessions(self, org_id: uuid.UUID) -> int:
        async def end() -> int:
            now = await self._clock.now()
            ended = 0
            page = PageRequest(limit=PAGE)
            while True:
                chunk = await self._members.list(org_id, page, status="active")
                for member in chunk.items:
                    ended += len(await self._console_sessions.end_for_member(org_id, member.id, now))
                if chunk.next_cursor is None:
                    break
                page = PageRequest.of(PAGE, chunk.next_cursor)
            if ended:
                await self._record(org_id, [_reported(org_id, CONSOLE_KIND)])
            return ended

        return await _in_unit(TransactionSettings.system(org_id, REQUEST_ID), end)

    @retry_transient
    async def _revoke_all(self, org_id: uuid.UUID) -> tuple[int, int]:
        """Every live token of the organization (each has a member or a service account for subject), and the
        watermark of each active OAuth connector client, in one unit; answers how many of each."""

        async def revoke() -> tuple[int, int]:
            now = await self._clock.now()
            revoked: list[Token] = []
            page = PageRequest(limit=PAGE)
            while True:
                members = await self._members.list(org_id, page)
                for member in members.items:
                    revoked += await self._tokens.revoke_where(org_id, now, RevocationReason.ADMIN, member_id=member.id)
                if members.next_cursor is None:
                    break
                page = PageRequest.of(PAGE, members.next_cursor)
            page = PageRequest(limit=PAGE)
            while True:
                accounts = await self._service_accounts.list(org_id, page)
                for account in accounts.items:
                    revoked += await self._tokens.revoke_where(
                        org_id, now, RevocationReason.ADMIN, service_account_id=account.id
                    )
                if accounts.next_cursor is None:
                    break
                page = PageRequest.of(PAGE, accounts.next_cursor)
            if revoked:
                await self._notifier.token_revoked(org_id, [token.id for token in revoked])
            clients: list[str] = []
            page = PageRequest(limit=PAGE)
            while True:
                devices = await self._devices.list(org_id, page, status="active")
                for device in devices.items:
                    client_id = oauth_client_of(device)
                    if client_id is not None and device.member_id is not None:
                        await self._watermarks.put(org_id, device.member_id, client_id, now)
                        clients.append(client_id)
                if devices.next_cursor is None:
                    break
                page = PageRequest.of(PAGE, devices.next_cursor)
            events = [
                *revoked_events(revoked, RevocationReason.ADMIN),
                *(_reported(org_id, WATERMARK_KIND, client_id) for client_id in clients),
            ]
            if events:
                await self._record(org_id, events)
            return len(revoked), len(clients)

        return await _in_unit(TransactionSettings.system(org_id, REQUEST_ID), revoke)

    async def _record(self, org_id: uuid.UUID, events: Sequence[EntryDraft]) -> None:
        await self._journal.record(org_id, ChainRef.organization(org_id), events, Attribution.system(org_id))


def _reported(org_id: uuid.UUID, kind: str, target: str | None = None) -> EntryDraft:
    payload: dict[str, object] = {"kind": kind}
    if target is not None:
        payload["target"] = target
    return EntryDraft("operation.reported", "org", org_id, payload)
